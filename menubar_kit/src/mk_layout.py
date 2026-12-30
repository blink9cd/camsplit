"""A tray's layout file: its names, version, and home-relative paths, read and refused.

One JSON file per app, passed by the app, holds the ten base keys (`BASE_KEYS`) every
tray shares plus any keys the app declares itself (`name_keys` and `path_keys` of
`load_layout`). Both halves read it: the Python side at run time, and the Swift app
through constants its tests hold equal to the file. Every other module reads a path only
through `load_layout` and `Layout.paths`, so a name or a folder changes in one place.

A layout file the loader cannot trust (unreadable, not a JSON object, a missing, unknown,
empty or non-string key, a path value that is not home-relative or holds a ".." part, or
a name that is not one path part) is a `LayoutError` naming the problem, never a partial
layout. Those last two refusals keep every derived path under the home a caller names.
A key the app declares lands in `Layout.extras`, read-only.

Entry point assumptions: imported with this folder on ``sys.path`` (`menubar_kit.py`
arranges it); reads no environment and never touches the real home, which a caller passes
to `Layout.paths`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

import atomic_write

#: Maximum size accepted for a layout JSON file (64 KiB).
MAX_LAYOUT_BYTES: Final = 64 * 1024

#: The keys every tray's layout file holds.
BASE_KEYS: Final = frozenset(
    {
        "version",
        "bundle_id",
        "launchd_label",
        "display_name",
        "app_name",
        "executable",
        "data_dir",
        "settings_file",
        "signing_config",
        "launch_agents_dir",
    }
)
#: The optional base keys a layout file may carry beyond `BASE_KEYS`.
OPTIONAL_KEYS: Final = frozenset({"app_dir"})
#: The base keys whose values are paths under the home a caller names.
_BASE_PATH_KEYS: Final = (
    frozenset({"data_dir", "settings_file", "signing_config", "launch_agents_dir"})
    | OPTIONAL_KEYS
)
#: The base keys whose values each name one file or folder, or one launchd label.
_BASE_NAME_KEYS: Final = frozenset({"app_name", "launchd_label", "executable"})
#: The path parts that would step out of, or stay at, the folder they are joined to.
_DOT_PARTS: Final = frozenset({".", ".."})


class LayoutError(ValueError):
    """The layout file cannot be read or does not hold exactly the expected keys."""


@dataclass(frozen=True)
class Paths:
    """Every file and folder the tool reads or writes, under one home."""

    data_dir: Path
    settings_file: Path
    #: The folder the app bundle installs into (the data folder when `app_dir` is unset).
    app_dir: Path
    app_bundle: Path
    #: The earlier bundle path in the data folder, retired on install when it differs.
    legacy_bundle: Path
    logs_dir: Path
    out_log: Path
    err_log: Path
    signing_config: Path
    launch_agents_dir: Path
    launch_agent_plist: Path


@dataclass(frozen=True)
class Layout:
    """The layout file's values: the ten base keys as fields, the app's own as extras."""

    version: str
    bundle_id: str
    launchd_label: str
    display_name: str
    app_name: str
    executable: str
    data_dir: str
    settings_file: str
    signing_config: str
    launch_agents_dir: str
    #: The keys the app declared beyond the base, by name; read-only.
    extras: Mapping[str, str]
    #: The home-relative folder the app bundle installs into; None keeps it in the
    #: data folder. An Applications folder is where macOS keeps an app record, and so
    #: a Login Items row, for it.
    app_dir: str | None = None

    def paths(self, home: Path) -> Paths:
        """Every path the tool uses, derived under *home*."""
        data = home / self.data_dir
        apps = home / self.app_dir if self.app_dir is not None else data
        logs = data / "logs"
        agent_dir = home / self.launch_agents_dir
        return Paths(
            data_dir=data,
            settings_file=home / self.settings_file,
            app_dir=apps,
            app_bundle=apps / self.app_name,
            legacy_bundle=data / self.app_name,
            logs_dir=logs,
            out_log=logs / "out.log",
            err_log=logs / "err.log",
            signing_config=home / self.signing_config,
            launch_agents_dir=agent_dir,
            launch_agent_plist=agent_dir / f"{self.launchd_label}.plist",
        )


def _read_object(path: Path) -> dict[str, object]:
    """The JSON object in *path*, or a LayoutError saying why there is none."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_LAYOUT_BYTES).data
        document = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise LayoutError(f"cannot read the layout file: {error}") from error
    except (json.JSONDecodeError, RecursionError) as error:
        raise LayoutError(f"the layout file is not JSON: {error}") from error
    if not isinstance(document, dict):
        raise LayoutError("the layout file must hold one JSON object")
    return document


def _check_keys(
    document: dict[str, object],
    expected: frozenset[str],
    optional: frozenset[str] = OPTIONAL_KEYS,
) -> None:
    """Refuse a missing or an unknown key, naming every one."""
    missing = sorted(expected - document.keys())
    if missing:
        raise LayoutError(f"the layout file is missing key(s): {', '.join(missing)}")
    unknown = sorted(document.keys() - (expected | optional))
    if unknown:
        raise LayoutError(f"the layout file has unknown key(s): {', '.join(unknown)}")


# fuzz-target
def _check_value(
    key: str,
    value: object,
    name_keys: frozenset[str] = frozenset(),
    path_keys: frozenset[str] = frozenset(),
) -> str:
    """*value*, once it is a nonempty string that stays where it is joined.

    A path key (a base one or the app's) must be home-relative with no ".." part; a name
    key must be one path part.
    """
    if not isinstance(value, str):
        raise LayoutError(f"layout key {key} must be a string")
    if not value:
        raise LayoutError(f"layout key {key} is empty")
    is_path = key in _BASE_PATH_KEYS | path_keys
    # "~" would be expanded by nothing here and read as a folder literally named "~".
    # Leading "/" is POSIX-absolute even on Windows, where Path("/abs").is_absolute() is False.
    if is_path and (Path(value).is_absolute() or value.startswith(("/", "~"))):
        raise LayoutError(f"layout key {key} must be relative to the home folder")
    if is_path and ".." in Path(value).parts:
        raise LayoutError(f"layout key {key} must not hold a .. part")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise LayoutError(f"layout key {key} must not contain control characters")
    if key in _BASE_NAME_KEYS | name_keys and (
        "/" in value or "\\" in value or value in _DOT_PARTS
    ):
        raise LayoutError(f"layout key {key} must be one path part, not . or ..")
    return value


def load_layout(
    path: Path,
    *,
    name_keys: frozenset[str] = frozenset(),
    path_keys: frozenset[str] = frozenset(),
) -> Layout:
    """Read and check the layout file at *path*; raise LayoutError when it is untrusted.

    *name_keys* and *path_keys* declare the app's own keys beyond `BASE_KEYS`, each
    checked as a name or a home-relative path; the file must hold exactly the base keys
    and those.
    """
    document = _read_object(path)
    _check_keys(document, BASE_KEYS | name_keys | path_keys)
    values = {
        key: _check_value(key, document[key], name_keys, path_keys)
        for key in sorted(document)
    }
    extras = {
        key: values.pop(key)
        for key in sorted(values.keys() - BASE_KEYS - OPTIONAL_KEYS)
    }
    return Layout(**values, extras=MappingProxyType(extras))
