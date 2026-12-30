"""Filesystem rollback, staging, and directory pruning helpers for `cs_recategorize`."""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

import cs_categorize_names
import cs_recategorize_plan
from cs_errors import UsageError

_DARWIN_SYSTEM_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})


def rollback_renames(done: Sequence[tuple[Path, Path]]) -> None:
    """Undo completed `(src, dst)` renames in reverse order, best-effort."""
    for src, dst in reversed(done):
        with contextlib.suppress(OSError):
            os.replace(dst, src)


def new_stage_path(directory: Path) -> Path:
    """Reserve a unique temporary staging path in *directory*."""
    fd, name = tempfile.mkstemp(prefix=".cs-", suffix=".tmp", dir=directory)
    os.close(fd)
    return Path(name)


def same_path(first: Path, second: Path) -> bool:
    """True when *first* and *second* point to the same inode or case-folded path."""
    if str(first.resolve()).casefold() == str(second.resolve()).casefold():
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:  # pragma: no cover - defensive on vanishing file
        return False


def unique_backup_path(run_dir: Path, folder: PurePosixPath, stem: str) -> Path:
    """Pick a non-existing backup path under *folder*, adding `-2`, `-3`, ... on ties."""
    candidate_rel = folder / f"{stem}.json"
    dest = cs_recategorize_plan.check_inside_dir(run_dir, candidate_rel)
    if not dest.exists():
        return dest
    suffix = 2
    while True:
        candidate_rel = folder / f"{stem}-{suffix}.json"
        dest = cs_recategorize_plan.check_inside_dir(run_dir, candidate_rel)
        if not dest.exists():
            return dest
        suffix += 1


def prune_empty_dirs(run_dir: Path) -> None:
    """Remove empty `by_year/<YYYY>`, `undated/<sub?>`, and mirrored `notes/` subdirectories."""
    notes_dir = run_dir / cs_categorize_names.NOTES_DIR
    prefixes = [run_dir, notes_dir] if not notes_dir.is_symlink() else [run_dir]
    for base in (p / folder for p in prefixes for folder in ("by_year", "undated")):
        if base.is_dir() and not base.is_symlink():
            with contextlib.suppress(OSError):
                for child in list(base.iterdir()):
                    with contextlib.suppress(OSError):
                        if (
                            child.is_dir()
                            and not child.is_symlink()
                            and not any(child.iterdir())
                        ):
                            child.rmdir()
                if not any(base.iterdir()):
                    base.rmdir()


def check_out_dir_parents(out_dir: Path) -> None:
    """Refuse symlinks on *out_dir* or its existing user-level ancestor folders."""
    abs_out = Path(os.path.abspath(out_dir))
    for anc in (abs_out, *abs_out.parents):
        if sys.platform == "darwin" and str(anc) in _DARWIN_SYSTEM_SYMLINKS:
            continue
        if anc.is_symlink():
            raise UsageError(f"refusing to write through symlink: {anc}")
