"""`reclock`: re-run only stamp location and clock reading on a run's saved signals.json.

Preserves the expensive junk, cuts, and per-frame scores from an earlier `analyze` run,
probing the tape to verify its identity and dimensions, then running only
`cs_locate.locate_stamp` and `cs_clock.read_clock`. Writes a new `signals.json`,
`plan.json`, and `.scratch/clock/clock.log` (plus raw stamp crops when
`keep_clock_scratch` is set) into the next free `run-NN` folder under `<work>/<slug>/`,
never overwriting or deleting prior outputs.

The tape is only ever read: it is fingerprinted before probing and confirmed unchanged
after writing the run's outputs, and any mid-run change raises InputChangedError (exit 1).
`default_stages` binds the real modules, which need ffmpeg, ffprobe, and tesseract on PATH.
"""

from __future__ import annotations

import math
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import cs_analyze
import cs_area
import cs_clock
import cs_locate
import cs_plan
import cs_probe
import cs_replan
import cs_scratch
import cs_signals
from cs_decide import DecideConfig
from cs_errors import InputError
from cs_types import ClockReading, ProbeFacts, StampBox

#: The settings key naming the signals file a reclocked run was built from.
RECLOCKED_FROM = "reclocked_from"


@dataclass(frozen=True)
class ReclockStages:
    """The seams `reclock` calls, one per stage; unit tests replace each."""

    probe: Callable[[Path], ProbeFacts]
    locate: Callable[[Path, ProbeFacts, Path], StampBox | None]
    clock: Callable[[Path, ProbeFacts, StampBox, Path], Sequence[ClockReading]]


def _probe(tape: Path) -> ProbeFacts:
    """The probe stage: cs_probe.probe."""
    return cs_probe.probe(tape)


def _locate(tape: Path, facts: ProbeFacts, scratch: Path) -> StampBox | None:
    """The stamp-finding stage: cs_locate.locate_stamp."""
    return cs_locate.locate_stamp(tape, facts, scratch)


def _clock(
    tape: Path, facts: ProbeFacts, box: StampBox, scratch: Path
) -> Sequence[ClockReading]:
    """The clock-reading stage: cs_clock.read_clock."""
    return cs_clock.read_clock(tape, facts, box, scratch)


def default_stages() -> ReclockStages:
    """The real stages; each wrapper looks its module's function up when it runs."""
    return ReclockStages(probe=_probe, locate=_locate, clock=_clock)


def _check_signals_match(
    recorded: cs_plan.TapeId, path: Path, facts: ProbeFacts
) -> None:
    """Raise InputError unless `path` matches `recorded` in size, duration, and head hash."""
    if not math.isfinite(facts.fps) or facts.fps <= 0:
        raise InputError(f"cannot compare durations at frame rate {facts.fps}")
    if not math.isfinite(facts.duration):
        raise InputError(f"cannot compare a tape whose duration is {facts.duration}")
    if path.stat().st_size != recorded.size:
        raise InputError("signals file is for a different tape: its size differs")
    if abs(facts.duration - recorded.duration) > 1.0 / facts.fps:
        raise InputError("signals file is for a different tape: its duration differs")
    if cs_plan.tape_id(path, facts).head_sha256 != recorded.head_sha256:
        raise InputError(
            "signals file is for a different tape: its opening bytes differ"
        )


def _run_clock_stages(
    tape: Path,
    facts: ProbeFacts,
    run: Path,
    keep_clock_scratch: bool,
    stages: ReclockStages,
) -> tuple[StampBox | None, tuple[ClockReading, ...]]:
    """Run locate and clock in `run/.scratch/clock` (if kept) or a local temp folder."""
    if keep_clock_scratch:
        scratch = run / cs_analyze.CLOCK_SCRATCH
        box = stages.locate(tape, facts, scratch)
        clock = () if box is None else tuple(stages.clock(tape, facts, box, scratch))
        return box, clock
    with tempfile.TemporaryDirectory(prefix="camsplit-clock-") as tmp:
        scratch = Path(tmp)
        box = stages.locate(tape, facts, scratch)
        clock = () if box is None else tuple(stages.clock(tape, facts, box, scratch))
        log = scratch / cs_clock.LOG_NAME
        if log.is_file():
            dest = run / cs_analyze.CLOCK_SCRATCH
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(log, dest / cs_clock.LOG_NAME)
        return box, clock


def _place(box: StampBox | None) -> tuple[int, int, int, int] | None:
    """The stamp's place as signals.json and plan.json record it, four ints."""
    return None if box is None else (box.x, box.y, box.w, box.h)


def reclock(
    tape: Path,
    signals: Path,
    work: Path,
    decide: DecideConfig,
    stages: ReclockStages,
    *,
    tool_version: str,
    keep_clock_scratch: bool = False,
) -> Path:
    """Re-run locate and clock on `tape`, preserving non-clock signals from `signals`.

    Validates `signals`, `work`, and `tape` identity before allocating the next free
    `run-NN` folder under `work / saved.slug`. Saves `signals.json` before deciding so a
    failure in decide still leaves the new signals. Confirms `tape` is unchanged before
    returning the new run folder.
    """
    saved = cs_signals.load_signals(signals)
    cs_area.refuse_a_file_as_work(work)
    tape_dir = work / saved.slug
    for target in (work, tape_dir):
        cs_area.check_output_allowed(target, [tape, signals])
    before = cs_area.fingerprint_input(tape)
    facts = stages.probe(tape)
    _check_signals_match(saved.tape, tape, facts)
    cs_area.mark_work_root(work)
    run = cs_area.new_run_dir(tape_dir)
    box, clock = _run_clock_stages(tape, facts, run, keep_clock_scratch, stages)
    new_signals = replace(saved.signals, clock=clock)
    settings = {
        **saved.settings,
        "decide": asdict(decide),
        RECLOCKED_FROM: cs_replan.recorded_name(signals),
    }
    new_saved = cs_signals.SignalsFile(
        saved.tape,
        saved.slug,
        _place(box),
        settings,
        tool_version,
        new_signals,
    )
    cs_signals.save_signals(run / cs_signals.SIGNALS_NAME, new_saved)
    plan = cs_signals.plan_from_signals(new_saved, decide, settings, tool_version)
    cs_plan.save_plan(run / cs_analyze.PLAN_NAME, plan)
    cs_scratch.record_caches(work, (run / cs_analyze.CLOCK_SCRATCH.parts[0],))
    cs_area.confirm_unchanged(tape, before)
    return run
