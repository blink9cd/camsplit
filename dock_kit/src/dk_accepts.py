"""The manifest's ``accepts``: what a drop takes, and what a dropped folder becomes.

A dropped folder is one job unless ``expand`` names a mode: ``files`` queues each accepted
file directly inside it, ``files-recursive`` each at any depth, and ``albums`` each music
album it stands for. ``true`` is read as ``files``, which it meant before the others
existed. ``dk_expand`` does the expanding; this module only checks the fields.

``albums`` has two keys of its own. ``album_extensions`` says which files make a folder an
album, apart from which files a drop takes: a tool may take folders alone. The optional
``library_setting`` names the declared folder setting holding the music library, inside
which a folder's depth says whether it is an artist or an album.

``files-recursive`` has one: ``skip_folders_holding`` lists file names that mark a folder
as the tool's own output, so a work folder inside the drop is not queued as new input.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from dk_manifest_fields import (
    NAME_FORBIDDEN,
    ManifestError,
    check_keys,
    is_one_path_part,
    json_object,
    nonempty_string,
    string_list,
)
from dk_settings_spec import SettingSpec

#: Each accepted file directly inside a dropped folder.
EXPAND_FILES: Final = "files"
#: Each accepted file at any depth inside a dropped folder.
EXPAND_RECURSIVE: Final = "files-recursive"
#: Each music album a dropped folder stands for.
EXPAND_ALBUMS: Final = "albums"
_EXPAND_MODES: Final = (EXPAND_FILES, EXPAND_RECURSIVE, EXPAND_ALBUMS)

_KEYS: Final = frozenset({"folders", "extensions"})
#: The keys that go with ``albums`` alone.
_ALBUM_KEYS: Final = ("album_extensions", "library_setting")
#: The key that goes with ``files-recursive`` alone.
_SKIP_KEY: Final = "skip_folders_holding"
_OPTIONAL_KEYS: Final = frozenset({"expand", _SKIP_KEY, *_ALBUM_KEYS})


@dataclass(frozen=True)
class Accepts:
    """What a manifest's tool takes as one item."""

    folders: bool
    extensions: tuple[str, ...]
    #: How a dropped folder is expanded, one of the modes above; None queues it as itself.
    expand: str | None = None
    #: For ``albums``: the files that make a folder an album.
    album_extensions: tuple[str, ...] = ()
    #: For ``albums``: the key of the folder setting holding the music library, if any.
    library_setting: str | None = None
    #: For ``files-recursive``: a folder holding an entry with one of these names is
    #: passed over, with everything in it.
    skip_folders_holding: tuple[str, ...] = ()


def parse_accepts(value: object) -> Accepts:
    """*value* as an Accepts that takes at least one kind of item."""
    fields = json_object(value, "accepts")
    check_keys(fields, _KEYS, _OPTIONAL_KEYS, "accepts")
    folders = fields["folders"]
    if not isinstance(folders, bool):
        raise ManifestError("accepts.folders must be true or false")
    extensions = _extensions(fields["extensions"], "accepts.extensions")
    if not folders and not extensions:
        raise ManifestError("accepts nothing: no folders and no extensions")
    expand = _expand(fields.get("expand"))
    if expand is not None and not folders:
        # The folder is only a container, so it must be something a drop may hold.
        raise ManifestError("accepts.expand needs folders: true")
    if expand != EXPAND_RECURSIVE and fields.get(_SKIP_KEY) is not None:
        raise ManifestError(
            f"accepts.{_SKIP_KEY} goes with expand: {EXPAND_RECURSIVE} only"
        )
    if expand == EXPAND_ALBUMS:
        return _album_accepts(fields, folders, extensions)
    for key in _ALBUM_KEYS:
        if fields.get(key) is not None:
            raise ManifestError(f"accepts.{key} goes with expand: albums only")
    if expand is not None and not extensions:
        raise ManifestError("accepts.expand needs extensions")
    return Accepts(
        folders,
        extensions,
        expand,
        skip_folders_holding=_marker_names(fields.get(_SKIP_KEY)),
    )


def _marker_names(value: object) -> tuple[str, ...]:
    """*value* as ``skip_folders_holding``'s names, each one path part."""
    if value is None:
        return ()
    names = string_list(value, f"accepts.{_SKIP_KEY}")
    for name in names:
        if not is_one_path_part(name):
            raise ManifestError(f"accepts.{_SKIP_KEY} holds no file name: {name!r}")
    return names


def _album_accepts(
    fields: Mapping[str, object], folders: bool, extensions: tuple[str, ...]
) -> Accepts:
    """The Accepts of a manifest whose ``expand`` is ``albums``, its own keys read."""
    named = fields.get("album_extensions")
    album = () if named is None else _extensions(named, "accepts.album_extensions")
    if not album:
        raise ManifestError("accepts.expand albums needs album_extensions")
    setting = fields.get("library_setting")
    key = (
        None if setting is None else nonempty_string(setting, "accepts.library_setting")
    )
    return Accepts(folders, extensions, EXPAND_ALBUMS, album, key)


def _expand(value: object) -> str | None:
    """*value* as a mode's name: left out, null or false is none, and true is ``files``."""
    if value is None or value is False:
        return None
    if value is True:
        return EXPAND_FILES
    if not isinstance(value, str) or value not in _EXPAND_MODES:
        *first, last = _EXPAND_MODES
        raise ManifestError(
            f"accepts.expand must be true, false, {', '.join(first)} or {last}"
        )
    return value


def check_library_setting(accepts: Accepts, settings: Sequence[SettingSpec]) -> None:
    """Refuse a ``library_setting`` that names no declared ``folder`` setting."""
    key = accepts.library_setting
    if key is None:
        return
    kinds = {spec.key: spec.kind for spec in settings}
    if key not in kinds:
        raise ManifestError(f"accepts.library_setting names no setting: {key}")
    if kinds[key] != "folder":
        raise ManifestError(
            f"accepts.library_setting names a {kinds[key]} setting, not a folder: {key}"
        )


def _extensions(value: object, label: str) -> tuple[str, ...]:
    """*value* as a list of extensions, each checked."""
    extensions = string_list(value, label)
    for extension in extensions:
        _check_extension(extension)
    return extensions


def _check_extension(extension: str) -> None:
    """Refuse an extension that is not lowercase, dotted, and free of path marks.

    Something must follow the last dot, and no part of it may be whitespace: `..`, `.a.`
    and `. ` would match names no one meant.
    """
    if (
        not extension.startswith(".")
        or not extension.rsplit(".", 1)[-1]
        or any(char.isspace() for char in extension)
        or extension != extension.lower()
        or any(mark in extension for mark in NAME_FORBIDDEN)
    ):
        raise ManifestError(
            "extension must be lowercase, start with a dot, end in a character that is"
            f" not a dot, and hold no whitespace: {extension!r}"
        )
