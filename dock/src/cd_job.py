"""Run one tape through camsplit's `split`, optional `clean`, and `categorize`, and record the outcome.

The Dock app runs this for each tape queued. It checks the work folder, runs split with
`--progress-lines` and the split settings, runs categorize on the clips split made, and
relays every line either prints as it arrives, so the app's progress bar moves. A
finished run prints the clip counts and the record folder:

    clips <n> · dated <d> · look <k>
    record: <slug>/dock/run-NN/

Exit codes: 0 finished (clips may still need a look), 1 split or categorize failed as a
whole, 2 the work folder is unusable, 130 stopped. The kit's Stop sends SIGINT to the
whole process group, so camsplit gets it directly; this runner waits for it to wind down
(categorize stops its own Ollama server) before it reports `stopped`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final

import cd_clean_step
import cd_record
import cd_route
import cs_cut
import cs_plan
import cs_resume
from cs_errors import CamsplitError

#: How long a stopped child may take to wind down before it is killed.
STOP_WAIT_SECONDS: Final = 60.0
#: How long a child may linger after closing its output before it is killed.
REAP_SECONDS: Final = 30.0
#: Exit codes: finished, failed, unusable work folder, stopped.
FINISHED, FAILED, USAGE, STOPPED = 0, 1, 2, 130
#: Categorize's exit codes for a run that reached its total line: all passed, some failed.
CATEGORIZE_FINISHED: Final = (0, 1)
#: The files split leaves beside its clips folder.
PLAN_NAME: Final = "plan.json"
SPLITS_GLOB: Final = "splits*.csv"
#: Categorize's record in its run folder.
CATEGORIZE_RECORD: Final = "categorize.json"
#: The clip count closing split's OK line, and categorize's total line.
_CLIP_COUNT: Final = re.compile(r" \((\d+) clips\)$")
_TOTAL_LINE: Final = re.compile(r"^\d+ clips: \d+ passed, \d+ failed -> (.+)$")
#: What separates a result line's subject from the path it names.
_ARROW: Final = " -> "


class JobFailed(Exception):
    """A step failed as a whole; the message is the job's one stderr line."""


class Stopped(Exception):
    """Stop's SIGINT arrived while a step ran, and that step has wound down."""


@dataclass
class Finished:
    """One child's exit code and the lines it printed to each stream."""

    code: int
    lines: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _say(message: str) -> None:
    """Print *message* to stderr: the job's reason, as the kit shows it."""
    print(message, file=sys.stderr, flush=True)


def _drain(stream: IO[str], into: list[str]) -> None:
    """Keep every line of *stream* in *into*, so a chatty child never blocks on stderr."""
    for line in stream:
        into.append(line.rstrip("\n"))


def _stop(proc: subprocess.Popen[str]) -> None:
    """Wait for a child already sent Stop's SIGINT; kill it if it outlasts the wait."""
    try:
        proc.wait(timeout=STOP_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=REAP_SECONDS)


def _reap(proc: subprocess.Popen[str]) -> int:
    """The exit code of a child whose output has ended; killed if it lingers."""
    try:
        return proc.wait(timeout=REAP_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait(timeout=REAP_SECONDS)


def run_child(argv: Sequence[str], step: str) -> Finished:
    """Run *argv*, relaying each stdout line as it arrives; return how it ended.

    Raises Stopped when Stop's SIGINT interrupts it, and JobFailed, naming *step*, when
    the program cannot be started at all.
    """
    try:
        proc = subprocess.Popen(
            list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )  # fmt: skip
    except OSError as error:
        raise JobFailed(f"{step}: cannot start: {error}") from error
    finished = Finished(code=0)
    assert proc.stdout is not None and proc.stderr is not None  # narrows: both PIPE
    drain = threading.Thread(
        target=_drain, args=(proc.stderr, finished.errors), daemon=True
    )
    try:
        # Started inside the try, so a SIGINT landing as it starts still reaps the child.
        drain.start()
        for line in proc.stdout:
            text = line.rstrip("\n")
            finished.lines.append(text)
            print(text, file=sys.stdout, flush=True)
        finished.code = _reap(proc)
    except KeyboardInterrupt:
        _stop(proc)
        raise Stopped from None
    finally:
        if drain.ident is not None:  # started; joining a thread never started raises
            drain.join(timeout=REAP_SECONDS)
        proc.stdout.close()
        if not drain.is_alive():
            proc.stderr.close()
    return finished


def work_problem(work: Path) -> str | None:
    """Why *work* cannot take camsplit's runs, or None when it can."""
    if "\x00" in str(work):
        return "invalid work folder path"
    if not work.exists():
        return f"{work} does not exist"
    if not work.is_dir():
        return f"{work} is not a folder"
    if not os.access(work, os.W_OK | os.X_OK):
        return f"{work} is not writable"
    return None


def _split_reason(tape: Path, finished: Finished) -> str:
    """Split's own reason: its FAIL line's, else its last error line, else its code."""
    prefix = f"FAIL {tape}: "
    for line in reversed(finished.lines):
        if line.startswith(prefix):
            return line.removeprefix(prefix)
    if finished.errors:
        return finished.errors[-1]
    return f"exited {finished.code}"


def _expected_clips(run_dir: Path) -> set[str] | None:
    """Planned clip names from `run_dir/plan.json`, or None when absent."""
    plan_path = run_dir / PLAN_NAME
    if not os.path.lexists(plan_path):
        return None
    plan = cs_plan.load_plan(plan_path)
    return {cs_cut.clip_name(plan.slug, c.index) for c in plan.clips}


def _latest_clips_dir(run_dir: Path) -> tuple[Path, int] | None:
    """Latest `clips*` folder inside a resumed *run_dir* and its `.mp4` count, or None."""
    try:
        entries = list(run_dir.iterdir())
        splits_entries = list(run_dir.glob(SPLITS_GLOB))
    except OSError:
        return None
    candidates: list[tuple[int, Path]] = []
    for entry in entries:
        if cs_resume.is_symlink_or_reparse(entry) or not entry.is_dir():
            continue
        if entry.name == "clips":
            candidates.append((1, entry))
        elif entry.name.startswith("clips-"):
            suffix = entry.name.removeprefix("clips-")
            if suffix.isascii() and suffix.isdigit():
                candidates.append((int(suffix), entry))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    splits_files = [
        p
        for p in splits_entries
        if not cs_resume.is_symlink_or_reparse(p)
        and p.is_file()
        and not p.name.startswith(".")
    ]
    try:
        expected = _expected_clips(run_dir)
    except (CamsplitError, OSError):
        return None
    chosen: Path | None = None
    for _, folder in candidates:
        if any(
            cs_resume.splits_matches_pair(s, {folder.name: folder}, expected)
            for s in splits_files
        ):
            chosen = folder
            break
    if chosen is None:
        return None
    clips = chosen
    count = sum(
        1
        for f in clips.glob("*.mp4")
        if not cs_resume.is_symlink_or_reparse(f)
        and f.is_file()
        and not f.name.startswith(".")
        and not f.name.endswith(cs_cut.PART_SUFFIX)
    )
    return clips, count


def _clips_folder(tape: Path, finished: Finished) -> tuple[Path, int] | None:
    """The clips folder and clip count split's last OK or SKIP line names, or None."""
    ok_prefix = f"OK {tape}{_ARROW}"
    skip_prefix = f"SKIP {tape}{_ARROW}"
    for line in reversed(finished.lines):
        if line.startswith(ok_prefix):
            named = line.removeprefix(ok_prefix)
        elif line.startswith("OK ") and _ARROW in line:
            named = line.rsplit(_ARROW, 1)[1]
        elif line.startswith(skip_prefix):
            return _latest_clips_dir(Path(line.removeprefix(skip_prefix)))
        elif line.startswith("SKIP ") and _ARROW in line:
            return _latest_clips_dir(Path(line.rsplit(_ARROW, 1)[1]))
        else:
            continue
        count = _CLIP_COUNT.search(named)
        if count is not None:
            return Path(named[: count.start()]), int(count.group(1))
    return None


def splits_for(clips: Path) -> Path:
    """The splits file beside *clips* that lists it; JobFailed when none does.

    A re-cut run folder holds `splits.csv` and `splits-2.csv`, one per clips folder, so
    the one whose rows name this clips folder is the pair categorize must get.
    """
    try:
        expected = _expected_clips(clips.parent)
        candidates = sorted(clips.parent.glob(SPLITS_GLOB))
    except (CamsplitError, OSError) as error:
        raise JobFailed(
            f"split: cannot inspect splits in {clips.parent}: {error}"
        ) from error
    for splits in candidates:
        if (
            not cs_resume.is_symlink_or_reparse(splits)
            and splits.is_file()
            and not splits.name.startswith(".")
            and cs_resume.splits_matches_pair(splits, {clips.name: clips}, expected)
        ):
            return splits
    raise JobFailed(f"split: no splits file in {clips.parent} names {clips.name}")


def run_split(
    base: Sequence[str], tape: Path, work: Path, settings: Sequence[str]
) -> Path:
    """Run split on *tape* into *work*; return the clips folder it made."""
    argv = [*base, "split", "--input", str(tape), "--work", str(work),
            "--no-clean", "--progress-lines", *settings]  # fmt: skip
    finished = run_child(argv, "split")
    if finished.code != 0:
        raise JobFailed(f"split: {_split_reason(tape, finished)}")
    named = _clips_folder(tape, finished)
    if named is None:
        raise JobFailed("split: it named no clips folder")
    clips, count = named
    if count == 0:
        # Ruled a failed job: a tape with no clips has nothing for categorize to sort.
        raise JobFailed("split: no clips")
    return clips


_clean_candidates = cd_clean_step.clean_candidates
_reusable_clean_dir = cd_clean_step.reusable_clean_dir


def run_clean(
    base: Sequence[str],
    clips: Path,
    mode: str,
    clean_args: Sequence[str] = (),
) -> Path:
    """Run `clean` (video or video+audio) on *clips* with *clean_args*; return clean folder."""
    return cd_clean_step.run_clean(base, clips, mode, clean_args, run_child, JobFailed)


def _apply_resume_scope(
    split_args: Sequence[str], cat_args: Sequence[str], scope: str
) -> tuple[list[str], list[str]]:
    """Keep `--resume` only on the commands selected by *scope*."""
    split_out = [
        a for a in split_args if not (a == "--resume" and scope == "categorize")
    ]
    cat_out = [a for a in cat_args if not (a == "--resume" and scope == "split")]
    return split_out, cat_out


def run_categorize(
    base: Sequence[str],
    clips: Path,
    work: Path,
    settings: Sequence[str],
    *,
    splits: Path | None = None,
) -> Path:
    """Run categorize on *clips*; return its run folder, from its total line."""
    splits_path = splits_for(clips) if splits is None else splits
    argv = [*base, "categorize", "--clips-dir", str(clips),
            "--plan", str(clips.parent / PLAN_NAME), "--splits", str(splits_path),
            "--work", str(work), "--progress-lines", *settings]  # fmt: skip
    finished = run_child(argv, "categorize")
    totals = [
        match.group(1)
        for line in finished.lines
        if (match := _TOTAL_LINE.match(line)) is not None
    ]
    if finished.code in CATEGORIZE_FINISHED and totals:
        return Path(totals[-1])
    reason = finished.errors[-1] if finished.errors else f"exited {finished.code}"
    raise JobFailed(f"categorize: {reason}")


def _inside(path: Path, work: Path, step: str) -> str:
    """*path* relative to *work*, links resolved; JobFailed when it lies outside."""
    try:
        relative = Path(os.path.realpath(path)).relative_to(os.path.realpath(work))
    except ValueError:
        raise JobFailed(
            f"{step}: its run folder {path} is outside the work folder"
        ) from None
    return relative.as_posix()


def categorize_doc(run_dir: Path) -> dict[str, object]:
    """The categorize.json in *run_dir*; JobFailed when it cannot be read."""
    path = run_dir / CATEGORIZE_RECORD
    try:
        raw = cd_record.read_json_bytes(path)
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise JobFailed(f"categorize: cannot read {path}: {error}") from error
    return doc if isinstance(doc, dict) else {}


def record_job(tape: Path, work: Path, clips: Path, run_dir: Path) -> None:
    """Write the tape's dock record, then print its counts and its folder."""
    split_run = _inside(clips.parent, work, "split")
    categorize_run = _inside(run_dir, work, "categorize")
    try:
        rows = cd_record.clip_rows(categorize_doc(run_dir))
    except ValueError as error:
        raise JobFailed(f"categorize: {error}") from error
    record: cd_record.DockRecord = {
        "schema": cd_record.SCHEMA, "tape": str(tape), "split_run": split_run,
        "categorize_run": categorize_run, "clips": rows,
    }  # fmt: skip
    try:
        folder = cd_record.write_record(work, tape, record)
    except OSError as error:
        raise JobFailed(f"record: {error}") from error
    clip_count, dated, look = cd_record.counts(rows)
    print(f"clips {clip_count} · dated {dated} · look {look}", file=sys.stdout)
    print(
        f"record: {folder.relative_to(work).as_posix()}/", file=sys.stdout, flush=True
    )


def run_job(tape: Path, routed: cd_route.Routed, camsplit_py: Path, python: str) -> int:
    """Run split, optional clean, and categorize on *tape* with *routed*'s settings; return the exit code.

    *python* runs *camsplit_py*. Nothing runs unless the work folder is usable.
    """
    if routed.work is None:
        _say("work folder: not set")
        return USAGE
    problem = work_problem(routed.work)
    if problem is not None:
        _say(f"work folder: {problem}")
        return USAGE
    base = [python, str(camsplit_py)]
    split_args, cat_args = _apply_resume_scope(
        routed.split, routed.categorize, routed.resume_scope
    )
    try:
        clips = run_split(base, tape, routed.work, split_args)
        splits_path = splits_for(clips)
        resume = "--resume" in split_args or "--resume" in cat_args
        if routed.clean:
            reused = (
                _reusable_clean_dir(clips, routed.clean, routed.clean_args)
                if resume
                else None
            )
            sort_dir = (
                reused
                if reused is not None
                else run_clean(base, clips, routed.clean, routed.clean_args)
            )
        else:
            sort_dir = clips
        run_dir = run_categorize(
            base, sort_dir, routed.work, cat_args, splits=splits_path
        )
        record_job(tape, routed.work, clips, run_dir)
    except JobFailed as failed:
        _say(str(failed))
        return FAILED
    except (Stopped, KeyboardInterrupt):
        # A Stop landing between the two steps finds no child to wait for.
        _say("stopped")
        return STOPPED
    return FINISHED
