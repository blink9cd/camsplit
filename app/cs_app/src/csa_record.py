"""Dock record tracking helpers for Camsplit Review stage updates."""

from __future__ import annotations

from pathlib import Path

import cd_record


def has_tracked_record(work: Path, tape: Path, split_run: Path, split_rel: str) -> bool:
    """True when *work* tracks *tape* directly or holds a record naming *split_rel*."""
    if cd_record.latest_record(work, tape) is not None:
        return True
    dock_dir = split_run.parent / cd_record.RECORD_DIR
    if not dock_dir.is_dir() or not cd_record._strictly_inside(work, dock_dir):
        return False
    numbered = [
        (int(match.group(1)), path)
        for path in dock_dir.iterdir()
        if (match := cd_record._RUN_NAME.fullmatch(path.name))
        and not path.is_symlink()
        and path.is_dir()
    ]
    for _number, path in sorted(numbered, reverse=True):
        rec = cd_record._parsed(path / cd_record.RECORD_FILE)
        if rec is not None and rec["split_run"] == split_rel:
            return True
    return False


def maybe_update_dock_record(
    work: Path | None,
    tape: Path,
    split_run: Path,
    output_dir: Path,
    clip_rows: list[cd_record.ClipRow],
) -> None:
    """Write a fresh schema-1 Dock record when *work* already tracks *tape* or *split_run*."""
    if work is None:
        return
    try:
        split_rel = split_run.resolve().relative_to(work.resolve()).as_posix()
        out_rel = output_dir.resolve().relative_to(work.resolve()).as_posix()
    except ValueError:
        return
    if not has_tracked_record(work, tape, split_run, split_rel):
        return
    record: cd_record.DockRecord = {
        "schema": cd_record.SCHEMA,
        "tape": str(tape),
        "split_run": split_rel,
        "categorize_run": out_rel,
        "clips": clip_rows,
    }
    try:
        cd_record.write_record(work, tape, record)
    except OSError:
        return
