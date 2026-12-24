"""Tests for cs_analyze: one tape through every stage, with the stages replaced by fakes
that return hand-built signals, and the wrappers default_stages builds over the modules."""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_analyze  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cuts  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - import follows the sys.path bootstrap above
import cs_signals  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    InputError,
    ProcessError,
    UsageError,
)
from cs_junk import JunkConfig  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    AudioSample,
    ClockReading,
    CutCandidate,
    FrameFeatures,
    FrameScores,
    ProbeFacts,
    StampBox,
)

DURATION = 20.0
FACTS = ProbeFacts(DURATION, 29.97, 720, 480, has_audio=False)
BOX = (40, 400, 220, 60)
#: The stamp the fake locate finds: BOX, with its ink level.
STAMP = StampBox(*BOX, level=230.0)
# The fake tape: content 0-8 s, a blue gap 8-10 s, content 10-20 s with a hard cut at
# 14 s where the camera's clock jumps an hour. Three clips: 0-8, 10-14, 14-20.
GAP = (8.0, 10.0)
CUT_T = 14.0
STEP = 0.1
CLOCK_STEP = 0.5
EPOCH_A = datetime(1997, 6, 14, 15, 41, 7)
EPOCH_B = datetime(2001, 3, 4, 10, 0, 0)
EPOCH_C = EPOCH_B + timedelta(hours=1)
VERSION = "9.9.9"
#: The per-frame scores the fake cut stage reports beside its one cut; the first and last
#: skip scores are unknown, as the real pass leaves them.
FRAMES = FrameScores(
    (0.0, 4.0, 30.0, 4.0), (math.nan, 5.0, 31.0, math.nan), (0.0, 0.04, 0.08, 0.12)
)

_PICTURE = {"y_mean": 120.0, "y_std": 40.0, "u_mean": 128.0, "v_mean": 128.0}
_BLUE = {"y_mean": 41.0, "y_std": 0.0, "u_mean": 240.0, "v_mean": 110.0}


def _times(step: float) -> list[float]:
    """Every sample time on a `step` grid across the tape."""
    return [round(i * step, 6) for i in range(round(DURATION / step))]


def fake_features(_tape: Path, _duration: float) -> Iterator[FrameFeatures]:
    """Picture everywhere but the blue gap."""
    for t in _times(STEP):
        look = _BLUE if GAP[0] <= t < GAP[1] else _PICTURE
        yield FrameFeatures(t=t, noise=2.0, motion=1.0, **look)


def _stamp_at(t: float) -> datetime | None:
    """The stamp the fake clock reads at `t`: none in the gap, a jump at the cut."""
    if t < GAP[0]:
        return EPOCH_A + timedelta(seconds=t)
    if t < GAP[1]:
        return None
    if t < CUT_T:
        return EPOCH_B + timedelta(seconds=t - GAP[1])
    return EPOCH_C + timedelta(seconds=t - CUT_T)


class FakeStages:
    """Hand-built signals for every stage, recording what each was called with."""

    def __init__(self, box: StampBox | None = STAMP) -> None:
        self.box = box
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def probe(self, tape: Path) -> ProbeFacts:
        self.calls.append(("probe", (tape,)))
        return FACTS

    def audio(
        self, tape: Path, duration: float, has_audio: bool
    ) -> Sequence[AudioSample]:
        self.calls.append(("audio", (tape, duration, has_audio)))
        return ()

    def cuts(self, tape: Path) -> cs_cuts.DetectedCuts:
        self.calls.append(("cuts", (tape,)))
        return cs_cuts.DetectedCuts((CutCandidate(CUT_T, "scenedetect"),), FRAMES)

    def locate(self, tape: Path, facts: ProbeFacts, scratch: Path) -> StampBox | None:
        self.calls.append(("locate", (tape, facts, scratch)))
        return self.box

    def clock(
        self,
        tape: Path,
        facts: ProbeFacts,
        box: StampBox,
        scratch: Path,
    ) -> Sequence[ClockReading]:
        self.calls.append(("clock", (tape, facts, box, scratch)))
        return tuple(ClockReading(t, _stamp_at(t), "") for t in _times(CLOCK_STEP))

    def report(self, run_dir: Path, plan: cs_plan.Plan, tape: Path) -> Path:
        self.calls.append(("report", (run_dir, plan, tape)))
        return run_dir / "report.html"

    def stages(self) -> cs_analyze.Stages:
        """These fakes as the Stages analyze_tape runs."""
        return cs_analyze.Stages(
            probe=self.probe,
            features=fake_features,
            audio=self.audio,
            cuts=self.cuts,
            locate=self.locate,
            clock=self.clock,
            report=self.report,
        )

    def called(self, name: str) -> list[tuple[object, ...]]:
        """The arguments of every call to the stage `name`, in order."""
        return [args for stage, args in self.calls if stage == name]


SETTINGS = cs_analyze.AnalyzeSettings(DecideConfig(), JunkConfig(), "pairs")


class AnalyzeCase(unittest.TestCase):
    """A temporary area: inputs/Family Tape 1.mp4 (a few bytes) and the work folder beside it."""

    def setUp(self) -> None:
        self.area = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.area / "inputs").mkdir()
        self.tape = self.area / "inputs" / "Family Tape 1.mp4"
        self.tape.write_bytes(b"not really a video")
        self.work = self.area / "work"

    def analyze(self, fakes: FakeStages) -> Path:
        """Run analyze_tape on the case's tape with `fakes`."""
        return cs_analyze.analyze_tape(
            self.tape, self.work, SETTINGS, fakes.stages(), tool_version=VERSION
        )


class AnalyzeTapeTests(AnalyzeCase):
    def test_the_run_dir_is_the_first_run_under_the_tapes_slug(self) -> None:
        run = self.analyze(FakeStages())
        self.assertEqual(run, self.work / "family_tape_1" / "run-01")

    def test_the_plan_holds_three_clips_split_by_the_gap_and_the_cut(self) -> None:
        plan = cs_plan.load_plan(self.analyze(FakeStages()) / "plan.json")
        spans = [(c.start, c.end) for c in plan.clips]
        self.assertEqual(spans, [(0.0, 8.0), (10.0, 14.0), (14.0, 20.0)])
        self.assertEqual([b.kind for b in plan.boundaries], ["gap", "cut+clock"])

    def test_the_plan_records_the_tape_box_settings_and_version(self) -> None:
        plan = cs_plan.load_plan(self.analyze(FakeStages()) / "plan.json")
        self.assertEqual(plan.slug, "family_tape_1")
        self.assertEqual(plan.stamp_box, BOX)
        self.assertEqual(plan.tool_version, VERSION)
        self.assertEqual(plan.tape.name, self.tape.name)
        self.assertEqual(plan.settings["cut_detector"], "pairs")
        self.assertEqual(plan.settings["cut_pair_threshold"], 6.0)
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["min_gap_s"], DecideConfig().min_gap_s)
        self.assertEqual(decide["date_snap_floor"], 0.7)
        self.assertEqual(decide["revert_window_s"], 60.0)
        self.assertEqual(decide["misread_digits"], 1)
        junk = plan.settings["junk"]
        assert isinstance(junk, dict)
        self.assertEqual(junk["black_y_max"], JunkConfig().black_y_max)

    def test_the_report_stage_gets_the_run_dir_the_saved_plan_and_tape(self) -> None:
        fakes = FakeStages()
        run = self.analyze(fakes)
        [(run_dir, plan, tape)] = fakes.called("report")
        self.assertEqual((run_dir, tape), (run, self.tape))
        self.assertEqual(plan, cs_plan.load_plan(run / "plan.json"))

    def test_a_second_run_takes_the_next_number(self) -> None:
        self.analyze(FakeStages())
        self.assertEqual(
            self.analyze(FakeStages()), self.work / "family_tape_1" / "run-02"
        )

    def test_keep_clock_scratch_puts_stamp_scratch_inside_the_run_dir(self) -> None:
        fakes = FakeStages()
        settings = replace(SETTINGS, keep_clock_scratch=True)
        run = cs_analyze.analyze_tape(
            self.tape, self.work, settings, fakes.stages(), tool_version=VERSION
        )
        scratch = run / ".scratch" / "clock"
        self.assertEqual(fakes.called("locate"), [(self.tape, FACTS, scratch)])
        self.assertEqual(fakes.called("clock"), [(self.tape, FACTS, STAMP, scratch)])

    def test_audio_is_asked_for_with_the_probed_duration_and_audio_flag(self) -> None:
        fakes = FakeStages()
        self.analyze(fakes)
        self.assertEqual(fakes.called("audio"), [(self.tape, DURATION, False)])

    def test_no_stamp_box_skips_the_clock_and_splits_on_the_cut_alone(self) -> None:
        fakes = FakeStages(box=None)
        plan = cs_plan.load_plan(self.analyze(fakes) / "plan.json")
        self.assertEqual(fakes.called("clock"), [])
        self.assertIsNone(plan.stamp_box)
        self.assertEqual([b.kind for b in plan.boundaries], ["gap", "cut"])

    def test_settings_given_reach_the_decision(self) -> None:
        # A gap this long a minimum makes the 2 s blue run something else than a gap.
        fakes = FakeStages()
        settings = replace(SETTINGS, decide=replace(DecideConfig(), min_gap_s=5.0))
        run = cs_analyze.analyze_tape(
            self.tape, self.work, settings, fakes.stages(), tool_version=VERSION
        )
        plan = cs_plan.load_plan(run / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["min_gap_s"], 5.0)
        self.assertNotIn("gap", [b.kind for b in plan.boundaries])

    def test_analyze_records_created_scratch_and_thumbs_in_scratch_caches(self) -> None:
        fakes = FakeStages()

        def locate_making_scratch(
            tape: Path, facts: ProbeFacts, scratch: Path
        ) -> StampBox | None:
            scratch.mkdir(parents=True, exist_ok=True)
            return fakes.locate(tape, facts, scratch)

        def report_making_thumbs(run_dir: Path, plan: cs_plan.Plan, tape: Path) -> Path:
            (run_dir / "thumbs").mkdir(exist_ok=True)
            return fakes.report(run_dir, plan, tape)

        stages = replace(
            fakes.stages(), locate=locate_making_scratch, report=report_making_thumbs
        )
        settings = replace(SETTINGS, keep_clock_scratch=True)
        cs_analyze.analyze_tape(
            self.tape, self.work, settings, stages, tool_version=VERSION
        )
        cs_analyze.analyze_tape(
            self.tape, self.work, settings, stages, tool_version=VERSION
        )
        caches = (self.work / ".scratch-caches").read_text(encoding="utf-8")
        self.assertEqual(
            caches,
            "family_tape_1/run-01/.scratch\n"
            "family_tape_1/run-01/thumbs\n"
            "family_tape_1/run-02/.scratch\n"
            "family_tape_1/run-02/thumbs\n",
        )


class AnalyzeSignalsTests(AnalyzeCase):
    """analyze saves every signal it decided from as signals.json, beside the plan."""

    def test_the_signals_file_holds_the_signals_frame_scores_and_tape(self) -> None:
        run = self.analyze(FakeStages())
        saved = cs_signals.load_signals(run / "signals.json")
        plan = cs_plan.load_plan(run / "plan.json")
        self.assertEqual(saved.signals.cuts, (CutCandidate(CUT_T, "scenedetect"),))
        self.assertEqual(saved.signals.frames, FRAMES)
        self.assertEqual(saved.signals.duration, DURATION)
        self.assertEqual(len(saved.signals.clock), len(_times(CLOCK_STEP)))
        self.assertEqual(
            (saved.tape, saved.slug, saved.stamp_box), (plan.tape, plan.slug, BOX)
        )
        self.assertEqual(saved.settings, cs_analyze.settings_doc(SETTINGS))
        self.assertEqual(saved.tool_version, VERSION)

    def test_the_saved_signals_decide_to_the_saved_plan(self) -> None:
        run = self.analyze(FakeStages())
        saved = cs_signals.load_signals(run / "signals.json")
        again = cs_signals.plan_from_signals(
            saved, DecideConfig(), saved.settings, VERSION
        )
        self.assertEqual(again, cs_plan.load_plan(run / "plan.json"))

    def test_a_failed_decision_still_leaves_the_signals(self) -> None:
        with (
            mock.patch("cs_decide.decide", side_effect=ProcessError("decide died")),
            self.assertRaises(ProcessError),
        ):
            self.analyze(FakeStages())
        run = self.work / "family_tape_1" / "run-01"
        self.assertTrue((run / "signals.json").is_file())
        self.assertFalse((run / "plan.json").exists())


class AnalyzeFailureTests(AnalyzeCase):
    def test_a_slug_folder_linked_into_the_inputs_is_refused_before_any_write(
        self,
    ) -> None:
        self.work.mkdir()
        try:
            (self.work / "family_tape_1").symlink_to(self.tape.parent)
        except OSError as exc:  # pragma: no cover - a host without symlink rights
            self.skipTest(f"cannot make a symlink here: {exc}")
        with self.assertRaises(UsageError) as caught:
            self.analyze(FakeStages())
        self.assertIn("inside an input folder", str(caught.exception))
        self.assertEqual([p.name for p in self.tape.parent.iterdir()], [self.tape.name])

    def test_a_tape_changed_mid_run_is_an_input_error(self) -> None:
        fakes = FakeStages()

        def growing(tape: Path, duration: float) -> Iterator[FrameFeatures]:
            with tape.open("ab") as handle:
                handle.write(b"more")
            yield from fake_features(tape, duration)

        stages = replace(fakes.stages(), features=growing)
        with self.assertRaises(InputError) as caught:
            cs_analyze.analyze_tape(
                self.tape, self.work, SETTINGS, stages, tool_version=VERSION
            )
        self.assertIsInstance(caught.exception, InputChangedError)
        self.assertIn("changed", str(caught.exception))

    def test_a_missing_tape_is_an_input_error_and_makes_no_folder(self) -> None:
        self.tape.unlink()
        with self.assertRaises(InputError) as caught:
            self.analyze(FakeStages())
        self.assertIn(self.tape.name, str(caught.exception))
        self.assertFalse(self.work.exists())

    def test_a_failure_after_the_probe_leaves_the_run_dir_and_re_raises(self) -> None:
        fakes = FakeStages()

        def broken(_tape: Path) -> cs_cuts.DetectedCuts:
            raise ProcessError("detector died")

        stages = replace(fakes.stages(), cuts=broken)
        with self.assertRaises(ProcessError):
            cs_analyze.analyze_tape(
                self.tape, self.work, SETTINGS, stages, tool_version=VERSION
            )
        run = self.work / "family_tape_1" / "run-01"
        self.assertTrue(run.is_dir())
        self.assertFalse((run / "plan.json").exists())

    def test_a_failed_probe_makes_no_run_dir(self) -> None:
        fakes = FakeStages()

        def unreadable(_tape: Path) -> ProbeFacts:
            raise InputError("no video stream")

        stages = replace(fakes.stages(), probe=unreadable)
        with self.assertRaises(InputError):
            cs_analyze.analyze_tape(
                self.tape, self.work, SETTINGS, stages, tool_version=VERSION
            )
        self.assertFalse(self.work.exists())

    def test_a_work_folder_inside_the_inputs_is_refused_before_reading(self) -> None:
        fakes = FakeStages()
        with self.assertRaises(UsageError):
            cs_analyze.analyze_tape(
                self.tape,
                self.area / "inputs" / "work",
                SETTINGS,
                fakes.stages(),
                tool_version=VERSION,
            )
        self.assertEqual(fakes.calls, [])

    def test_signals_attaches_audio_step_when_stage_returns_one(self) -> None:
        fakes = FakeStages()
        steps = (math.nan, math.nan, 0.05, math.nan)
        stages = replace(fakes.stages(), audio_steps=lambda *_a: steps)
        run = cs_analyze.analyze_tape(
            self.tape, self.work, SETTINGS, stages, tool_version=VERSION
        )
        saved = cs_signals.load_signals(run / cs_signals.SIGNALS_NAME)
        assert saved.signals.frames is not None
        self.assertEqual(saved.signals.frames.audio_step, steps)


class SettingsDocTests(unittest.TestCase):
    def test_settings_serialize_to_plain_dicts(self) -> None:
        doc = cs_analyze.settings_doc(SETTINGS)
        self.assertEqual(
            set(doc),
            {"decide", "junk", "cut_detector", "cut_threshold", "cut_pair_threshold"},
        )
        self.assertEqual(doc["cut_threshold"], 3.0)
        self.assertEqual(doc["cut_pair_threshold"], 6.0)
        self.assertIsInstance(doc["decide"], dict)
        self.assertIsInstance(doc["junk"], dict)

    def test_the_default_settings_are_the_dataclass_defaults(self) -> None:
        self.assertEqual(cs_analyze.AnalyzeSettings(), SETTINGS)


class DefaultStagesTests(unittest.TestCase):
    """Each wrapper hands its arguments to the module that owns the stage."""

    def setUp(self) -> None:
        self.tape = Path("tape.mp4")
        self.run_dir = Path("run-01")
        self.stages = cs_analyze.default_stages(SETTINGS)

    def test_probe_features_and_audio_call_their_modules(self) -> None:
        with (
            mock.patch("cs_probe.probe", return_value=FACTS) as probe,
            mock.patch("cs_frames.stream_features", return_value=iter(())) as feats,
            mock.patch("cs_audio.stream_audio", return_value=()) as audio,
        ):
            self.assertEqual(self.stages.probe(self.tape), FACTS)
            self.assertEqual(list(self.stages.features(self.tape, 3.0)), [])
            self.assertEqual(self.stages.audio(self.tape, 3.0, True), ())
        probe.assert_called_once_with(self.tape)
        feats.assert_called_once_with(self.tape, 3.0)
        audio.assert_called_once_with(self.tape, 3.0, True)

    def test_cuts_run_the_named_detector(self) -> None:
        detector = mock.Mock()
        found = cs_cuts.DetectedCuts((CutCandidate(1.0, "scenedetect"),), None)
        detector.detect_scored.return_value = found
        with mock.patch("cs_cuts.make_detector", return_value=detector) as make:
            stages = cs_analyze.default_stages(
                replace(SETTINGS, cut_threshold=2.0, cut_pair_threshold=7.0)
            )
        self.assertEqual(stages.cuts(self.tape), found)
        make.assert_called_once_with("pairs", threshold=2.0, pair_threshold=7.0)
        detector.detect_scored.assert_called_once_with(self.tape)

    def test_an_unknown_detector_is_refused_when_the_stages_are_built(self) -> None:
        with self.assertRaises(UsageError):
            cs_analyze.default_stages(replace(SETTINGS, cut_detector="nope"))

    def test_locate_and_clock_call_their_modules(self) -> None:
        # The located StampBox, level and all, goes to the clock as it is.
        scratch = self.run_dir / ".scratch" / "clock"
        with (
            mock.patch("cs_locate.locate_stamp", return_value=STAMP) as locate,
            mock.patch("cs_clock.read_clock", return_value=()) as clock,
        ):
            self.assertEqual(self.stages.locate(self.tape, FACTS, scratch), STAMP)
            self.assertEqual(self.stages.clock(self.tape, FACTS, STAMP, scratch), ())
        locate.assert_called_once_with(self.tape, FACTS, scratch)
        clock.assert_called_once_with(self.tape, FACTS, STAMP, scratch)

    def test_locate_finding_no_stamp_hands_on_none(self) -> None:
        scratch = self.run_dir / ".scratch" / "clock"
        with mock.patch("cs_locate.locate_stamp", return_value=None):
            self.assertIsNone(self.stages.locate(self.tape, FACTS, scratch))

    def test_report_calls_write_report_with_the_run_dir_first(self) -> None:
        plan = mock.sentinel.plan
        with mock.patch("cs_report.write_report", return_value=Path("r")) as write:
            self.assertEqual(
                self.stages.report(self.run_dir, plan, self.tape), Path("r")
            )
        write.assert_called_once_with(self.run_dir, plan, self.tape)

    def test_audio_steps_calls_measure_audio_steps_and_attaches_to_frames(self) -> None:
        cuts = (CutCandidate(CUT_T, "pairs"),)
        expected = (math.nan, math.nan, 0.05, math.nan)
        with mock.patch(
            "cs_audio_step.measure_audio_steps", return_value=expected
        ) as measure:
            result = self.stages.audio_steps(self.tape, DURATION, True, cuts, FRAMES)
        self.assertEqual(result, expected)
        measure.assert_called_once_with(self.tape, DURATION, True, cuts, FRAMES)


if __name__ == "__main__":
    unittest.main()
