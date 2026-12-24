"""Resolve what ``--path`` holds: its SwiftPM packages, and any Swift no package owns.

Private to ``swift_gate``. Each ``Package.swift`` is one package, gated in turn. Swift the
gate cannot evaluate, because no SwiftPM manifest owns it (loose ``.swift`` files, or an
``.xcodeproj`` / ``.xcworkspace``), is a stray: this is a SwiftPM-only gate, so a stray
is exit 2 rather than a silent pass over code nobody built.

Entry point assumptions
-----------------------
Reads the filesystem (one tree walk) and nothing else. Needs the ``venv_prune`` and
``nested_checkout`` sibling libraries, resolved from this file's own location.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

# nested_checkout tells another checkout's top by its .git entry, so a walk rooted at the
# primary checkout never gates a session worktree's packages as this tree's own.
for _lib in ("venv_prune", "nested_checkout"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / _lib))

import nested_checkout  # noqa: E402 - import follows the sys.path bootstrap above
import venv_prune  # noqa: E402 - import follows the sys.path bootstrap above

from swgate_model import (  # noqa: E402 - same
    SUBJECT_NOTHING,
    SUBJECT_NOT_SWIFTPM,
    SUBJECT_READY,
    Discovery,
)

MANIFEST = "Package.swift"
_SWIFT_SUFFIX = ".swift"
_XCODE_SUFFIXES = (".xcodeproj", ".xcworkspace")

# Dirs never walked: SwiftPM and Xcode build output, vcs noise, and the caches every gate
# prunes. ``.build`` holds checked-out dependencies, whose manifests are not subjects.
_PRUNED_DIRS: frozenset[str] = frozenset(
    {
        ".build",
        ".swiftpm",
        "DerivedData",
        ".git",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
    }
)


def is_excluded(path: Path, excludes: Sequence[Path]) -> bool:
    """True when *path* is, or lies under, one of *excludes*."""
    return any(path == ex or ex in path.parents for ex in excludes)


def _walk(root: Path, excludes: Sequence[Path]) -> tuple[list[Path], list[Path]]:
    """Every package dir, and every Swift file or Xcode project, under *root*.

    Another checkout below *root* is pruned whole; *root* itself is never judged one.
    """
    packages: list[Path] = []
    swift: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        # An Xcode project is a stray unless excluded: the exclude filter must hold here
        # too, since the dirnames pruning below never reports an Xcode dir on its own.
        swift.extend(
            base / name
            for name in dirnames
            if name.endswith(_XCODE_SUFFIXES) and not is_excluded(base / name, excludes)
        )
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in _PRUNED_DIRS
            and not name.endswith(_XCODE_SUFFIXES)
            and not venv_prune.is_virtualenv(base / name)
            and not nested_checkout.is_nested_checkout(base / name)
            and not is_excluded(base / name, excludes)
        )
        if MANIFEST in filenames:
            packages.append(base)
        swift.extend(
            base / name
            for name in filenames
            if name.endswith(_SWIFT_SUFFIX) and not is_excluded(base / name, excludes)
        )
    return packages, swift


def discover(path: Path, excludes: Sequence[Path] = ()) -> Discovery:
    """Classify *path*: nothing to gate, Swift outside SwiftPM, or packages ready."""
    root = path.resolve()
    if is_excluded(root, excludes):
        return Discovery(SUBJECT_NOTHING, root)
    packages, swift = _walk(root, excludes)
    strays = tuple(
        sorted(
            f
            for f in swift
            if not any(p == f.parent or p in f.parents for p in packages)
        )
    )
    if strays:
        return Discovery(SUBJECT_NOT_SWIFTPM, root, tuple(sorted(packages)), strays)
    if not packages:
        return Discovery(SUBJECT_NOTHING, root)
    return Discovery(SUBJECT_READY, root, tuple(sorted(packages)))


def package_sources(package: Path, excludes: Sequence[Path]) -> tuple[Path, ...]:
    """The package's own non-test sources: every regular ``.swift`` under ``Sources/``."""
    sources = package / "Sources"
    if sources.is_symlink() or not sources.is_dir():
        return ()
    sources_root = sources.resolve()
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(sources, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not (base / name).is_symlink() and not is_excluded(base / name, excludes)
        )
        for name in sorted(filenames):
            if not name.endswith(_SWIFT_SUFFIX):
                continue
            candidate = base / name
            if is_excluded(candidate, excludes):
                continue
            try:
                info = os.lstat(candidate)
            except OSError:  # pragma: no cover - race if a file vanishes mid-walk
                continue
            if stat.S_ISREG(info.st_mode) and candidate.resolve().is_relative_to(
                sources_root
            ):
                found.append(candidate)
    return tuple(sorted(found))
