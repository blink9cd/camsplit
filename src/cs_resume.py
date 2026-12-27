"""Detect completed analyze or split runs under a work folder for `--resume`.

Read-only: inspects existing `work/<slug>/run-NN` folders without modifying or deleting
any partial run. A run counts as complete only when its `plan.json`
matches the input tape's name, size, and head SHA-256, `report.html` exists, and (for
`split`) a `splits*.csv` and `clips*` folder exist beside it — plus a complete matching
`clean*/clean.json` when cleaning is enabled.
"""

from __future__ import annotations

import csv
import functools
import io
import json
import os
import re
import stat
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import cs_analyze
import cs_categorize_inputs
import cs_clean
import cs_clean_record
import cs_cut
import cs_plan
import cs_report
from cs_errors import CamsplitError

_RUN_RE = re.compile(r"^run-(\d+)$")
_CLIPS_DIR_RE = re.compile(r"^clips(?:-\d+)?$")
_CLEAN_DIR_RE = re.compile(r"^clean(?:-\d+)?$")
_SPLITS_GLOB = "splits*.csv"
MAX_SPLITS_BYTES: Final = 4 * 1024 * 1024


def is_symlink_or_reparse(path: Path) -> bool:
    """True when `path` is a symlink or Windows reparse point."""
    if path.is_symlink():
        return True
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _run_dirs(tape_dir: Path) -> list[Path]:
    """Existing non-symlink `run-NN` directories under `tape_dir`, newest number first."""
    try:
        entries = list(tape_dir.iterdir())
    except OSError:
        return []
    found: list[tuple[int, Path]] = []
    for entry in entries:
        match = _RUN_RE.match(entry.name)
        if match and not is_symlink_or_reparse(entry) and entry.is_dir():
            found.append((int(match.group(1)), entry))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in found]


def splits_matches_pair(
    splits_path: Path,
    clips_dirs: Mapping[str, Path],
    expected: set[str] | None = None,
) -> bool:
    """True when `splits_path` names one `clips*` dir holding all listed/expected regular clips."""
    try:
        text = cs_plan.read_regular_bytes(
            splits_path, max_bytes=MAX_SPLITS_BYTES
        ).decode("utf-8")
        rows = list(csv.DictReader(io.StringIO(text, newline="")))
    except (OSError, UnicodeDecodeError, ValueError, csv.Error):
        return False
    if not rows:
        return False
    folder_names: set[str] = set()
    listed_clips: set[str] = set()
    for row in rows:
        raw_file = cs_categorize_inputs.uninert(row.get("file") or "")
        if "\\" in raw_file or raw_file.count("/") != 1:
            return False
        folder_name, clip_name = raw_file.split("/")
        try:
            cs_categorize_inputs.safe_name(folder_name)
            cs_categorize_inputs.safe_name(clip_name)
        except CamsplitError:
            return False
        if folder_name in (".", "..") or clip_name.startswith("."):
            return False
        folder_names.add(folder_name)
        listed_clips.add(clip_name)
    if len(folder_names) != 1:
        return False
    clips_dir = clips_dirs.get(next(iter(folder_names)))
    if clips_dir is None:
        return False
    if expected is not None and not expected.issubset(listed_clips):
        return False
    return all(
        not is_symlink_or_reparse(clips_dir / name) and (clips_dir / name).is_file()
        for name in listed_clips
    )


def _clean_dir_complete(clean_dir: Path, clips_name: str, expected: set[str]) -> bool:
    """True when `clean_dir` has a valid complete `clean.json` and regular clips for `clips_name`."""
    record_path = clean_dir / cs_clean.RECORD_NAME
    if is_symlink_or_reparse(record_path) or not record_path.is_file():
        return False
    try:
        raw = cs_plan.read_regular_bytes(record_path, max_bytes=MAX_SPLITS_BYTES)
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return False
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != cs_clean_record.SCHEMA
        or doc.get("source") != clips_name
    ):
        return False
    rows = doc.get("clips")
    if not isinstance(rows, list):
        return False
    ok_names: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "OK":
            return False
        name = row.get("file")
        if not isinstance(name, str) or name != Path(name).name or name.startswith("."):
            return False
        ok_names.add(name)
    if not expected.issubset(ok_names):
        return False
    return all(
        not is_symlink_or_reparse(clean_dir / name) and (clean_dir / name).is_file()
        for name in ok_names
    )


def _has_clean_for(run: Path, clips_name: str, expected: set[str]) -> bool:
    """True when `run` holds a complete non-symlink `clean*` dir for `clips_name`."""
    return any(
        not is_symlink_or_reparse(p)
        and p.is_dir()
        and _CLEAN_DIR_RE.match(p.name)
        and _clean_dir_complete(p, clips_name, expected)
        for p in run.iterdir()
    )


def _has_cut_outputs(
    run: Path, plan: cs_plan.Plan, *, need_clean: bool = False
) -> bool:
    """True when `run` holds a matching (splits*.csv, clips*) pair (and clean* if required)."""
    splits_files = [
        p
        for p in run.glob(_SPLITS_GLOB)
        if not is_symlink_or_reparse(p) and p.is_file() and not p.name.startswith(".")
    ]
    if not splits_files:
        return False
    clips_dirs = {
        p.name: p
        for p in run.iterdir()
        if not is_symlink_or_reparse(p) and p.is_dir() and _CLIPS_DIR_RE.match(p.name)
    }
    if not clips_dirs:
        return False
    if not plan.clips:
        return True
    expected = {cs_cut.clip_name(plan.slug, c.index) for c in plan.clips}
    for splits_path in splits_files:
        for name, cdir in clips_dirs.items():
            if splits_matches_pair(splits_path, {name: cdir}, expected):
                if not need_clean or _has_clean_for(run, name, expected):
                    return True
    return False


def completed_run(
    tape: Path,
    work: Path,
    slug: str,
    *,
    need_cut: bool,
    need_clean: bool = False,
) -> Path | None:
    """Return the latest completed `run-NN` for `tape` under `work/slug`, or None."""
    tape_dir = work / slug
    if is_symlink_or_reparse(tape_dir) or not tape_dir.is_dir():
        return None
    for run in _run_dirs(tape_dir):
        plan_path = run / cs_analyze.PLAN_NAME
        report_path = run / cs_report.REPORT_NAME
        if (
            is_symlink_or_reparse(plan_path)
            or not plan_path.is_file()
            or is_symlink_or_reparse(report_path)
            or not report_path.is_file()
        ):
            continue
        try:
            plan = cs_plan.load_plan(plan_path)
            if not cs_plan.tape_matches_file(plan.tape, tape):
                continue
            if need_cut and not _has_cut_outputs(run, plan, need_clean=need_clean):
                continue
        except (CamsplitError, OSError):
            continue
        return run
    return None


def skip_or_run(
    tape: Path,
    work: Path,
    slug: str,
    *,
    resume: bool,
    need_cut: bool,
    need_clean: bool = False,
    run: Callable[[], bool],
    safe: Callable[[object], str],
) -> bool:
    """Skip `tape` with a SKIP line when `resume` finds a completed run, else call `run`."""
    if resume:
        existing = completed_run(
            tape, work, slug, need_cut=need_cut, need_clean=need_clean
        )
        if existing is not None:
            print(f"SKIP {safe(tape)} -> {safe(existing)}", file=sys.stdout)
            return True
    return run()


def run_batch(
    pairs: list[tuple[Path, str, Path]],
    *,
    resume: bool,
    need_cut: bool,
    need_clean: bool = False,
    run_one: Callable[[Path, Path, str], bool],
    safe: Callable[[object], str],
) -> int:
    """Run or skip each `(tape, slug, root)` pair; return 0 if all passed, else 1."""
    passed = [
        skip_or_run(
            tape,
            root,
            slug,
            resume=resume,
            need_cut=need_cut,
            need_clean=need_clean,
            run=functools.partial(run_one, tape, root, slug),
            safe=safe,
        )
        for tape, slug, root in pairs
    ]
    return 0 if all(passed) else 1
