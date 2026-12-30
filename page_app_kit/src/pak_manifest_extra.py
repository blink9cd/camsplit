"""The manifest's optional client keys, and the checks both manifest modules share.

The keys are ``root``, ``menu_items``, ``web_extra``, ``settings_menu``, and
``open_file_extensions``; the shared checks are the error and shape checks every part of
the manifest uses.

`pak_manifest` reads the manifest and re-exports everything here that a caller needs
(`ManifestError`, `MenuItem`); this module exists so the manifest's rules fit in two files
of reviewable size, and imports nothing of the kit's, so the two never import each other.

- ``root``: the client's project folder, relative to the manifest's folder (``"."`` when
  absent), which must contain the manifest. Only ``web_extra`` sources are held to it; every
  ``./`` path keeps its own rule, inside the manifest's folder.
- ``menu_items``: up to 8 File menu items the app adds after Close; each posts its id to
  the page. The Swift app refuses the same malformed list at launch.
- ``web_extra``: up to 16 single files, each copied from inside ``root`` to a bundle path
  under ``web/`` that no ``web_include`` entry owns.
- ``settings_menu``: optional boolean enabling the app menu's ``Settings…`` (``Cmd-,``)
  item, false when absent.
- ``open_file_extensions``: up to 16 unique lowercase extensions (``.[a-z0-9]{1,16}``) that
  the ``open-file`` native action may open, excluding launchable, script, installer, and
  bundle extensions; empty when absent.

Entry point assumptions: imported with this folder on ``sys.path``; reads no environment,
and touches the file system only to resolve the root and each extra source.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

__all__ = [
    "DEFAULT_ROOT",
    "DENIED_OPEN_FILE_EXTENSIONS",
    "FIXED_MENU_ITEMS",
    "FIXED_MENU_KEYS",
    "MAX_ACCEPT_EXTENSIONS",
    "MAX_MENU_ITEMS",
    "MAX_MENU_TITLE",
    "MAX_OPEN_FILE_EXTENSIONS",
    "MAX_QUICK_ACTION_TITLE",
    "MAX_QUICK_ACTION_UTIS",
    "MAX_ROOT_CLIMB",
    "MAX_WEB_EXTRA",
    "ManifestError",
    "MenuItem",
    "QuickActionSpec",
    "check_bundle_paths",
    "check_keys",
    "check_menu_title",
    "decode_json",
    "describe_file_document",
    "is_within",
    "json_object",
    "nonempty_string",
    "parse_accept_extensions",
    "parse_menu_items",
    "parse_open_file_extensions",
    "parse_quick_action",
    "parse_root",
    "parse_settings_menu",
    "parse_web_extra",
]

#: The project root a manifest that names none gets: its own folder.
DEFAULT_ROOT: Final = "."
#: The most File menu items a manifest may add, and the longest title one may have.
MAX_MENU_ITEMS: Final = 8
MAX_MENU_TITLE: Final = 40
#: The fixed menus' own items, whose ids a manifest item may not take. The Swift app holds
#: the same list as ``MenuItemSpec.fixedItems``, and ``test_pak_native_drift`` holds them equal.
FIXED_MENU_ITEMS: Final = ("close", "doctor", "new", "open", "open-recent", "settings")
#: The Command-key letters the app's fixed menus already use (its app, File, Edit and
#: Window menus), which a manifest item may not take. The Swift app holds the same list as
#: ``MenuItemSpec.fixedKeys``, and ``test_pak_native_drift`` holds the two equal.
FIXED_MENU_KEYS: Final = ("a", "c", "h", "m", "n", "o", "q", "v", "w", "x", "z")
#: The most extra web files a manifest may name.
MAX_WEB_EXTRA: Final = 16
#: The most extensions ``open_file_extensions`` may allow.
MAX_OPEN_FILE_EXTENSIONS: Final = 16
#: The most extensions ``accept_extensions`` may allow.
MAX_ACCEPT_EXTENSIONS: Final = 16
#: The longest Finder Quick Action menu title and most UTIs allowed.
MAX_QUICK_ACTION_TITLE: Final = 64
MAX_QUICK_ACTION_UTIS: Final = 16
#: One Uniform Type Identifier (e.g. ``com.adobe.pdf`` or ``public.plain-text``).
_UTI: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,127}")
_QUICK_ACTION_KEYS: Final = frozenset({"title", "utis"})
#: Launchable, script, installer, bundle, and internet-location extensions that
#: ``open_file_extensions`` never allows. The Swift app holds the same list as
#: ``AppSettings.deniedOpenFileExtensions``, and ``test_pak_native_drift`` holds them equal.
DENIED_OPEN_FILE_EXTENSIONS: Final = (
    ".action",
    ".app",
    ".applescript",
    ".command",
    ".dmg",
    ".inetloc",
    ".jar",
    ".mobileconfig",
    ".mpkg",
    ".pkg",
    ".py",
    ".scpt",
    ".sh",
    ".terminal",
    ".webloc",
    ".workflow",
)
#: One allowed extension for ``open-file``: leading dot plus 1 to 16 lowercase ASCII letters/digits.
_OPEN_FILE_EXTENSION: Final = re.compile(r"\.[a-z0-9]{1,16}")

#: A menu item's id: what the page receives as the menu event's ``item``.
_MENU_ID: Final = re.compile(r"[a-z][a-z0-9-]{0,31}")
#: A menu item's key equivalent: one lowercase letter, or none.
_MENU_KEY: Final = re.compile(r"[a-z]?")
_MENU_KEYS: Final = frozenset({"item", "title", "key"})
#: The Unicode categories no menu title may hold: control characters, and format ones
#: (zero-width characters, bidirectional marks, overrides, isolates), which can hide or
#: reorder the words a reader sees. The Swift app refuses the same two.
_REFUSED_CATEGORIES: Final = frozenset({"Cc", "Cf"})
#: Characters no part of a bundle path may hold: a backslash, or NUL.
_NOT_IN_BUNDLE_PART: Final = re.compile(r"[\\\x00]")
#: Path parts that name no entry of their own.
_DOT_PARTS: Final = frozenset({".", ".."})
#: The most levels ``root`` may climb above the manifest's folder.
MAX_ROOT_CLIMB: Final = 2
#: The one character no path may hold, refused before any file system call sees it.
_NUL: Final = "\x00"
#: The Unicode form bundle paths are compared in, as the file system compares names.
_NAME_FORM: Final[Literal["NFC"]] = "NFC"


class ManifestError(ValueError):
    """The manifest cannot be trusted; the message names the problem and is safe to print."""


@dataclass(frozen=True)
class MenuItem:
    """One File menu item the manifest adds: its id, its title and its key equivalent."""

    #: What the page receives as the menu event's ``item``.
    item: str
    title: str
    #: One lowercase letter not in ``FIXED_MENU_KEYS``, pressed with Command; empty for none.
    key: str


@dataclass(frozen=True)
class QuickActionSpec:
    """Optional Finder Quick Action registration: menu title and Uniform Type Identifiers."""

    title: str
    utis: tuple[str, ...]


def decode_json(raw: bytes) -> object:
    """*raw* as one JSON value: strict UTF-8, no NaN or Infinity, no key twice."""
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_refuse_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ManifestError(f"the manifest is not JSON: {error}") from None


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """A JSON object's pairs as a dict; ManifestError for a key given twice."""
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise ManifestError(f"the manifest gives the key {key!r} twice")
        found[key] = value
    return found


def _refuse_constant(constant: str) -> object:
    """The JSON decoder's hook for NaN and Infinity, which are not JSON."""
    raise ManifestError(f"the manifest is not JSON: {constant} is not a number")


def json_object(value: object, where: str) -> dict[str, object]:
    """*value* as a JSON object; ManifestError naming *where* otherwise."""
    if not isinstance(value, dict):
        raise ManifestError(f"{where} must be a JSON object")
    return value


def check_keys(
    found: Mapping[str, object],
    required: frozenset[str],
    optional: frozenset[str],
    where: str,
) -> None:
    """ManifestError for a key *where* lacks, or one it does not know."""
    missing = sorted(required - found.keys())
    if missing:
        raise ManifestError(f"{where} lacks {', '.join(missing)}")
    unknown = sorted(found.keys() - required - optional)
    if unknown:
        raise ManifestError(f"{where} has unknown keys: {unknown}")


def nonempty_string(value: object, where: str) -> str:
    """*value* as a nonempty string."""
    if not isinstance(value, str) or not value:
        raise ManifestError(f"{where} must be a nonempty string")
    return value


def parse_root(value: object, folder: Path) -> Path:
    """``root``: a relative folder, resolved against *folder*, that contains *folder*.

    It may climb at most two levels above *folder*, both as written (``../../..`` is
    refused even when it descends again) and as its real location, so a link cannot reach
    further. Its real location is returned, every link followed, since the containment
    checks on the extra sources compare real locations.
    """
    text = nonempty_string(value, "root")
    if _NUL in text:
        raise ManifestError(f"root may not hold NUL: {text!r}")
    if os.path.isabs(text):
        raise ManifestError(f"root must be a relative path: {text!r}")
    climb = os.path.normpath(text).split(os.sep)
    if climb[: MAX_ROOT_CLIMB + 1].count(os.pardir) > MAX_ROOT_CLIMB:
        raise _too_high(text)
    real = Path(os.path.realpath(folder / text))
    if not real.is_dir():
        raise ManifestError(f"root must name a folder: {text!r}")
    home = Path(os.path.realpath(folder))
    if not is_within(home, real):
        raise ManifestError(f"root must contain the manifest: {text!r}")
    if len(home.relative_to(real).parts) > MAX_ROOT_CLIMB:
        raise _too_high(text)
    return real


def _too_high(text: str) -> ManifestError:
    """Refusal for a root more than two levels above the manifest's folder."""
    return ManifestError(f"root may climb at most two levels above manifest: {text!r}")


def is_within(path: Path, folder: Path) -> bool:
    """Whether the real *path* is *folder* or inside it."""
    return os.path.commonpath([path, folder]) == str(folder)


def parse_menu_items(value: object) -> tuple[MenuItem, ...]:
    """``menu_items``: at most 8 items, each valid, no id or key letter given twice."""
    if not isinstance(value, list):
        raise ManifestError("menu_items must be a list of items")
    if len(value) > MAX_MENU_ITEMS:
        raise ManifestError(f"menu_items may hold at most {MAX_MENU_ITEMS} items")
    items = tuple(
        _menu_item(entry, f"menu_items[{n}]") for n, entry in enumerate(value)
    )
    ids = [entry.item for entry in items]
    keys = [entry.key for entry in items if entry.key]
    for item in ids:
        if ids.count(item) > 1:
            raise ManifestError(f"menu_items names the item {item!r} twice")
    for key in keys:
        if keys.count(key) > 1:
            raise ManifestError(f"menu_items gives the key {key!r} twice")
    return items


def check_menu_title(value: object, where: str) -> str:
    """*value* as a menu title: 1 to 40 characters, no control or format character."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= MAX_MENU_TITLE
        or any(unicodedata.category(c) in _REFUSED_CATEGORIES for c in value)
    ):
        raise ManifestError(
            f"{where} must be 1 to {MAX_MENU_TITLE} characters, "
            "no control or format character"
        )
    return value


def _menu_item(value: object, where: str) -> MenuItem:
    """One menu item: its id, its title of 1 to 40 characters, and its key."""
    entry = json_object(value, where)
    check_keys(entry, _MENU_KEYS, frozenset(), where)
    item = entry["item"]
    if not isinstance(item, str) or _MENU_ID.fullmatch(item) is None:
        raise ManifestError(f"{where}.item must match {_MENU_ID.pattern}: {item!r}")
    if item in FIXED_MENU_ITEMS:
        raise ManifestError(f"{where}.item {item!r} is one of the fixed menu items")
    title = check_menu_title(entry["title"], f"{where}.title")
    key = entry["key"]
    if not isinstance(key, str) or _MENU_KEY.fullmatch(key) is None:
        raise ManifestError(f'{where}.key must be one lowercase letter or "": {key!r}')
    if key in FIXED_MENU_KEYS:
        raise ManifestError(f"{where}.key {key!r} is already a fixed menu's shortcut")
    return MenuItem(item=item, title=title, key=key)


def parse_web_extra(
    value: object, folder: Path, root: Path, web_include: tuple[str, ...]
) -> Mapping[str, Path]:
    """``web_extra``: each bundle path under ``web/`` mapped to its real source file.

    Each source is relative to *folder* (``./`` and ``../`` both allowed) and must be a
    regular file, not a link, whose real location is inside *root*. The bundle paths are
    checked by `check_bundle_paths`.
    """
    extra = json_object(value, "web_extra")
    if len(extra) > MAX_WEB_EXTRA:
        raise ManifestError(f"web_extra may name at most {MAX_WEB_EXTRA} files")
    check_bundle_paths(tuple(extra), web_include)
    return MappingProxyType(
        {
            bundle: _extra_source(source, folder, root, f"web_extra[{bundle!r}]")
            for bundle, source in extra.items()
        }
    )


def check_bundle_paths(paths: tuple[str, ...], web_include: tuple[str, ...]) -> None:
    """ManifestError unless each of *paths* is a plain bundle path no other entry owns.

    Each is a plain relative path under ``web/``, outside every ``web_include`` entry and
    every other path. Install calls it again, for a manifest made other than by loading.
    """
    included = {_folded(name) for name in web_include}
    for index, path in enumerate(paths):
        parts = path.split("/")
        if any(
            part in _DOT_PARTS or not part for part in parts
        ) or _NOT_IN_BUNDLE_PART.search(path):
            raise ManifestError(f"web_extra's bundle path must be plain: {path!r}")
        if _folded(parts[0]) in included:
            raise ManifestError(
                f"web_extra's bundle path {path!r} is under the web_include entry "
                f"{parts[0]!r}"
            )
        _check_apart(path, paths[index + 1 :])


def _check_apart(path: str, others: tuple[str, ...]) -> None:
    """ManifestError when *path* and one of *others* name one file or one holds the other.

    Compared folded, so names differing only in case or Unicode form, which a
    case-insensitive file system takes as one, count as the same.
    """
    mine = _folded(path)
    for other in others:
        theirs = _folded(other)
        if theirs == mine:
            raise ManifestError(
                f"web_extra names {path!r} twice (as {other!r}, differing only in case "
                "or form)"
            )
        if theirs.startswith(mine + "/") or mine.startswith(theirs + "/"):
            raise ManifestError(
                f"web_extra's bundle paths {path!r} and {other!r} lie one inside the other"
            )


def _folded(name: str) -> str:
    """*name* as a case-insensitive file system compares it: case-folded, one form."""
    once = unicodedata.normalize(_NAME_FORM, name).casefold()
    return unicodedata.normalize(_NAME_FORM, once)


def _extra_source(value: object, folder: Path, root: Path, where: str) -> Path:
    """One extra's source: a regular file, not a link, really inside *root*."""
    text = nonempty_string(value, where)
    if _NUL in text:
        raise ManifestError(f"{where} may not hold NUL: {text!r}")
    if os.path.isabs(text) or "" in text.split("/"):
        raise ManifestError(f"{where} must be a plain relative path: {text!r}")
    path = folder / text
    if os.path.islink(path):
        raise ManifestError(f"{where} names a link, which never ships: {text!r}")
    real = Path(os.path.realpath(path))
    if not is_within(real, root):
        raise ManifestError(f"{where} leads outside root: {text!r}")
    if not real.is_file():
        raise ManifestError(f"{where} must name a regular file: {text!r}")
    return real


def parse_settings_menu(value: object) -> bool:
    """``settings_menu``: whether the app menu shows ``Settings…`` (``Cmd-,``)."""
    if not isinstance(value, bool):
        raise ManifestError("settings_menu must be true or false")
    return value


def parse_open_file_extensions(value: object) -> tuple[str, ...]:
    """``open_file_extensions``: up to 16 unique lowercase extensions for ``open-file``."""
    if not isinstance(value, list):
        raise ManifestError("open_file_extensions must be a list of extensions")
    if len(value) > MAX_OPEN_FILE_EXTENSIONS:
        raise ManifestError(
            f"open_file_extensions may hold at most {MAX_OPEN_FILE_EXTENSIONS} extensions"
        )
    extensions: list[str] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, str) or _OPEN_FILE_EXTENSION.fullmatch(entry) is None:
            raise ManifestError(
                f"open_file_extensions[{index}] must match "
                f"{_OPEN_FILE_EXTENSION.pattern}: {entry!r}"
            )
        if entry in DENIED_OPEN_FILE_EXTENSIONS:
            raise ManifestError(
                f"open_file_extensions[{index}] refuses {entry!r}: launchable or bundle "
                "extension"
            )
        if entry in extensions:
            raise ManifestError(f"open_file_extensions names {entry!r} twice")
        extensions.append(entry)
    return tuple(extensions)


def parse_accept_extensions(value: object, *, required: bool) -> tuple[str, ...]:
    """``accept_extensions``: up to 16 unique lowercase extensions for file documents."""
    if not isinstance(value, list):
        raise ManifestError("accept_extensions must be a list of extensions")
    if len(value) > MAX_ACCEPT_EXTENSIONS:
        raise ManifestError(
            f"accept_extensions may hold at most {MAX_ACCEPT_EXTENSIONS} extensions"
        )
    extensions: list[str] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, str) or _OPEN_FILE_EXTENSION.fullmatch(entry) is None:
            raise ManifestError(
                f"accept_extensions[{index}] must match "
                f"{_OPEN_FILE_EXTENSION.pattern}: {entry!r}"
            )
        if entry in extensions:
            raise ManifestError(f"accept_extensions names {entry!r} twice")
        extensions.append(entry)
    if required and not extensions:
        raise ManifestError(
            "accept_extensions must be a nonempty list when document.kind is 'file'"
        )
    return tuple(extensions)


def parse_quick_action(value: object) -> QuickActionSpec | None:
    """``quick_action``: optional Finder Quick Action title and Uniform Type Identifiers."""
    if value is None:
        return None
    entry = json_object(value, "quick_action")
    check_keys(entry, _QUICK_ACTION_KEYS, frozenset(), "quick_action")
    title = entry["title"]
    if (
        not isinstance(title, str)
        or not 1 <= len(title) <= MAX_QUICK_ACTION_TITLE
        or not title.strip()
        or "/" in title
        or any(unicodedata.category(char) in _REFUSED_CATEGORIES for char in title)
    ):
        raise ManifestError(
            f"quick_action.title must be 1 to {MAX_QUICK_ACTION_TITLE} characters, "
            "non-blank, with no slash or control/format character"
        )
    raw_utis = entry["utis"]
    if not isinstance(raw_utis, list) or not raw_utis:
        raise ManifestError("quick_action.utis must be a nonempty list of UTIs")
    if len(raw_utis) > MAX_QUICK_ACTION_UTIS:
        raise ManifestError(
            f"quick_action.utis may hold at most {MAX_QUICK_ACTION_UTIS} UTIs"
        )
    utis: list[str] = []
    for index, uti in enumerate(raw_utis):
        if not isinstance(uti, str) or _UTI.fullmatch(uti) is None:
            raise ManifestError(
                f"quick_action.utis[{index}] must match {_UTI.pattern}: {uti!r}"
            )
        if uti in utis:
            raise ManifestError(f"quick_action.utis names {uti!r} twice")
        utis.append(uti)
    return QuickActionSpec(title=title, utis=tuple(utis))


def describe_file_document(
    accept_extensions: tuple[str, ...], quick_action: QuickActionSpec | None
) -> list[str]:
    """Report lines for optional file-document extensions and Quick Action."""
    lines: list[str] = []
    if accept_extensions:
        lines.append(f"accept extensions: {', '.join(accept_extensions)}")
    if quick_action is not None:
        lines.append(f"quick action: {quick_action.title}")
    return lines
