"""Dock record tracking helpers for Camsplit Review stage updates."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import cd_record


def opt_bool(body: Mapping[str, object], key: str, default: bool) -> bool:
    """Read an optional strict boolean from *body*; raise ValueError on non-bools."""
    if key not in body or body[key] is None:
        return default
    value = body[key]
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _latest_record_for_split(
    work: Path, split_run: Path, split_rel: str
) -> cd_record.DockRecord | None:
    """Return the latest Dock record under *split_run*'s tape folder naming *split_rel*."""
    dock_dir = split_run.parent / cd_record.RECORD_DIR
    if not dock_dir.is_dir() or not cd_record.strictly_inside(work, dock_dir):
        return None
    try:
        entries = list(dock_dir.iterdir())
    except OSError:
        return None
    numbered = [
        (int(match.group(1)), path)
        for path in entries
        if (match := cd_record.RUN_NAME.fullmatch(path.name))
        and not path.is_symlink()
        and path.is_dir()
    ]
    for _number, path in sorted(numbered, reverse=True):
        rec = cd_record.parsed(path / cd_record.RECORD_FILE)
        if rec is not None and rec["split_run"] == split_rel:
            return rec
    return None


def has_tracked_record(work: Path, tape: Path, split_run: Path, split_rel: str) -> bool:
    """True when *work* tracks *tape* directly or holds a record naming *split_rel*."""
    if cd_record.latest_record(work, tape) is not None:
        return True
    return _latest_record_for_split(work, split_run, split_rel) is not None


def maybe_update_dock_record(
    work: Path | None,
    tape: Path,
    split_run: Path,
    output_dir: Path,
    clip_rows: list[cd_record.ClipRow],
) -> str | None:
    """Write a fresh schema-1 Dock record when *work* already tracks *tape* or *split_run*.

    Returns a warning string if writing the Dock record fails, else None.
    """
    if work is None:
        return None
    try:
        split_rel = split_run.resolve().relative_to(work.resolve()).as_posix()
        out_rel = output_dir.resolve().relative_to(work.resolve()).as_posix()
    except ValueError:
        return None
    try:
        if not has_tracked_record(work, tape, split_run, split_rel):
            return None
    except OSError as exc:
        return f"dock record not updated: {exc}"
    record: cd_record.DockRecord = {
        "schema": cd_record.SCHEMA,
        "tape": str(tape),
        "split_run": split_rel,
        "categorize_run": out_rel,
        "clips": clip_rows,
    }
    try:
        cd_record.write_record(work, tape, record)
    except OSError as exc:
        return f"dock record not updated: {exc}"
    return None


def find_work_root(run_dir: Path, explicit: Path | None) -> Path | None:
    """Use *explicit* when given, else infer `<work>` from `<work>/<slug>/run-NN`."""
    if explicit is not None:
        return explicit
    if len(run_dir.parents) >= 2 and run_dir.name.startswith("run-"):
        return run_dir.parents[1]
    return None


def clip_rows_placeholder(clips_dir: Path) -> list[cd_record.ClipRow]:
    """Placeholder undated clip rows pointing Show clips at a freshly cut/cleaned folder."""
    import cd_stages

    return [
        {"name": p.name, "outcome": "undated", "date": "", "why": "not yet categorized"}
        for p in cd_stages.count_mp4s(clips_dir)
    ]


def latest_categorize_run(work: Path, run_dir: Path, tape: Path | None) -> Path | None:
    """Resolve `categorize_run` from the latest Dock record for *tape* or *run_dir*, or None."""
    record = cd_record.latest_record(work, tape) if tape is not None else None
    if record is None:
        try:
            split_rel = run_dir.resolve().relative_to(work.resolve()).as_posix()
        except ValueError:
            split_rel = None
        if split_rel is not None:
            record = _latest_record_for_split(work, run_dir, split_rel)
    if record is None:
        return None
    rel = record.get("categorize_run")
    if not isinstance(rel, str) or not rel:
        return None
    import cd_open

    resolved = cd_open.resolve_inside(work, work / rel)
    return resolved if resolved is not None and resolved.is_dir() else None
