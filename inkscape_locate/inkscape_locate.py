"""Find the Inkscape command, the one way every tool here that renders an SVG finds it.

Why this is a shared module
---------------------------
render_svg renders SVGs to JPGs and signed_app's app_icon renders an app's icon; both
start Inkscape, and both must start the same one, so one override (``$INKSCAPE``) steers
every render. The lookup lived inside render_svg until a signed app's installer needed
it too: an installer that imported render_svg whole would drag its rendering pipeline,
its Pillow dependency and its walking helpers into every export that ships the
installer, for one function.

Entry point assumptions
-----------------------
Imported only, by plain name, with this folder on ``sys.path`` (each importer puts it
there from its own location). Standard library only. It has no command line.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Inkscape discovery (no literal drive path: the fallback derives from %ProgramFiles%, §7/§8).
_INKSCAPE_ENV = "INKSCAPE"
_INKSCAPE_BIN = "inkscape"
_INKSCAPE_EXE = "inkscape.exe"
_PROGRAM_FILES_ENV = "ProgramFiles"
_INKSCAPE_INSTALL_SUBDIR = ("Inkscape", "bin")
# macOS: the Homebrew cask and the official .dmg both install Inkscape as an .app bundle whose
# CLI binary is NOT on PATH, so shutil.which("inkscape") misses it. This is the standard macOS
# install location (a target-system path like /opt, not a machine path), probed with is_file()
# so it is simply absent, and skipped, on Windows and Linux.
_MACOS_INKSCAPE_APP = Path("/Applications/Inkscape.app/Contents/MacOS/inkscape")


def _safe_path_env() -> str:
    """Return ``PATH`` filtered to absolute entries so empty/relative ones cannot match CWD."""
    raw = os.environ.get("PATH", "")
    return os.pathsep.join(
        entry for entry in raw.split(os.pathsep) if entry and os.path.isabs(entry)
    )


def _which_on_safe_path(name: str) -> str | None:
    """Look up *name* on absolute ``PATH`` entries, rejecting implicit Windows CWD hits."""
    safe_path = _safe_path_env()
    if not safe_path:
        return None
    found = shutil.which(name, path=safe_path)
    if found is None:
        return None
    if sys.platform == "win32" and os.path.dirname(found) in ("", os.curdir):
        return None
    return found


def discover_inkscape(override: str | None) -> str:
    """Resolve the Inkscape command: override > $INKSCAPE > PATH > macOS .app > %ProgramFiles%.

    `override` is the caller's own setting (render_svg's ``--inkscape``), or None. Never
    raises: an unresolved lookup falls back to the bare name, so the caller's own probe
    (render_svg's ``ensure_inkscape_available``, a ``--version`` run) stays the single
    place that decides Inkscape cannot run.
    The macOS fallback is the standard ``/Applications/Inkscape.app`` bundle (its CLI is not on
    PATH); the Windows one derives from ``%ProgramFiles%``; neither is a machine-specific path
    (§7/§8).
    """
    cleaned_override = override.strip() if override is not None else ""
    if cleaned_override:
        return cleaned_override
    env_value = os.environ.get(_INKSCAPE_ENV, "").strip()
    if env_value:
        return env_value
    on_path = _which_on_safe_path(_INKSCAPE_BIN)
    if on_path:
        return on_path
    if _MACOS_INKSCAPE_APP.is_file() and os.access(_MACOS_INKSCAPE_APP, os.X_OK):
        return str(_MACOS_INKSCAPE_APP)
    if sys.platform == "win32":
        program_files = os.environ.get(_PROGRAM_FILES_ENV, "").strip()
        if program_files:
            base = Path(program_files)
            if base.is_absolute():
                candidate = base.joinpath(*_INKSCAPE_INSTALL_SUBDIR, _INKSCAPE_EXE)
                if candidate.is_file():
                    return str(candidate)
    return _INKSCAPE_BIN
