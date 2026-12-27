"""Copy chosen outputs out of a work area without overwriting, then retire the work area.

Every validation runs before any folder is created or any file is copied: the work folder,
the destination folder, every ``--from`` path (which must stay inside ``--work`` with no
symlinks along the way or inside any copied folder), the never-overwrite check on every
destination path, and the retirement marker's path when retiring. Each file is streamed to
a temporary sibling and published through ``cs_publish.publish_file``, so nothing is ever
overwritten even under a concurrent writer.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_area
import cs_publish
import cs_scratch
from cs_errors import InputError, UsageError

#: The reason written into `.scratch-done` when keep retires a work area.
RETIRE_REASON: Final = "retired by camsplit keep"
#: O_NOFOLLOW flag when the platform exposes it, else 0.
_NO_FOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)
#: Flags for opening a source file read-only without following a final symlink.
_OPEN_FLAGS: Final = (
    os.O_RDONLY
    | _NO_FOLLOW
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_BINARY", 0)
)


@dataclass(frozen=True)
class KeptFile:
    """One file copied from `source` to `target`, preserving `relpath` under `--work`."""

    source: Path
    relpath: Path
    target: Path


@dataclass(frozen=True)
class KeepOutcome:
    """The completed keep run: work root, destination, every copied file, and any marker."""

    work: Path
    dest: Path
    copied: tuple[KeptFile, ...]
    marker: Path | None


def _validate_work(work: Path) -> Path:
    """Return `work` resolved via realpath, or raise UsageError if symlink or not a folder."""
    if work.is_symlink():
        raise UsageError(f"{work} is a symlink; pass the real work folder")
    if not work.is_dir():
        raise UsageError(f"{work} is not a folder")
    return Path(os.path.realpath(work))


def _validate_dest(dest: Path, real_work: Path) -> Path:
    """Return `dest` resolved, refusing symlinks, files, input folders, and `--work`."""
    if dest.is_symlink():
        raise UsageError(f"{dest} is a symlink; pass a real destination folder")
    if dest.exists() and not dest.is_dir():
        raise UsageError(f"{dest} exists and is not a folder")
    cs_area.check_output_allowed(dest, [])
    real_dest = dest.resolve()
    if real_dest == real_work or real_dest.is_relative_to(real_work):
        raise UsageError(
            f"{dest} is inside --work ({real_work}); choose another folder"
        )
    return real_dest


def _resolve_source(work: Path, real_work: Path, source: Path) -> tuple[Path, Path]:
    """Resolve `source` inside `work` without following symlinks; return (abs_path, relpath)."""
    abs_work = Path(os.path.abspath(work))
    abs_source = Path(os.path.abspath(source))
    if (
        source.is_absolute()
        or abs_source.is_relative_to(abs_work)
        or abs_source.is_relative_to(real_work)
    ):
        abs_raw = abs_source
    else:
        abs_raw = Path(os.path.abspath(real_work / source))
    if abs_raw.is_relative_to(real_work) and abs_raw != real_work:
        rel = abs_raw.relative_to(real_work)
    elif abs_raw.is_relative_to(abs_work) and abs_raw != abs_work:
        rel = abs_raw.relative_to(abs_work)
    else:
        raise UsageError(f"{source} is outside --work ({work})")
    resolved = real_work / rel
    if not os.path.lexists(resolved):
        raise InputError(f"missing source: {source}")
    for depth in range(1, len(rel.parts) + 1):
        if real_work.joinpath(*rel.parts[:depth]).is_symlink():
            raise UsageError(f"{source} is or passes through a symlink; refusing")
    return resolved, rel


def _is_macos_junk(name: str) -> bool:
    """True for Finder `.DS_Store` and AppleDouble `._*` metadata sidecars."""
    return name == ".DS_Store" or name.startswith("._")


def _collect_files(
    abs_src: Path, rel_src: Path, source: Path
) -> list[tuple[Path, Path]]:
    """Expand `abs_src` to (source_file, relpath) pairs, refusing symlinks and empty dirs."""
    if abs_src.is_dir():
        collected: list[tuple[Path, Path]] = []
        for dirpath, dirnames, filenames in os.walk(abs_src, followlinks=False):
            dirnames.sort()
            filenames.sort()
            current = Path(dirpath)
            for name in dirnames:
                sub = current / name
                if sub.is_symlink():
                    raise UsageError(f"{sub} is a symlink; refusing to follow symlinks")
            for name in filenames:
                if _is_macos_junk(name):
                    continue
                item = current / name
                if item.is_symlink():
                    raise UsageError(
                        f"{item} is a symlink; refusing to follow symlinks"
                    )
                if not item.is_file():
                    raise UsageError(f"{item} is not a regular file")
                collected.append((item, rel_src / item.relative_to(abs_src)))
        if not collected:
            raise UsageError(f"{source} contains no files to keep")
        return collected
    if not abs_src.is_file():
        raise UsageError(f"{source} is not a regular file or folder")
    return [(abs_src, rel_src)]


def _check_target_free(dest: Path, rel: Path) -> Path:
    """Verify `dest / rel` and its intermediate ancestors are free and not symlinks."""
    for depth in range(1, len(rel.parts)):
        ancestor = dest.joinpath(*rel.parts[:depth])
        if ancestor.is_symlink():
            raise UsageError(f"{ancestor} is a symlink; refusing to write through it")
        if os.path.lexists(ancestor) and not ancestor.is_dir():
            raise UsageError(f"{ancestor} exists and is not a folder")
    target = dest / rel
    if os.path.lexists(target):
        raise UsageError(f"{target} already exists; refusing to overwrite")
    return target


def _plan_copies(
    work: Path, real_work: Path, sources: Sequence[Path], dest: Path
) -> list[KeptFile]:
    """Validate every source and pre-check every destination path before any write."""
    if not sources:
        raise UsageError("pass at least one --from path")
    planned: dict[Path, Path] = {}
    for source in sources:
        abs_src, rel_src = _resolve_source(work, real_work, source)
        for src_file, rel in _collect_files(abs_src, rel_src, source):
            planned.setdefault(rel, src_file)
    return [
        KeptFile(source=src, relpath=rel, target=_check_target_free(dest, rel))
        for rel, src in planned.items()
    ]


def _copy_one(item: KeptFile) -> None:
    """Copy `item.source` to `item.target` via a sibling temp file, never overwriting."""
    item.target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="wb",
        dir=item.target.parent,
        prefix=f".{item.target.name}.",
        suffix=".tmp",
        delete=False,
    )
    tmp_path = Path(handle.name)
    try:
        with handle:
            linfo = os.lstat(item.source)
            reparse = bool(
                getattr(linfo, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            )
            if stat.S_ISLNK(linfo.st_mode) or reparse:
                raise OSError(
                    errno.ELOOP, "symbolic link not followed", str(item.source)
                )
            if not stat.S_ISREG(linfo.st_mode):
                raise OSError(errno.EINVAL, "not a regular file", str(item.source))
            fd = os.open(item.source, _OPEN_FLAGS)
            try:
                src = os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise
            with src:
                info = os.fstat(src.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise OSError(errno.EINVAL, "not a regular file", str(item.source))
                if not _NO_FOLLOW and (
                    linfo.st_ino == 0
                    or info.st_ino == 0
                    or (linfo.st_dev, linfo.st_ino) != (info.st_dev, info.st_ino)
                ):
                    raise OSError(
                        errno.ELOOP, "file changed during open", str(item.source)
                    )
                shutil.copyfileobj(src, handle)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        cs_publish.publish_file(tmp_path, item.target)
    except FileExistsError as exc:
        raise UsageError(
            f"{item.target} already exists; refusing to overwrite"
        ) from exc


def keep(
    work: Path,
    sources: Sequence[Path],
    dest: Path,
    *,
    retire: bool = True,
) -> KeepOutcome:
    """Copy `sources` inside `work` into `dest`, preserving relative paths.

    Writes `<work>/.scratch-done` atomically on success unless `retire` is False.
    Refuses before writing anything if any source is invalid or any target exists.
    """
    real_work = _validate_work(work)
    real_dest = _validate_dest(dest, real_work)
    planned = _plan_copies(work, real_work, sources, real_dest)
    if retire:
        marker_path = work / cs_scratch.DONE_MARKER
        if marker_path.is_symlink() or marker_path.is_dir():
            raise UsageError(
                f"{marker_path} is not a regular file; refusing to update it"
            )
    for item in planned:
        _copy_one(item)
    marker = (
        cs_scratch.write_done_marker(work, reason=RETIRE_REASON) if retire else None
    )
    return KeepOutcome(
        work=real_work, dest=real_dest, copied=tuple(planned), marker=marker
    )
