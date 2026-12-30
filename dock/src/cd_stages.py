"""Standalone Dock stage actions: analyze, cut, clean, categorize, replan, compare, keep."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import cd_clean_step
import cd_job
import cd_open
import cd_record
import cd_route
import cs_area
import cs_cut
import cs_resume
from cs_errors import CamsplitError

#: Exit codes matching cd_job.
FINISHED, FAILED, USAGE, STOPPED = (
    cd_job.FINISHED,
    cd_job.FAILED,
    cd_job.USAGE,
    cd_job.STOPPED,
)
_ARROW: Final = " -> "


def _check_work(work: Path | None) -> Path:
    """Validate *work* is set and writable; raise JobFailed with a clear message otherwise."""
    if work is None:
        raise cd_job.JobFailed("work folder: not set")
    problem = cd_job.work_problem(work)
    if problem is not None:
        raise cd_job.JobFailed(f"work folder: {problem}")
    return work


def _inside(path: Path, work: Path, step: str) -> str:
    """*path* relative to *work* (symlinks resolved); JobFailed if outside *work*."""
    try:
        rel = Path(os.path.realpath(path)).relative_to(os.path.realpath(work))
    except ValueError:
        raise cd_job.JobFailed(
            f"{step}: folder {path} is outside the work folder"
        ) from None
    return rel.as_posix()


def _run_sort_key(path: Path) -> tuple[int, str]:
    """Sort key parsing `run-<N>` numerically so `run-10` ranks above `run-9`."""
    suffix = path.name.removeprefix(cs_area.RUN_PREFIX)
    if suffix.isascii() and suffix.isdigit():
        return (int(suffix), path.name)
    return (-1, path.name)


def _latest_run_dir(work: Path, tape: Path, *, required_file: str) -> Path:
    """Latest run folder for *tape* holding *required_file* inside *work*."""
    record = cd_record.latest_record(work, tape)
    if record is not None:
        candidate = cd_open.resolve_inside(work, work / record["split_run"])
        if candidate is not None and (candidate / required_file).is_file():
            return candidate
    tape_dir = work / cs_area.slug(tape.stem)
    if not tape_dir.is_dir() or cs_resume.is_symlink_or_reparse(tape_dir):
        raise cd_job.JobFailed(f"no run holding {required_file} for {tape.name}")
    try:
        entries = list(tape_dir.iterdir())
    except OSError as exc:
        raise cd_job.JobFailed(f"cannot read {tape_dir}: {exc}") from exc
    runs = sorted(
        (
            p
            for p in entries
            if p.name.startswith(cs_area.RUN_PREFIX)
            and not cs_resume.is_symlink_or_reparse(p)
            and p.is_dir()
            and (p / required_file).is_file()
        ),
        key=_run_sort_key,
        reverse=True,
    )
    if runs:
        return runs[0]
    raise cd_job.JobFailed(f"no run holding {required_file} for {tape.name}")


def latest_clips_in_run(run_dir: Path) -> Path | None:
    """Newest non-symlink `clips` or `clips-N` dir under *run_dir*, or None."""
    try:
        entries = list(run_dir.iterdir())
    except OSError:
        return None
    found: list[tuple[int, Path]] = []
    for entry in entries:
        if cs_resume.is_symlink_or_reparse(entry) or not entry.is_dir():
            continue
        if entry.name == "clips":
            found.append((1, entry))
        elif entry.name.startswith("clips-"):
            suffix = entry.name.removeprefix("clips-")
            if suffix.isascii() and suffix.isdigit():
                found.append((int(suffix), entry))
    if not found:
        return None
    found.sort(key=lambda pair: pair[0], reverse=True)
    return found[0][1]


def count_mp4s(folder: Path) -> list[Path]:
    """Sorted regular non-hidden non-part `.mp4` files inside *folder*."""
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted(
        p
        for p in entries
        if not cs_resume.is_symlink_or_reparse(p)
        and p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() == cs_cut.CLIP_SUFFIX
        and not p.name.endswith(cs_cut.PART_SUFFIX)
    )


_latest_clips_in_run = latest_clips_in_run
_count_mp4s = count_mp4s


def _write_pointer_record(
    work: Path,
    tape: Path,
    split_run: Path,
    target_run: Path,
    clips: list[cd_record.ClipRow],
) -> Path:
    """Persist a schema-1 Dock record pointing Show/Report/Review to current outputs."""
    record: cd_record.DockRecord = {
        "schema": cd_record.SCHEMA,
        "tape": str(tape),
        "split_run": _inside(split_run, work, "split"),
        "categorize_run": _inside(target_run, work, "output"),
        "clips": clips,
    }
    try:
        folder = cd_record.write_record(work, tape, record)
    except OSError as error:
        raise cd_job.JobFailed(f"record: {error}") from error
    print(
        f"record: {folder.relative_to(work).as_posix()}/", file=sys.stdout, flush=True
    )
    return folder


def _replan_allowed_options() -> frozenset[str]:
    """Return option flags accepted by `camsplit replan` (excluding `--signals`, `--work`)."""
    project_root = Path(__file__).resolve().parents[2]
    if (
        str(project_root) not in sys.path
    ):  # pragma: no cover - standalone import bootstrap
        sys.path.insert(0, str(project_root))
    import camsplit

    return cd_route.replan_options(camsplit.build_parser())


def _stage_analyze(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    split_args, _cat_args = cd_job._apply_resume_scope(
        routed.split, routed.categorize, routed.resume_scope
    )
    analyze_opts = [
        a
        for a in split_args
        if not a.startswith(("--crf=", "--preset=", "--audio-bitrate="))
    ]
    argv = [*base, "analyze", "--input", str(tape), "--work", str(work), *analyze_opts]
    done = cd_job.run_child(argv, "analyze")
    if done.code != 0:
        raise cd_job.JobFailed(f"analyze: {cd_job._split_reason(tape, done)}")
    run_dir: Path | None = None
    for line in reversed(done.lines):
        if _ARROW in line and line.startswith(("OK ", "SKIP ")):
            tail = line.rsplit(_ARROW, 1)[1]
            run_dir = Path(cd_job._CLIP_COUNT.sub("", tail))
            break
    if run_dir is None:
        raise cd_job.JobFailed("analyze: it named no run folder")
    print("analyzed 1", file=sys.stdout, flush=True)
    _write_pointer_record(work, tape, run_dir, run_dir, [])
    return FINISHED


def _stage_cut(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    run_dir = _latest_run_dir(work, tape, required_file=cd_job.PLAN_NAME)
    encode_opts = [
        a
        for a in routed.split
        if a.startswith(("--crf=", "--preset=", "--audio-bitrate="))
    ]
    argv = [
        *base,
        "cut",
        "--input",
        str(tape),
        "--plan",
        str(run_dir / cd_job.PLAN_NAME),
        *encode_opts,
    ]
    done = cd_job.run_child(argv, "cut")
    if done.code != 0:
        reason = done.errors[-1] if done.errors else f"exited {done.code}"
        raise cd_job.JobFailed(f"cut: {reason}")
    raw_dir = done.lines[-1].strip() if done.lines else ""
    clips_dir = Path(raw_dir) if raw_dir else None
    if clips_dir is None or not clips_dir.is_dir():
        raise cd_job.JobFailed("cut: it named no clips folder")
    rows: list[cd_record.ClipRow] = [
        {"name": p.name, "outcome": "undated", "date": "", "why": "not yet categorized"}
        for p in _count_mp4s(clips_dir)
    ]
    print(f"cut {len(rows)}", file=sys.stdout, flush=True)
    _write_pointer_record(work, tape, run_dir, clips_dir, rows)
    return FINISHED


def _stage_clean(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    run_dir = _latest_run_dir(work, tape, required_file=cd_job.PLAN_NAME)
    clips_dir = _latest_clips_in_run(run_dir)
    if clips_dir is None:
        raise cd_job.JobFailed(f"clean: no clips folder in {run_dir}")
    mode = routed.clean or cd_route.DEFAULT_CLEAN_MODE
    clean_dir = cd_job.run_clean(base, clips_dir, mode, routed.clean_args)
    rows: list[cd_record.ClipRow] = [
        {"name": p.name, "outcome": "undated", "date": "", "why": "not yet categorized"}
        for p in _count_mp4s(clean_dir)
    ]
    print("cleaned 1", file=sys.stdout, flush=True)
    _write_pointer_record(work, tape, run_dir, clean_dir, rows)
    return FINISHED


def _stage_categorize(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    run_dir = _latest_run_dir(work, tape, required_file=cd_job.PLAN_NAME)
    clips_dir = _latest_clips_in_run(run_dir)
    if clips_dir is None:
        raise cd_job.JobFailed(f"categorize: no clips folder in {run_dir}")
    splits_path = cd_job.splits_for(clips_dir)
    sort_dir = cd_clean_step.resolve_sort_dir(clips_dir, cd_job.JobFailed)
    _split_args, cat_args = cd_job._apply_resume_scope(
        routed.split, routed.categorize, routed.resume_scope
    )
    cat_run = cd_job.run_categorize(base, sort_dir, work, cat_args, splits=splits_path)
    cd_job.record_job(tape, work, clips_dir, cat_run)
    return FINISHED


def _stage_replan(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    run_dir = _latest_run_dir(work, tape, required_file="signals.json")
    allowed = _replan_allowed_options()
    decide_opts = [a for a in routed.split if a.split("=", 1)[0] in allowed]
    argv = [
        *base,
        "replan",
        "--signals",
        str(run_dir / "signals.json"),
        "--work",
        str(work),
        *decide_opts,
    ]
    done = cd_job.run_child(argv, "replan")
    if done.code != 0:
        reason = done.errors[-1] if done.errors else f"exited {done.code}"
        raise cd_job.JobFailed(f"replan: {reason}")
    raw_dir = done.lines[-1].strip() if done.lines else ""
    new_run = Path(raw_dir) if raw_dir else None
    if new_run is None or not (new_run / cd_job.PLAN_NAME).is_file():
        raise cd_job.JobFailed("replan: it named no run folder")
    print("replanned 1", file=sys.stdout, flush=True)
    _write_pointer_record(work, tape, new_run, new_run, [])
    return FINISHED


def _stage_compare(
    tape: Path,
    work: Path,
    base: Sequence[str],
    opener: cd_open.Opener,
    *,
    audio: bool,
) -> int:
    target = tape
    try:
        run_dir = _latest_run_dir(work, tape, required_file=cd_job.PLAN_NAME)
        clips_dir = _latest_clips_in_run(run_dir)
        if clips_dir is not None:
            mp4s = _count_mp4s(clips_dir)
            if mp4s:
                target = mp4s[0]
    except cd_job.JobFailed:
        target = tape
    argv = [*base, "compare", "--input", str(target), "--work", str(work)]
    if audio:
        argv.append("--audio")
    done = cd_job.run_child(argv, "compare")
    if done.code != 0:
        reason = done.errors[-1] if done.errors else f"exited {done.code}"
        raise cd_job.JobFailed(f"compare: {reason}")
    out_dir: Path | None = None
    for line in reversed(done.lines):
        if line.startswith("-> "):
            out_dir = Path(line.removeprefix("-> "))
            break
    if out_dir is None:
        raise cd_job.JobFailed("compare: it named no output folder")
    page = cd_open.resolve_inside(work, out_dir / "compare.html")
    if page is not None and page.is_file():
        try:
            opener([cd_open.OPEN_BIN, "--", str(page)])
        except (OSError, subprocess.SubprocessError) as error:
            raise cd_job.JobFailed(f"compare: open failed: {error}") from error
    print("compared 1", file=sys.stdout, flush=True)
    return FINISHED


def _stage_keep(
    tape: Path, work: Path, routed: cd_route.Routed, base: Sequence[str]
) -> int:
    if routed.keep_dest is None:
        cd_job._say("keep destination: not set (choose Keep destination in Settings)")
        return USAGE
    record = cd_record.latest_record(work, tape)
    if record is None:
        raise cd_job.JobFailed(f"keep: no finished run of {tape.name}")
    sources: list[str] = []
    for key in ("categorize_run", "split_run"):
        rel = record[key]
        real = cd_open.resolve_inside(work, work / rel)
        if real is not None and rel not in sources:
            sources.append(rel)
    if not sources:
        raise cd_job.JobFailed(f"keep: no outputs found for {tape.name}")
    argv = [*base, "keep", "--work", str(work)]
    for rel in sources:
        argv.extend(["--from", rel])
    argv.extend(["--dest", str(routed.keep_dest)])
    if not routed.keep_retire:
        argv.append("--no-retire")
    done = cd_job.run_child(argv, "keep")
    if done.code != 0:
        reason = done.errors[-1] if done.errors else f"exited {done.code}"
        raise cd_job.JobFailed(f"keep: {reason}")
    copied = sum(1 for line in done.lines if line.startswith("OK "))
    print(f"kept {copied}", file=sys.stdout, flush=True)
    return FINISHED


def run_stage(
    command: str,
    tape: Path,
    routed: cd_route.Routed,
    camsplit_py: Path,
    python: str,
    opener: cd_open.Opener,
) -> int:
    """Dispatch one standalone Dock stage command and return its exit code."""
    base = [python, str(camsplit_py)]
    try:
        work = _check_work(routed.work)
        if command == "analyze":
            return _stage_analyze(tape, work, routed, base)
        if command == "cut":
            return _stage_cut(tape, work, routed, base)
        if command == "clean":
            return _stage_clean(tape, work, routed, base)
        if command == "categorize":
            return _stage_categorize(tape, work, routed, base)
        if command == "replan":
            return _stage_replan(tape, work, routed, base)
        if command in ("compare", "compare-audio"):
            return _stage_compare(
                tape, work, base, opener, audio=command == "compare-audio"
            )
        return _stage_keep(tape, work, routed, base)
    except (cd_job.JobFailed, CamsplitError) as error:
        msg = str(error)
        if msg.startswith("work folder: "):
            cd_job._say(msg)
            return USAGE
        cd_job._say(msg)
        return FAILED
    except (cd_job.Stopped, KeyboardInterrupt):
        cd_job._say("stopped")
        return STOPPED
