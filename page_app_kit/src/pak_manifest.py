"""A page app manifest: the one client-specific input the kit reads, loaded and refused.

The kit knows no client. A client ships one JSON manifest naming its app, its two icon
drawings, its web root, its document kind, and the actions its page may ask for, each a
command template run without a shell. This module reads it into a frozen `Manifest`, or
refuses it with a `ManifestError` naming the problem, never a partial manifest; and bakes
it into the ``page-app.json`` the Swift app reads (`baked_settings`). The Swift app refuses
the same things on its side; this loader refuses them first, so an install never builds an
app that would refuse its own settings.

The optional client keys ``root``, ``menu_items``, ``web_extra``, ``settings_menu``, and
``open_file_extensions`` are read by `pak_manifest_extra`, and ``secrets`` and
``doctor_action`` by `pak_manifest_secrets`.

Entry point assumptions: imported with this folder on ``sys.path``; reads no environment,
and touches the file system only to read the manifest and to check that each path it
names (relative to the manifest's folder) exists inside that folder, or for a
``web_extra`` source, inside its ``root``.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from pak_homebrew import validate_homebrew
from pak_manifest_extra import (
    DEFAULT_ROOT,
    ManifestError,
    MenuItem,
    check_keys,
    decode_json,
    json_object,
    nonempty_string,
    parse_menu_items,
    parse_open_file_extensions,
    parse_root,
    parse_settings_menu,
    parse_web_extra,
)
from pak_manifest_secrets import (
    SecretSpec,
    baked_secrets,
    describe_secrets,
    parse_doctor_action,
    parse_secrets,
)

__all__ = [
    "BUNDLE_ID_PREFIX",
    "DEFAULT_PYTHON_FLOOR",
    "MAX_MANIFEST_BYTES",
    "NATIVE_ACTIONS",
    "PYTHON_PLACEHOLDER",
    "REQUEST_PLACEHOLDER",
    "Action",
    "Manifest",
    "ManifestError",
    "MenuItem",
    "SecretSpec",
    "baked_settings",
    "describe",
    "load_manifest",
    "parse_manifest",
]

#: The largest manifest read; a bigger file is refused before it is parsed.
MAX_MANIFEST_BYTES: Final = 64 * 1024
#: The command elements the app replaces: the baked interpreter, and the request file.
PYTHON_PLACEHOLDER: Final = "{python}"
REQUEST_PLACEHOLDER: Final = "{request}"
_PLACEHOLDERS: Final = (PYTHON_PLACEHOLDER, REQUEST_PLACEHOLDER)
#: The actions the Swift app answers itself; a manifest action may not take their names.
NATIVE_ACTIONS: Final = (
    "choose-folder",
    "choose-file",
    "save-file",
    "reveal",
    "open-recent",
    "cancel",
    "confirm",
    "open-file",
    "open-settings",
    "sync-window",
    "open-secret-sheet",
    "secret-status",
)
#: The prefix of every page app's bundle id; the manifest's name follows it.
BUNDLE_ID_PREFIX: Final = "local.pageappkit."
#: The interpreter floor a manifest that states none gets: the kit's own.
DEFAULT_PYTHON_FLOOR: Final = (3, 12)
#: The lowest major version a stated floor may name.
_LOWEST_MAJOR: Final = 3
#: The one document kind the app knows: a project folder.
DOCUMENT_KINDS: Final = frozenset({"folder"})
#: An action's timeout bounds, in seconds, both inclusive.
MIN_TIMEOUT_S: Final = 1.0
MAX_TIMEOUT_S: Final = 3600.0
#: The longest display name: one file name, with room for ``.app``.
MAX_DISPLAY_NAME: Final = 64
#: What a path relative to the manifest's folder starts with.
RELATIVE_PREFIX: Final = "./"
_ICON_SUFFIX: Final = ".svg"
_INDEX: Final = "index.html"

#: The app's name: its bundle id's last part and its state folder's stem.
_NAME: Final = re.compile(r"[a-z][a-z0-9-]{1,40}")
#: An action's name: what the page posts as ``action``.
_ACTION_NAME: Final = re.compile(r"[a-z][a-z0-9-]{0,40}")
#: Characters a web entry name may not hold: either separator, or NUL.
_NOT_IN_ENTRY_NAME: Final = re.compile(r"[/\\\x00]")
#: The two names that are no entry of their own.
_DOT_PARTS: Final = frozenset({".", ".."})
#: Characters a display name may not hold: a path separator, or any control character.
_NOT_IN_DISPLAY_NAME: Final = re.compile(r"[/\x00-\x1f\x7f]")

_REQUIRED_KEYS: Final = frozenset(
    {
        "name",
        "display_name",
        "icon",
        "small_icon",
        "web_root",
        "web_include",
        "document",
        "actions",
    }
)
_OPTIONAL_KEYS: Final = frozenset(
    {
        "python_floor",
        "root",
        "menu_items",
        "web_extra",
        "settings_menu",
        "open_file_extensions",
        "secrets",
        "doctor_action",
    }
)
_DOCUMENT_KEYS: Final = frozenset({"kind", "new_title"})
_ACTION_KEYS: Final = frozenset({"command", "timeout_seconds", "cancelable"})


@dataclass(frozen=True)
class Action:
    """One action the page may ask for: its command template and its run limits."""

    name: str
    #: The template, ``{python}`` and ``{request}`` each exactly once, as whole elements.
    command: tuple[str, ...]
    #: How long one run may take before the app kills it, 1 to 3600.
    timeout_seconds: float
    #: Whether the page may stop a run (the ``cancel`` native action).
    cancelable: bool


@dataclass(frozen=True)
class Manifest:
    """A loaded, validated manifest; every path in it absolute."""

    name: str
    display_name: str
    icon: Path
    small_icon: Path
    #: The folder the page is served from; it holds ``index.html``.
    web_root: Path
    #: The web root's top-level entries that ship in the app, ``index.html`` among them.
    web_include: tuple[str, ...]
    document_kind: str
    #: The title a new, unsaved document shows.
    new_title: str
    actions: Mapping[str, Action]
    #: The manifest's own folder, which every ``./`` path resolves against.
    folder: Path
    #: The client's project folder, its real location: it contains ``folder``, and every
    #: ``web_extra`` source is inside it.
    root: Path
    #: The lowest interpreter version install accepts, as (major, minor).
    python_floor: tuple[int, int] = DEFAULT_PYTHON_FLOOR
    #: The File menu items the app adds after Close, in order.
    menu_items: tuple[MenuItem, ...] = ()
    #: Each extra file's bundle path under ``web/``, mapped to its real source file.
    web_extra: Mapping[str, Path] = MappingProxyType({})
    #: Whether the app menu includes ``Settings…`` (``Cmd-,``).
    settings_menu: bool = False
    #: Lowercase extensions the ``open-file`` native action may open.
    open_file_extensions: tuple[str, ...] = ()
    #: Declared secrets collected via the native secure sheet.
    secrets: tuple[SecretSpec, ...] = ()
    #: Optional declared action exposed as ``Preflight / Doctor…`` in the app menu.
    doctor_action: str | None = None

    @property
    def bundle_id(self) -> str:
        """The app's bundle id."""
        return BUNDLE_ID_PREFIX + self.name

    @property
    def app_name(self) -> str:
        """The app bundle's folder name."""
        return f"{self.display_name}.app"


def load_manifest(path: Path) -> Manifest:
    """Read, parse and validate the manifest at *path*; ManifestError when it cannot."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
    except OSError as error:
        raise ManifestError(
            f"could not read the manifest {path} ({type(error).__name__})"
        ) from None
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ManifestError(f"the manifest is larger than {MAX_MANIFEST_BYTES} bytes")
    return parse_manifest(decode_json(raw), path.resolve().parent)


# fuzz-target
def parse_manifest(document: object, folder: Path) -> Manifest:
    """Validate a decoded manifest *document* whose file sits in *folder*."""
    top = json_object(document, "the manifest")
    check_keys(top, _REQUIRED_KEYS, _OPTIONAL_KEYS, "the manifest")
    shown = nonempty_string(top["display_name"], "display_name")
    if (
        len(shown) > MAX_DISPLAY_NAME
        or _NOT_IN_DISPLAY_NAME.search(shown)
        or shown.startswith(".")
        or not shown.strip()
    ):
        raise ManifestError(f"display_name must be one plain file name: {shown!r}")
    web_root = _inside(folder, top["web_root"], "web_root")
    web_include = _web_include(top["web_include"], web_root)
    document_kind, new_title = _document(top["document"])
    root = parse_root(top.get("root", DEFAULT_ROOT), folder)
    actions = _actions(top["actions"], folder)
    return Manifest(
        name=_name(top["name"]),
        display_name=shown,
        icon=_icon(folder, top["icon"], "icon"),
        small_icon=_icon(folder, top["small_icon"], "small_icon"),
        web_root=web_root,
        web_include=web_include,
        document_kind=document_kind,
        new_title=new_title,
        actions=actions,
        folder=folder,
        root=root,
        python_floor=_floor(top.get("python_floor", list(DEFAULT_PYTHON_FLOOR))),
        menu_items=parse_menu_items(top.get("menu_items", [])),
        web_extra=parse_web_extra(top.get("web_extra", {}), folder, root, web_include),
        settings_menu=parse_settings_menu(top.get("settings_menu", False)),
        open_file_extensions=parse_open_file_extensions(
            top.get("open_file_extensions", [])
        ),
        secrets=parse_secrets(top.get("secrets", [])),
        doctor_action=parse_doctor_action(top.get("doctor_action"), actions),
    )


def _name(value: object) -> str:
    """The app's name, matched whole against its pattern."""
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise ManifestError(f"name must match {_NAME.pattern}: {value!r}")
    return value


def _relative_path(folder: Path, text: str, where: str) -> Path:
    """``./`` *text* as an absolute path inside *folder*, which it must name.

    What follows ``./`` must be a plain relative path: not absolute (``.//etc/hosts``),
    with no empty part and no ``..`` part, refused before anything is resolved. The path
    must exist, and its real location, every link followed, must be inside *folder*'s,
    so a link inside the folder cannot lead the app out of it.
    """
    if not text.startswith(RELATIVE_PREFIX):
        raise ManifestError(f"{where} must start with {RELATIVE_PREFIX}: {text!r}")
    rest = text.removeprefix(RELATIVE_PREFIX)
    if "" in rest.split("/") or os.path.isabs(rest):
        raise ManifestError(
            f"{where} must be a plain relative path after {RELATIVE_PREFIX}: {text!r}"
        )
    if ".." in rest.split("/"):
        raise ManifestError(f"{where} may not climb out with ..: {text!r}")
    path = folder / rest
    if not os.path.lexists(path):
        raise ManifestError(f"{where} names nothing: {text!r}")
    real, home = os.path.realpath(path), os.path.realpath(folder)
    if os.path.commonpath([real, home]) != home:
        raise ManifestError(f"{where} leads outside the manifest's folder: {text!r}")
    return path


def _inside(folder: Path, value: object, where: str) -> Path:
    """The ``./`` path *value* holds, made absolute against *folder*."""
    return _relative_path(folder, nonempty_string(value, where), where)


def _web_include(value: object, web_root: Path) -> tuple[str, ...]:
    """The whitelist of *web_root*'s top-level entries that ship.

    Each is one plain entry name (no separator, not ``.`` or ``..``, no NUL), given once,
    present, and not a link (install refuses one too, for a link made after loading);
    ``index.html`` must be among them, and must be a file.
    """
    if not isinstance(value, list) or not value:
        raise ManifestError("web_include must be a nonempty list of entry names")
    names = tuple(nonempty_string(name, "web_include") for name in value)
    for name in names:
        if name in _DOT_PARTS or _NOT_IN_ENTRY_NAME.search(name):
            raise ManifestError(f"web_include must name plain entries: {name!r}")
        if names.count(name) > 1:
            raise ManifestError(f"web_include names {name!r} twice")
        if not os.path.lexists(web_root / name):
            raise ManifestError(f"web_include names nothing in web_root: {name!r}")
        if os.path.islink(web_root / name):
            raise ManifestError(
                f"web_include names a link, which never ships: {name!r}"
            )
    if _INDEX not in names or not (web_root / _INDEX).is_file():
        raise ManifestError(f"web_include must name the web root's {_INDEX} file")
    return names


def _icon(folder: Path, value: object, where: str) -> Path:
    """An icon drawing: a ``./`` path to an existing ``.svg`` file."""
    path = _inside(folder, value, where)
    if path.suffix != _ICON_SUFFIX or not path.is_file():
        raise ManifestError(f"{where} must be an {_ICON_SUFFIX} file: {path.name}")
    return path


def _document(value: object) -> tuple[str, str]:
    """The document section: its kind and its new title."""
    document = json_object(value, "document")
    check_keys(document, _DOCUMENT_KEYS, frozenset(), "document")
    kind = nonempty_string(document["kind"], "document.kind")
    if kind not in DOCUMENT_KINDS:
        raise ManifestError(f"document.kind must be one of {sorted(DOCUMENT_KINDS)}")
    return kind, nonempty_string(document["new_title"], "document.new_title")


def _floor(value: object) -> tuple[int, int]:
    """The interpreter floor: ``[major, minor]``, whole numbers, major 3 or above."""
    if (
        not isinstance(value, list)
        or len(value) != len(DEFAULT_PYTHON_FLOOR)
        or not all(type(part) is int and part >= 0 for part in value)
        or value[0] < _LOWEST_MAJOR
    ):
        raise ManifestError(
            f"python_floor must be [major, minor], 3.0 or above: {value!r}"
        )
    return (value[0], value[1])


def _actions(value: object, folder: Path) -> Mapping[str, Action]:
    """The actions section, each validated; at least one, none named like a native one."""
    actions = json_object(value, "actions")
    if not actions:
        raise ManifestError("actions must name at least one action")
    parsed: dict[str, Action] = {}
    for name, spec in actions.items():
        if name in NATIVE_ACTIONS:
            raise ManifestError(f"the action {name!r} is a native action's name")
        if _ACTION_NAME.fullmatch(name) is None:
            raise ManifestError(
                f"an action name must match {_ACTION_NAME.pattern}: {name!r}"
            )
        parsed[name] = _action(name, spec, folder)
    return MappingProxyType(parsed)


def _action(name: str, value: object, folder: Path) -> Action:
    """One action: its command, its timeout and its cancel flag."""
    where = f"actions.{name}"
    spec = json_object(value, where)
    check_keys(spec, _ACTION_KEYS, frozenset(), where)
    timeout = spec["timeout_seconds"]
    if (
        not isinstance(timeout, int | float)
        or isinstance(timeout, bool)
        or math.isnan(timeout)
        or not MIN_TIMEOUT_S <= timeout <= MAX_TIMEOUT_S
    ):
        raise ManifestError(
            f"{where}.timeout_seconds must be a number from {MIN_TIMEOUT_S:g} to "
            f"{MAX_TIMEOUT_S:g}"
        )
    cancelable = spec["cancelable"]
    if not isinstance(cancelable, bool):
        raise ManifestError(f"{where}.cancelable must be true or false")
    return Action(
        name=name,
        command=_command(spec["command"], folder, f"{where}.command"),
        timeout_seconds=float(timeout),
        cancelable=cancelable,
    )


def _command(value: object, folder: Path, where: str) -> tuple[str, ...]:
    """A command template: nonempty strings, each placeholder once, as a whole element.

    Each ``./`` element must name something inside *folder*.
    """
    if not isinstance(value, list) or not value:
        raise ManifestError(f"{where} must be a nonempty list of strings")
    parts = tuple(nonempty_string(part, where) for part in value)
    for placeholder in _PLACEHOLDERS:
        if any(placeholder in part and part != placeholder for part in parts):
            raise ManifestError(
                f"{where}: {placeholder} must be a whole element, not part of one"
            )
        if parts.count(placeholder) != 1:
            raise ManifestError(f"{where} must hold {placeholder} exactly once")
    for part in parts:
        if part.startswith(RELATIVE_PREFIX):
            _relative_path(folder, part, where)
    return parts


def baked_settings(
    m: Manifest,
    python: Path | None = None,
    *,
    homebrew: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """The page-app.json the Swift app reads; local or portable Homebrew mode."""
    portable = validate_homebrew(homebrew) if homebrew is not None else None
    runtime: dict[str, object]
    if portable is not None:
        runtime = {"homebrew": portable}
    elif python is not None:
        runtime = {"python": os.path.abspath(python)}
    else:
        raise ManifestError("baked_settings requires python or homebrew")
    return {
        "name": m.name,
        "display_name": m.display_name,
        **runtime,
        "actions": {
            name: {
                "command": (
                    list(action.command)
                    if portable is not None
                    else [_baked_part(m.folder, part) for part in action.command]
                ),
                "timeout_seconds": action.timeout_seconds,
                "cancelable": action.cancelable,
            }
            for name, action in m.actions.items()
        },
        "menu_items": [
            {"item": entry.item, "title": entry.title, "key": entry.key}
            for entry in m.menu_items
        ],
        "settings_menu": m.settings_menu,
        "open_file_extensions": list(m.open_file_extensions),
        "secrets": baked_secrets(m.secrets),
        "doctor_action": m.doctor_action,
    }


def _baked_part(folder: Path, part: str) -> str:
    """*part*, made an absolute path against *folder* when it starts with ``./``."""
    if part.startswith(RELATIVE_PREFIX):
        return str(folder / part.removeprefix(RELATIVE_PREFIX))
    return part


def describe(m: Manifest) -> list[str]:
    """``--mode check-manifest``'s report: no absolute path, so it reads the same anywhere."""
    floor = ".".join(str(part) for part in m.python_floor)
    lines = [
        f"manifest OK: {m.name}",
        f"display name: {m.display_name}",
        f"bundle id: {m.bundle_id}",
        f"installs to: ~/Applications/{m.app_name}",
        f'document: {m.document_kind}, new title "{m.new_title}"',
        f"python floor: {floor}",
        "actions:",
    ]
    for name, action in m.actions.items():
        cancel = "cancelable" if action.cancelable else "not cancelable"
        lines.append(f"  {name}: timeout {action.timeout_seconds:g}s, {cancel}")
    lines.extend(describe_secrets(m.secrets, m.doctor_action))
    return lines
