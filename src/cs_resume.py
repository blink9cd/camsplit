"""Detect completed analyze or split runs under a work folder for `--resume`.

Read-only: inspects existing `work/<slug>/run-NN` folders without modifying or deleting
any partial run. A run counts as complete only when its `plan.json`
matches the input tape's name, size, and head SHA-256, `report.html` exists, and (for
`split`) a `splits*.csv` and `clips*` folder exist beside it.
"""

from __future__ import annotations

import functools
import re
import sys
from collections.abc import Callable
from pathlib import Path

import cs_analyze
import cs_cut
import cs_plan
import cs_report
from cs_errors import CamsplitError

_RUN_RE = re.compile(r"^run-(\d+)$")
_CLIPS_DIR_RE = re.compile(r"^clips(?:-\d+)?$")
_SPLITS_GLOB = "splits*.csv"


def _run_dirs(tape_dir: Path) -> list[Path]:
    """Existing non-symlink `run-NN` directories under `tape_dir`, newest number first."""
    try:
        entries = list(tape_dir.iterdir())
    except OSError:
        return []
    found: list[tuple[int, Path]] = []
    for entry in entries:
        match = _RUN_RE.match(entry.name)
        if match and not entry.is_symlink() and entry.is_dir():
            found.append((int(match.group(1)), entry))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in found]


def _has_cut_outputs(run: Path, clip_count: int) -> bool:
    """True when `run` holds a published splits CSV and a matching clips directory."""
    has_splits = any(
        not p.is_symlink() and p.is_file() and not p.name.startswith(".")
        for p in run.glob(_SPLITS_GLOB)
    )
    if not has_splits:
        return False
    clips_dirs = [
        p
        for p in run.iterdir()
        if not p.is_symlink() and p.is_dir() and _CLIPS_DIR_RE.match(p.name)
    ]
    if not clips_dirs:
        return False
    if clip_count == 0:
        return True
    return any(
        not f.is_symlink() and f.is_file() and not f.name.startswith(".")
        for d in clips_dirs
        for f in d.glob(f"*{cs_cut.CLIP_SUFFIX}")
    )


def completed_run(tape: Path, work: Path, slug: str, *, need_cut: bool) -> Path | None:
    """Return the latest completed `run-NN` for `tape` under `work/slug`, or None."""
    tape_dir = work / slug
    if tape_dir.is_symlink() or not tape_dir.is_dir():
        return None
    for run in _run_dirs(tape_dir):
        plan_path = run / cs_analyze.PLAN_NAME
        report_path = run / cs_report.REPORT_NAME
        if (
            plan_path.is_symlink()
            or not plan_path.is_file()
            or report_path.is_symlink()
            or not report_path.is_file()
        ):
            continue
        try:
            plan = cs_plan.load_plan(plan_path)
            if not cs_plan.tape_matches_file(plan.tape, tape):
                continue
            if need_cut and not _has_cut_outputs(run, len(plan.clips)):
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
    run: Callable[[], bool],
    safe: Callable[[object], str],
) -> bool:
    """Skip `tape` with a SKIP line when `resume` finds a completed run, else call `run`."""
    if resume:
        existing = completed_run(tape, work, slug, need_cut=need_cut)
        if existing is not None:
            print(f"SKIP {safe(tape)} -> {safe(existing)}", file=sys.stdout)
            return True
    return run()


def run_batch(
    pairs: list[tuple[Path, str, Path]],
    *,
    resume: bool,
    need_cut: bool,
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
            run=functools.partial(run_one, tape, root, slug),
            safe=safe,
        )
        for tape, slug, root in pairs
    ]
    return 0 if all(passed) else 1
