"""Portable Homebrew runtime metadata validation for page_app_kit.

A portable `.app` bundle cannot bake build-machine paths into `page-app.json`. Instead it
records a ``homebrew`` object naming its backing formula and two formula-relative paths
(`python_rel` and `root_rel`), which the Swift app resolves at launch under
`/opt/homebrew/opt/<formula>` or `/usr/local/opt/<formula>`.

Entry point assumptions: imported by `pak_manifest`, `pak_install`, and `page_app_kit`
with this folder on ``sys.path``. Imports no `signed_app` modules so `pak_manifest`
stays usable standalone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pak_manifest_extra import ManifestError

__all__ = [
    "DEFAULT_PYTHON_REL",
    "DEFAULT_ROOT_REL",
    "FORMULA_RE",
    "BuildOptions",
    "homebrew_config",
    "validate_formula",
    "validate_homebrew",
    "validate_portable_options",
    "validate_rel_path",
]

#: Default formula-relative Python interpreter inside a Homebrew formula prefix.
DEFAULT_PYTHON_REL: Final = "libexec/venv/bin/python"
#: Default formula-relative folder holding the manifest's ``./`` scripts.
DEFAULT_ROOT_REL: Final = "libexec"


@dataclass(frozen=True)
class BuildOptions:
    """Optional portable, timestamp, and notarization settings for `install_app`."""

    portable_formula: str | None = None
    root_rel: str = DEFAULT_ROOT_REL
    secure_timestamp: bool = False
    notarize_profile: str | None = None


#: Strict Homebrew formula token: lowercase ASCII letters, digits, single internal hyphens.
FORMULA_RE: Final = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", re.ASCII)
#: Allowed Keychain profile identifier (matching `sa_notarize._PROFILE_RE`).
_PROFILE_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
#: Control characters refused in relative paths.
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x1f\x7f]")
#: Exact keys allowed in the baked ``homebrew`` object.
_HOMEBREW_KEYS: Final = frozenset({"formula", "python_rel", "root_rel"})
#: Path segments forbidden in formula-relative paths.
_DOT_PARTS: Final = frozenset({"", ".", ".."})


def validate_formula(value: object, where: str = "homebrew.formula") -> str:
    """Validate a Homebrew formula token; raise `ManifestError` on any violation."""
    if not isinstance(value, str) or FORMULA_RE.fullmatch(value) is None:
        raise ManifestError(f"{where} must match {FORMULA_RE.pattern}: {value!r}")
    return value


def validate_rel_path(value: object, where: str) -> str:
    """Validate a clean formula-relative POSIX path (no leading `/`, `..`, `.`, or control chars)."""
    if not isinstance(value, str) or not value:
        raise ManifestError(f"{where} must be a nonempty relative path: {value!r}")
    if (
        value.startswith("/")
        or os.path.isabs(value)
        or "\\" in value
        or _CONTROL_CHARS.search(value) is not None
    ):
        raise ManifestError(f"{where} must be a clean relative path: {value!r}")
    parts = value.split("/")
    if any(part in _DOT_PARTS for part in parts):
        raise ManifestError(
            f"{where} must not contain empty, '.', or '..' path segments: {value!r}"
        )
    return value


def validate_homebrew(homebrew: object) -> dict[str, str]:
    """Validate a portable ``homebrew`` mapping and return a normalized dict copy."""
    if not isinstance(homebrew, Mapping):
        raise ManifestError("homebrew must be a mapping")
    keys = set(homebrew.keys())
    if keys != _HOMEBREW_KEYS:
        raise ManifestError(
            f"homebrew must have exact keys {sorted(_HOMEBREW_KEYS)}: {sorted(keys)!r}"
        )
    return {
        "formula": validate_formula(homebrew["formula"], "homebrew.formula"),
        "python_rel": validate_rel_path(homebrew["python_rel"], "homebrew.python_rel"),
        "root_rel": validate_rel_path(homebrew["root_rel"], "homebrew.root_rel"),
    }


def homebrew_config(
    formula: str,
    *,
    root_rel: str = DEFAULT_ROOT_REL,
    python_rel: str = DEFAULT_PYTHON_REL,
) -> dict[str, str]:
    """Build and validate a portable ``homebrew`` settings dict from CLI/API options."""
    return validate_homebrew(
        {"formula": formula, "python_rel": python_rel, "root_rel": root_rel}
    )


def validate_portable_options(
    options: BuildOptions, *, dry: bool
) -> dict[str, str] | None:
    """Validate portable/notarize install options; raise `ManifestError` or return config."""
    homebrew: dict[str, str] | None = None
    if options.portable_formula is not None:
        if not dry:
            raise ManifestError("portable_formula requires dry_bundle")
        homebrew = homebrew_config(options.portable_formula, root_rel=options.root_rel)
    if options.notarize_profile is not None:
        if not dry:
            raise ManifestError("notarize_profile requires dry_bundle")
        if not options.secure_timestamp:
            raise ManifestError("notarize_profile requires secure_timestamp=True")
        profile = options.notarize_profile
        if _PROFILE_RE.fullmatch(profile) is None or profile.startswith("-"):
            raise ManifestError(
                "notarize_profile must be 1 to 64 ASCII characters [A-Za-z0-9._-] "
                "and must not start with '-'"
            )
    return homebrew
