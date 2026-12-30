"""Optional user-local About-box metadata for bundles built by `menubar_kit`.

Reads ``<home>/.config/menubar_kit/about.toml`` without following symlinks and maps
its optional ``credit`` and ``build_year`` keys to ``NSHumanReadableCopyright`` and
``CFBundleVersion`` Info.plist entries. Absent config returns an empty mapping so
builds without the file are unchanged; malformed or unsafe config raises `Refused`.

Entry point assumptions: imported by `mk_bundle`, with `src/`, signed_app's ``src/``
and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import atomic_write
from app_bundle import Refused

__all__ = [
    "ABOUT_RELPATH",
    "MAX_ABOUT_BYTES",
    "read_about_plist",
]

#: Location of the optional About-box config relative to the user's home directory.
ABOUT_RELPATH: Final = Path(".config") / "menubar_kit" / "about.toml"
#: Maximum accepted size in bytes for `about.toml`.
MAX_ABOUT_BYTES: Final = 4096
#: Allowed keys in `about.toml`.
_ABOUT_KEYS: Final = frozenset({"credit", "build_year"})
#: Valid macOS `CFBundleVersion` built from a 4-digit year and optional dotted integers.
_BUILD_YEAR_RE: Final = re.compile(r"^\d{4}(?:\.\d+)*$", re.ASCII)


def _has_control_char(value: str) -> bool:
    """Return True when `value` contains any ASCII control character."""
    return any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in value)


def _validate_credit(value: object) -> str:
    """Validate `about.toml`'s `credit` value; raise `Refused` when malformed."""
    if not isinstance(value, str) or not value.strip() or _has_control_char(value):
        raise Refused(
            "about.toml 'credit' must be a non-empty string with no control characters"
        )
    return value


def _validate_build_year(value: object) -> str:
    """Validate `about.toml`'s `build_year` value; raise `Refused` when malformed."""
    if not isinstance(value, str) or not _BUILD_YEAR_RE.fullmatch(value):
        raise Refused(
            "about.toml 'build_year' must match YYYY or YYYY.N (digits and dots)"
        )
    return value


def read_about_plist(home: Path) -> Mapping[str, str]:
    """Read optional About-box Info.plist overrides from `<home>/.config/menubar_kit/about.toml`.

    Returns an empty mapping when the file does not exist. Rejects symlinks,
    oversized files, invalid UTF-8/TOML, unknown keys, and malformed values with
    `Refused`.
    """
    path = home / ABOUT_RELPATH
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_ABOUT_BYTES).data
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise Refused(f"could not read about config {path.name}: {exc}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"about config {path.name} must be valid UTF-8") from None
    try:
        parsed = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise Refused(f"about config {path.name} is invalid TOML: {exc}") from None
    unknown = set(parsed) - _ABOUT_KEYS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise Refused(f"about config {path.name} contains unknown key(s): {names}")
    result: dict[str, str] = {}
    if "credit" in parsed:
        result["NSHumanReadableCopyright"] = _validate_credit(parsed["credit"])
    if "build_year" in parsed:
        result["CFBundleVersion"] = _validate_build_year(parsed["build_year"])
    return result
