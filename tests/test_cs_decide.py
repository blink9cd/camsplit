"""Tests for cs_decide: every row of the boundary table and the edge rules (the property test: test_cs_decide_fuzz)."""

from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cs_decide import (  # noqa: E402 - import follows the sys.path bootstrap above
    DecideConfig,
    Run,
    decide,
    judge_cut,
    junk_runs,
    stable_readings,
)
from cs_ticks import clock_delta  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    Boundary,
    ClockReading,
    CutCandidate,
    JunkKind,
    JunkSample,
    Rejected,
    Signals,
)

STEP = 0.1
SIX = datetime(1997, 6, 14, 6, 0, 0)
LATER = datetime(1997, 6, 14, 6, 5, 0)
EARLIER = datetime(1997, 6, 14, 5, 30, 0)


def signals(
    duration: float,
    junk: Mapping[tuple[float, float], JunkKind] | None = None,
    cuts: Sequence[float] = (),
    clock: Sequence[tuple[float, datetime | None]] = (),
) -> Signals:
    """Content everywhere except the given junk spans; cuts and clock as listed."""
    samples = []
    for i in range(round(duration / STEP)):
        t = round(i * STEP, 6)
        kind = next((k for (a, b), k in (junk or {}).items() if a <= t < b), None)
        samples.append(JunkSample(t, kind))
    return Signals(
        duration,
        STEP,
        tuple(samples),
        tuple(CutCandidate(t, "test") for t in cuts),
        tuple(ClockReading(t, s, "") for t, s in clock),
    )


def ticking(
    start_t: float, end_t: float, moment: datetime
) -> list[tuple[float, datetime | None]]:
    """Clock readings once a second that keep ticking from `moment`."""
    return [
        (float(t), moment + timedelta(seconds=t - start_t))
        for t in range(int(start_t), int(end_t))
    ]


def reading(t: float, stamp: datetime | None) -> ClockReading:
    """One clock reading with no OCR text."""
    return ClockReading(t, stamp, "")


class JunkRunTests(unittest.TestCase):
    def test_field_kinds_merge_and_end_one_step_after_the_last_sample(self) -> None:
        sig = signals(3.0, {(1.0, 1.2): "snow", (1.2, 1.5): "blue"})
        self.assertEqual(junk_runs(sig.junk, STEP), [Run(1.0, 1.5, "blue")])

    def test_unstable_samples_never_form_or_join_a_run(self) -> None:
        sig = signals(
            3.0, {(0.0, 1.0): "unstable", (1.0, 1.2): "black", (1.2, 1.4): "unstable"}
        )
        self.assertEqual(junk_runs(sig.junk, STEP), [Run(1.0, 1.2, "black")])

    def test_samples_are_read_in_time_order(self) -> None:
        samples = (
            JunkSample(0.1, "snow"),
            JunkSample(0.0, "snow"),
            JunkSample(0.2, None),
        )
        self.assertEqual(junk_runs(samples, STEP), [Run(0.0, 0.2, "snow")])


class ClockDeltaTests(unittest.TestCase):
    def test_ticking_clock_is_zero_and_jumps_are_signed(self) -> None:
        self.assertEqual(
            clock_delta(reading(1.0, SIX), reading(3.0, SIX + timedelta(seconds=2))), 0
        )
        self.assertEqual(clock_delta(reading(1.0, SIX), reading(2.0, LATER)), 299.0)
        self.assertEqual(clock_delta(reading(1.0, SIX), reading(2.0, EARLIER)), -1801.0)

    def test_missing_stamp_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            clock_delta(reading(1.0, None), reading(2.0, SIX))


class StableReadingTests(unittest.TestCase):
    def test_one_bad_reading_and_unparsed_readings_are_dropped(self) -> None:
        clock = [reading(t, s) for t, s in ticking(0, 6, SIX)]
        clock[3] = reading(3.0, SIX + timedelta(hours=1))
        clock.append(reading(6.0, None))
        kept = stable_readings(clock, DecideConfig())
        self.assertEqual([r.t for r in kept], [0.0, 1.0, 2.0, 4.0, 5.0])

    def test_half_second_readings_showing_one_second_twice_are_continuous(self) -> None:
        clock = [reading(i * 0.5, SIX + timedelta(seconds=i // 2)) for i in range(8)]
        self.assertEqual(stable_readings(clock, DecideConfig()), clock)
        sig = signals(4.0, clock=[(r.t, r.stamp) for r in clock])
        self.assertEqual(decide(sig, DecideConfig()).boundaries, ())

    def test_readings_too_far_apart_are_not_compared(self) -> None:
        clock = [
            reading(0.0, SIX),
            reading(1.0, SIX + timedelta(seconds=1)),
            reading(9.0, SIX),
        ]
        self.assertEqual(
            [r.t for r in stable_readings(clock, DecideConfig())], [0.0, 1.0]
        )

    def test_a_lone_reading_is_not_stable(self) -> None:
        self.assertEqual(stable_readings([reading(0.0, SIX)], DecideConfig()), [])


class JudgeCutTests(unittest.TestCase):
    def test_reading_at_the_cut_itself_is_on_neither_side(self) -> None:
        readings = [reading(10.0, LATER), reading(11.0, LATER + timedelta(seconds=1))]
        result = judge_cut(10.0, readings, DecideConfig())
        self.assertEqual(
            result, Boundary(10.0, 10.0, "cut", "medium", "cut, clock unreadable")
        )

    def test_readings_outside_the_window_are_ignored(self) -> None:
        readings = [reading(5.0, SIX), reading(14.0, LATER)]
        result = judge_cut(10.0, readings, DecideConfig())
        self.assertIsInstance(result, Boundary)
        assert isinstance(
            result, Boundary
        )  # narrows the type for the field checks below
        self.assertEqual((result.kind, result.confidence), ("cut", "medium"))


class BoundaryTableTests(unittest.TestCase):
    """The boundary cases, one test each, plus the edges."""

    def test_a_blue_run_is_a_high_gap(self) -> None:
        result = decide(signals(20.0, {(9.0, 10.0): "blue"}), DecideConfig())
        self.assertEqual(
            result.boundaries,
            (Boundary(9.0, 10.0, "gap", "high", "blue gap of 1.0 s"),),
        )
        self.assertEqual(
            [(c.start, c.end) for c in result.clips], [(0.0, 8.9), (10.1, 20.0)]
        )

    def test_short_junk_is_a_glitch_not_a_gap(self) -> None:
        sig = signals(20.0, {(9.0, 9.2): "snow"}, clock=ticking(0, 20, SIX))
        # --glitch-support 0 keeps the lone glitch a candidate; test_cs_prune covers the
        # glitch rule.
        result = decide(sig, DecideConfig(glitch_support_s=0.0))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(9.1, "clock continuous"),))
        self.assertEqual(len(result.clips), 1)

    def test_a_cut_and_a_clock_jump_is_a_high_cut_and_clock(self) -> None:
        clock = ticking(0, 10, SIX) + ticking(10, 20, LATER)
        result = decide(signals(20.0, cuts=[10.0], clock=clock), DecideConfig())
        (boundary,) = result.boundaries
        self.assertEqual((boundary.start, boundary.end), (10.0, 10.0))
        self.assertEqual((boundary.kind, boundary.confidence), ("cut+clock", "high"))
        self.assertEqual(boundary.reason, "cut and clock jump 06:00:09 to 06:05:00")

    def test_a_backward_clock_jump_counts(self) -> None:
        clock = ticking(0, 10, SIX) + ticking(10, 20, EARLIER)
        result = decide(signals(20.0, cuts=[10.0], clock=clock), DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["cut+clock"])

    def test_a_cut_with_the_clock_unreadable_is_a_medium_cut(self) -> None:
        result = decide(signals(20.0, cuts=[10.0]), DecideConfig())
        self.assertEqual(
            result.boundaries,
            (Boundary(10.0, 10.0, "cut", "medium", "cut, clock unreadable"),),
        )
        self.assertEqual(len(result.clips), 2)

    def test_a_clock_jump_with_no_cut_is_a_medium_clock_boundary(self) -> None:
        clock = ticking(0, 10, SIX) + ticking(10, 20, LATER)
        result = decide(signals(20.0, clock=clock), DecideConfig())
        expected = Boundary(
            9.5, 9.5, "clock", "medium", "clock jump 06:00:09 to 06:05:00"
        )
        self.assertEqual(result.boundaries, (expected,))
        self.assertEqual(
            [(c.start, c.end) for c in result.clips], [(0.0, 9.5), (9.5, 20.0)]
        )

    def test_a_cut_with_the_clock_continuous_is_rejected(self) -> None:
        result = decide(
            signals(20.0, cuts=[10.0], clock=ticking(0, 20, SIX)), DecideConfig()
        )
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(10.0, "clock continuous"),))

    def test_one_bad_ocr_reading_is_not_a_jump(self) -> None:
        clock = ticking(0, 20, SIX)
        clock[10] = (10.0, SIX + timedelta(hours=1))
        self.assertEqual(
            decide(signals(20.0, clock=clock), DecideConfig()).boundaries, ()
        )

    def test_leading_and_trailing_junk_are_trimmed_not_boundaries(self) -> None:
        sig = signals(20.0, {(0.0, 1.5): "snow", (18.5, 20.0): "snow"})
        result = decide(sig, DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual([(c.start, c.end) for c in result.clips], [(1.6, 18.4)])

    def test_edge_trim_records_the_trim_and_trims_contiguous_junk(self) -> None:
        (clip,) = decide(signals(20.0, {(0.0, 0.4): "unstable"}), DecideConfig()).clips
        self.assertEqual((clip.start, clip.trim_head, clip.trim_tail), (0.5, 0.5, 0.0))
        sig = signals(
            20.0,
            {(9.0, 10.0): "blue", (10.0, 13.0): "unstable", (18.0, 20.0): "unstable"},
        )
        first, second = decide(sig, DecideConfig()).clips
        self.assertEqual((first.start, first.end, first.trim_head), (0.0, 8.9, 0.0))
        self.assertEqual((second.start, second.trim_head), (13.1, 3.1))
        self.assertEqual((second.end, second.trim_tail), (17.9, 2.1))

    def test_a_short_clip_is_flagged_and_min_clip_drops_it(self) -> None:
        sig = signals(20.0, {(9.0, 10.0): "blue", (11.2, 12.0): "black"})
        clips = decide(sig, DecideConfig()).clips
        self.assertEqual([c.flags for c in clips], [(), ("short",), ()])
        kept = decide(sig, DecideConfig(min_clip_s=2.0)).clips
        self.assertEqual([(c.index, c.start) for c in kept], [(1, 0.0), (2, 12.1)])

    def test_first_stamp_is_the_first_stable_reading_inside_the_clip(self) -> None:
        clock: list[tuple[float, datetime | None]] = [
            (0.0, None),
            (1.0, SIX + timedelta(hours=3)),
        ]
        clock += ticking(2, 9, SIX) + ticking(10, 20, LATER)
        first, second = decide(
            signals(20.0, {(9.0, 10.0): "blue"}, clock=clock), DecideConfig()
        ).clips
        self.assertEqual(first.first_stamp, SIX)
        self.assertEqual(second.first_stamp, LATER + timedelta(seconds=1))
        (only,) = decide(signals(5.0), DecideConfig()).clips
        self.assertIsNone(only.first_stamp)


class JunkEdgeCutTests(unittest.TestCase):
    """A cut at a junk run's edge is that run's own; only a flat field is a gap."""

    def test_cut_just_after_a_gap_is_absorbed(self) -> None:
        result = decide(
            signals(20.0, {(9.0, 10.0): "blue"}, cuts=[10.2]), DecideConfig()
        )
        self.assertEqual([b.kind for b in result.boundaries], ["gap"])
        self.assertEqual(result.rejected, ())

    def test_cut_inside_leading_junk_is_absorbed(self) -> None:
        result = decide(signals(20.0, {(0.0, 1.5): "snow"}, cuts=[0.7]), DecideConfig())
        self.assertEqual((result.boundaries, result.rejected), ((), ()))

    def test_cut_well_before_trailing_junk_is_judged(self) -> None:
        result = decide(
            signals(25.0, {(18.5, 25.0): "snow"}, cuts=[17.3]), DecideConfig()
        )
        self.assertEqual(
            [(b.start, b.kind) for b in result.boundaries], [(17.3, "cut")]
        )

    def test_gap_with_a_clock_jump_across_it_is_one_boundary(self) -> None:
        clock = ticking(0, 9, SIX) + ticking(10, 20, LATER)
        result = decide(
            signals(20.0, {(9.0, 10.0): "blue"}, clock=clock), DecideConfig()
        )
        self.assertEqual([b.kind for b in result.boundaries], ["gap"])

    def test_clock_jump_with_a_cut_boundary_between_is_not_doubled(self) -> None:
        clock = ticking(0, 10, SIX) + ticking(10, 20, LATER)
        result = decide(signals(20.0, cuts=[9.5], clock=clock), DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["cut+clock"])

    def test_unstable_runs_are_not_gaps_or_glitches(self) -> None:
        sig = signals(20.0, {(9.0, 9.2): "unstable", (12.0, 13.0): "unstable"})
        result = decide(sig, DecideConfig())
        self.assertEqual(
            (result.boundaries, result.rejected, len(result.clips)), ((), (), 1)
        )

    def test_cut_at_the_tape_edge_is_rejected(self) -> None:
        result = decide(signals(20.0, cuts=[0.0, 20.0]), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            [r.reason for r in result.rejected], ["at the tape's edge"] * 2
        )

    def test_duplicate_cuts_give_one_boundary(self) -> None:
        result = decide(signals(20.0, cuts=[10.0, 10.0]), DecideConfig())
        self.assertEqual(len(result.boundaries), 1)


class EdgeCaseTests(unittest.TestCase):
    def test_all_junk_tape_has_no_clips(self) -> None:
        result = decide(signals(5.0, {(0.0, 5.0): "snow"}), DecideConfig())
        self.assertEqual(result.clips, ())

    def test_span_that_is_all_junk_after_trim_is_dropped(self) -> None:
        sig = signals(
            20.0, {(9.0, 10.0): "blue", (10.0, 10.2): "unstable", (10.2, 11.0): "black"}
        )
        spans = [(c.start, c.end) for c in decide(sig, DecideConfig()).clips]
        self.assertEqual(spans, [(0.0, 8.9), (11.1, 20.0)])

    def test_empty_tape_has_no_clips(self) -> None:
        self.assertEqual(
            decide(Signals(0.0, STEP, (), (), ()), DecideConfig()).clips, ()
        )

    def test_invalid_step_or_duration_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            decide(Signals(5.0, 0.0, (), (), ()), DecideConfig())
        with self.assertRaises(ValueError):
            decide(Signals(-1.0, STEP, (), (), ()), DecideConfig())


if __name__ == "__main__":
    unittest.main()
