"""One tape through every detector: probe, features, audio, cuts, the stamp clock, decide.

`analyze_tape` runs the stages in order and writes the outcome into a new numbered run
folder, `<work>/<slug>/run-NN/`: `signals.json` (cs_signals), written before the
decision so `replan` can decide again from it, `plan.json` (cs_plan) and `report.html`
with its thumbnails (cs_report), and `clock.log` under `.scratch/clock` (plus raw stamp
crops when `keep_clock_scratch` is set). Every stage is a
field of `Stages`, so a test replaces each with a fake; `default_stages` binds the real
modules, which need ffmpeg, ffprobe, and tesseract on PATH.

The tape is only ever read, never changed: it is fingerprinted before any stage
runs and checked after the last, and a change raises InputChangedError (exit 1).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
import shutil
import tempfile

import cs_area
import cs_audio
import cs_audio_step
import cs_clock
import cs_cuts
import cs_decide
import cs_frames
import cs_junk
import cs_locate
import cs_plan
import cs_probe
import cs_progress
import cs_report
import cs_scratch
import cs_signals
from cs_types import (
    AudioSample,
    ClockReading,
    CutCandidate,
    FrameFeatures,
    FrameScores,
    ProbeFacts,
    Signals,
    StampBox,
)

#: The plan file's name inside a run folder.
PLAN_NAME = "plan.json"
#: Where `clock.log` (and, with `keep_clock_scratch`, raw stamp crops) go inside a run folder.
CLOCK_SCRATCH = Path(".scratch") / "clock"


@dataclass(frozen=True)
class AnalyzeSettings:
    """Every tunable analyze uses.

    The decision rules, the junk rules, the cut detector, and its thresholds.
    """

    decide: cs_decide.DecideConfig = field(default_factory=cs_decide.DecideConfig)
    junk: cs_junk.JunkConfig = field(default_factory=cs_junk.JunkConfig)
    cut_detector: str = cs_cuts.DEFAULT_DETECTOR
    cut_threshold: float = cs_cuts.DEFAULT_CUT_THRESHOLD
    cut_pair_threshold: float = cs_cuts.DEFAULT_PAIR_THRESHOLD
    keep_clock_scratch: bool = False


@dataclass(frozen=True)
class Stages:
    """The seams analyze_tape calls, one per stage; the unit tests replace each.

    `cuts` returns DetectedCuts, whose `frames` is None from the scenedetect detector.
    """

    probe: Callable[[Path], ProbeFacts]
    features: Callable[[Path, float], Iterable[FrameFeatures]]
    audio: Callable[[Path, float, bool], Sequence[AudioSample]]
    cuts: Callable[[Path], cs_cuts.DetectedCuts]
    locate: Callable[[Path, ProbeFacts, Path], StampBox | None]
    clock: Callable[[Path, ProbeFacts, StampBox, Path], Sequence[ClockReading]]
    report: Callable[[Path, cs_plan.Plan, Path], Path]
    audio_steps: Callable[
        [Path, float, bool, Sequence[CutCandidate], FrameScores | None],
        tuple[float, ...] | None,
    ] = cs_audio_step.measure_audio_steps


def settings_doc(settings: AnalyzeSettings) -> dict[str, object]:
    """The settings as plan.json's plain `settings` object: every option, by name."""
    return {
        "decide": asdict(settings.decide),
        "junk": asdict(settings.junk),
        "cut_detector": settings.cut_detector,
        "cut_threshold": settings.cut_threshold,
        "cut_pair_threshold": settings.cut_pair_threshold,
    }


def _probe(tape: Path) -> ProbeFacts:
    """The probe stage: cs_probe.probe."""
    return cs_probe.probe(tape)


def _features(tape: Path, duration: float) -> Iterable[FrameFeatures]:
    """The feature stage: cs_frames.stream_features."""
    return cs_frames.stream_features(tape, duration)


def _audio(tape: Path, duration: float, has_audio: bool) -> Sequence[AudioSample]:
    """The audio stage: cs_audio.stream_audio."""
    return cs_audio.stream_audio(tape, duration, has_audio)


def _locate(tape: Path, facts: ProbeFacts, scratch: Path) -> StampBox | None:
    """The stamp-finding stage: cs_locate.locate_stamp."""
    return cs_locate.locate_stamp(tape, facts, scratch)


def _clock(
    tape: Path, facts: ProbeFacts, box: StampBox, scratch: Path
) -> Sequence[ClockReading]:
    """The clock-reading stage: cs_clock.read_clock."""
    return cs_clock.read_clock(tape, facts, box, scratch)


def _audio_steps(
    tape: Path,
    duration: float,
    has_audio: bool,
    cuts: Sequence[CutCandidate],
    frames: FrameScores | None,
) -> tuple[float, ...] | None:
    """The audio spectral step stage: cs_audio_step.measure_audio_steps."""
    return cs_audio_step.measure_audio_steps(tape, duration, has_audio, cuts, frames)


def _report(run_dir: Path, plan: cs_plan.Plan, tape: Path) -> Path:
    """The report stage: cs_report.write_report, with the run folder first."""
    return cs_report.write_report(run_dir, plan, tape)


def default_stages(settings: AnalyzeSettings) -> Stages:
    """The real stages; an unknown cut detector is a UsageError here, before any tape.

    Each wrapper looks its module's function up when it runs, not when it is bound.
    """
    detector = cs_cuts.make_detector(
        settings.cut_detector,
        threshold=settings.cut_threshold,
        pair_threshold=settings.cut_pair_threshold,
    )
    return Stages(
        probe=_probe,
        features=_features,
        audio=_audio,
        cuts=detector.detect_scored,
        locate=_locate,
        clock=_clock,
        report=_report,
        audio_steps=_audio_steps,
    )


def _run_clock_stages(
    tape: Path,
    facts: ProbeFacts,
    run: Path,
    settings: AnalyzeSettings,
    stages: Stages,
    progress: cs_progress.Announce,
) -> tuple[StampBox | None, tuple[ClockReading, ...]]:
    """Run locate and clock in `run/.scratch/clock` (if kept) or a local temp folder."""
    if settings.keep_clock_scratch:
        scratch = run / CLOCK_SCRATCH
        progress()
        box = stages.locate(tape, facts, scratch)
        progress()
        clock = () if box is None else tuple(stages.clock(tape, facts, box, scratch))
        return box, clock
    with tempfile.TemporaryDirectory(prefix="camsplit-clock-") as tmp:
        scratch = Path(tmp)
        progress()
        box = stages.locate(tape, facts, scratch)
        progress()
        clock = () if box is None else tuple(stages.clock(tape, facts, box, scratch))
        log = scratch / cs_clock.LOG_NAME
        if log.is_file():
            dest = run / CLOCK_SCRATCH
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(log, dest / cs_clock.LOG_NAME)
        return box, clock


def _signals(
    tape: Path,
    facts: ProbeFacts,
    run: Path,
    settings: AnalyzeSettings,
    stages: Stages,
    progress: cs_progress.Announce,
) -> tuple[Signals, StampBox | None]:
    """Run every detector over the tape; return its signals and the stamp box found.

    `progress` is announced before each of the five detector steps, the clock's even
    when no stamp was found, so a tape counts the same steps either way.
    """
    progress()
    audio = stages.audio(tape, facts.duration, facts.has_audio)
    progress()
    junk = cs_junk.classify_all(
        stages.features(tape, facts.duration), audio, settings.junk
    )
    progress()
    cuts, frames = stages.cuts(tape)
    steps = stages.audio_steps(tape, facts.duration, facts.has_audio, cuts, frames)
    if frames is not None and steps is not None:
        frames = frames._replace(audio_step=steps)
    box, clock = _run_clock_stages(tape, facts, run, settings, stages, progress)
    step = cs_junk.SAMPLE_STEP_S
    signals = Signals(facts.duration, step, junk, tuple(cuts), clock, frames)
    return signals, box


def _place(box: StampBox | None) -> tuple[int, int, int, int] | None:
    """The stamp's place as the plan records it, four ints, without its level."""
    return None if box is None else (box.x, box.y, box.w, box.h)


def analyze_tape(
    tape: Path,
    work: Path,
    settings: AnalyzeSettings,
    stages: Stages,
    *,
    tool_version: str,
    progress: cs_progress.Announce = cs_progress.silent,
    slug: str | None = None,
) -> Path:
    """Analyze one tape into a new `work/<slug>/run-NN`; return that run folder.

    The work folder is checked against the tape's input folder first, and the run folder
    is made right after the probe, so every scratch file lands inside it. A
    failure after that leaves the folder, with whatever was written, and re-raises.
    `tool_version` is recorded in the plan. `progress` is announced as each of seven
    steps starts: the five detectors, the plan, and the report.
    """
    tape_slug = cs_area.slug(tape.stem) if slug is None else slug
    cs_area.check_output_allowed(work, [tape])
    # The run folder's parent too: work/<slug> may be a link into the inputs.
    cs_area.check_output_allowed(work / tape_slug, [tape])
    before = cs_area.fingerprint_input(tape)
    facts = stages.probe(tape)
    cs_area.mark_work_root(work)
    run = cs_area.new_run_dir(work / tape_slug)
    signals, box = _signals(tape, facts, run, settings, stages, progress)
    saved = cs_signals.SignalsFile(
        cs_plan.tape_id(tape, facts),
        tape_slug,
        _place(box),
        settings_doc(settings),
        tool_version,
        signals,
    )
    # Saved before deciding, so a run that fails in decide still leaves its signals.
    cs_signals.save_signals(run / cs_signals.SIGNALS_NAME, saved)
    progress()
    plan = cs_signals.plan_from_signals(
        saved, settings.decide, saved.settings, tool_version
    )
    cs_plan.save_plan(run / PLAN_NAME, plan)
    progress()
    stages.report(run, plan, tape)
    cs_scratch.record_caches(
        work, (run / CLOCK_SCRATCH.parts[0], run / cs_report.THUMBS_DIR)
    )
    cs_area.confirm_unchanged(tape, before)
    return run
