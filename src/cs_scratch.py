"""Work-area cache lists (``.scratch-caches``) and retirement markers (``.scratch-done``).

Regenerable cache folders created during analysis are recorded relative to the work area
root in ``.scratch-caches``, and completed work areas are retired by writing
``.scratch-done`` atomically. Default work-folder routing stays at ``<area>/work`` here,
so ``work_dir_for`` returns None.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

import cs_plan
from cs_errors import UsageError

#: Maximum byte size read from `.scratch-caches` (1 MiB).
MAX_CACHES_BYTES: Final = 1024 * 1024

#: Prefix of a dedicated camsplit work area under a shared work folder.
AREA_PREFIX: Final = "camsplit-"
#: The marker file at a work area root marking it eligible for retirement.
DONE_MARKER: Final = ".scratch-done"
#: The file at a work area root listing regenerable cache subfolders.
CACHES_FILE: Final = ".scratch-caches"
#: Unused here: no fstab routing is active, so default_work_dir always returns None.
LIVE_FSTAB: Path | None = None
#: Permission bits for marker and cache list files written atomically.
_FILE_MODE: Final = 0o644


def work_dir_for(area_slug: str, home: Path, fstab: Path | None) -> Path | None:
    """No external scratch routing is active here; always returns None."""
    del area_slug, home, fstab
    return None


def default_work_dir(area_slug: str) -> Path | None:
    """The scratch work folder for `area_slug` on this machine, or None when unconfigured."""
    return work_dir_for(area_slug, Path.home(), LIVE_FSTAB)


def _refuse_non_regular(path: Path) -> None:
    """Raise UsageError when `path` is a symlink or a directory."""
    if path.is_symlink() or path.is_dir():
        raise UsageError(f"{path} is not a regular file; refusing to update it")


def _atomic_replace_text(target: Path, text: str) -> None:
    """Write `text` (UTF-8, LF) to `target` atomically via a sibling temp file."""
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
        delete=False,
    )
    tmp_path = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, _FILE_MODE)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _relative_cache(abs_work: Path, cache: Path) -> str | None:
    """`cache` relative to `abs_work` as a POSIX path if it is a safe non-symlink dir, else None."""
    abs_cache = Path(os.path.abspath(cache))
    if (
        abs_cache == abs_work
        or not abs_cache.is_relative_to(abs_work)
        or not os.path.lexists(abs_cache)
        or not abs_cache.is_dir()
    ):
        return None
    rel = abs_cache.relative_to(abs_work)
    if any(
        abs_work.joinpath(*rel.parts[:depth]).is_symlink()
        for depth in range(1, len(rel.parts) + 1)
    ):
        return None
    return rel.as_posix()


def record_caches(work: Path, caches: Sequence[Path]) -> Path | None:
    """Merge existing non-symlink `caches` under `work` into `<work>/.scratch-caches`.

    Returns the caches file path when written, or None when none of `caches` exists safely
    under `work`. Existing entries in `.scratch-caches` are preserved, deduplicated, and
    sorted.
    """
    abs_work = Path(os.path.abspath(work))
    new_entries = [
        entry
        for path in caches
        if (entry := _relative_cache(abs_work, path)) is not None
    ]
    if not new_entries:
        return None
    target = work / CACHES_FILE
    _refuse_non_regular(target)
    existing: set[str] = set()
    if target.is_file():
        try:
            content = cs_plan.read_regular_bytes(
                target, max_bytes=MAX_CACHES_BYTES
            ).decode("utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise UsageError(f"cannot read {target}: {exc}") from exc
        for raw in content.splitlines():
            line = raw.strip()
            if line:
                existing.add(line)
    merged = sorted(existing | set(new_entries))
    _atomic_replace_text(target, "\n".join(merged) + "\n")
    return target


def write_done_marker(work: Path, *, reason: str) -> Path:
    """Write `<work>/.scratch-done` atomically with a UTC ISO 8601 timestamp and `reason`."""
    marker = work / DONE_MARKER
    _refuse_non_regular(marker)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _atomic_replace_text(marker, f"{stamp} {reason}\n")
    return marker
