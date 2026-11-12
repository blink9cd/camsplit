"""Regression tests for cs_decide's edge cases: late cuts, edge junk, clock islands, merging."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cs_decide import DecideConfig, decide, stable_readings  # noqa: E402 - after bootstrap
from cs_types import ClockReading, CutCandidate, Decision, Signals  # noqa: E402 - after bootstrap
from test_cs_decide import (  # noqa: E402 - the shared fixture builders, after bootstrap
    EARLIER,
    LATER,
    SIX,
    signals,
    ticking,
)

HALF = 0.5
RESET = datetime(1997, 6, 14, 8, 0, 0)


def half_second_clock(
    duration: float, segments: list[tuple[float, datetime]]
) -> list[tuple[float, datetime | None]]:
    """Readings every 0.5 s; each segment (start, stamp) ticks in whole seconds from its start."""
    readings: list[tuple[float, datetime | None]] = []
    for i in range(round(duration / HALF)):
        t = i * HALF
        start, base = max((s for s in segments if s[0] <= t), key=lambda s: s[0])
        readings.append((t, base + timedelta(seconds=int(t - start))))
    return readings


def three_recording_tape(cuts: list[float]) -> Signals:
    """32 s at Step 0.1, clocks changing at 7.5, 15.5, and 23.5 s, and the given cuts."""
    segments = [(0.0, SIX), (7.5, LATER), (15.5, EARLIER), (23.5, RESET)]
    return signals(32.0, cuts=cuts, clock=half_second_clock(32.0, segments))


class LateCutTests(unittest.TestCase):
    """A cut a frame after the reading that already shows the new clock."""

    def test_cut_just_after_the_new_stamp_claims_the_jump(self) -> None:
        clock = half_second_clock(20.0, [(0.0, SIX), (10.0, LATER)])
        result = decide(signals(20.0, cuts=[10.033], clock=clock), DecideConfig())
        self.assertEqual(
            [(b.start, b.kind) for b in result.boundaries], [(10.033, "cut+clock")]
        )
        self.assertEqual(result.rejected, ())

    def test_late_cuts_split_the_tape_like_on_frame_cuts(self) -> None:
        on_frame = decide(three_recording_tape([7.5, 15.5, 23.5]), DecideConfig())
        late = decide(three_recording_tape([7.533, 15.533, 23.533]), DecideConfig())
        for result in (on_frame, late):
            self.assertEqual([b.kind for b in result.boundaries], ["cut+clock"] * 3)
            self.assertEqual(len(result.clips), 4)


class EdgeJunkTests(unittest.TestCase):
    """A non-field sample outside the edge junk must not make it a gap."""

    def test_unstable_before_leading_snow(self) -> None:
        sig = signals(20.0, {(0.0, 0.5): "unstable", (0.5, 1.5): "snow"})
        result = decide(sig, DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual([(c.start, c.end) for c in result.clips], [(1.5, 20.0)])

    def test_unstable_after_trailing_snow(self) -> None:
        sig = signals(20.0, {(18.5, 19.9): "snow", (19.9, 20.0): "unstable"})
        result = decide(sig, DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual([(c.start, c.end) for c in result.clips], [(0.0, 18.5)])

    def test_no_content_sample_means_no_clips(self) -> None:
        sig = signals(5.0, {(0.0, 2.0): "unstable", (2.0, 5.0): "snow"})
        self.assertEqual(decide(sig, DecideConfig()).clips, ())

    def test_no_content_sample_means_no_boundaries_either(self) -> None:
        sig = signals(
            5.0, {(0.0, 2.0): "unstable", (2.0, 5.0): "snow"}, cuts=[1.0, 4.0]
        )
        self.assertEqual(decide(sig, DecideConfig()), Decision((), (), ()))
        sig = signals(5.0, {(0.0, 5.0): "unstable"}, cuts=[2.0])
        self.assertEqual(decide(sig, DecideConfig()), Decision((), (), ()))


class ClockIslandTests(unittest.TestCase):
    """A short stable run is a misread only when its neighbors agree."""

    def test_one_misread_second_at_two_readings_a_second(self) -> None:
        clock = half_second_clock(20.0, [(0.0, SIX)])
        clock[20] = (10.0, SIX + timedelta(hours=1, seconds=10))
        clock[21] = (10.5, SIX + timedelta(hours=1, seconds=10))
        result = decide(signals(20.0, clock=clock), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual([c.flags for c in result.clips], [()])

    def test_real_short_recording_between_two_jumps_is_kept(self) -> None:
        clock = half_second_clock(20.0, [(0.0, SIX), (10.0, LATER), (11.0, EARLIER)])
        readings = [ClockReading(t, s, "") for t, s in clock]
        kept = [r.t for r in stable_readings(readings, DecideConfig())]
        self.assertIn(10.0, kept)
        self.assertIn(10.5, kept)
        result = decide(signals(20.0, clock=clock), DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["clock", "clock"])

    def test_short_run_at_the_tape_start_is_kept(self) -> None:
        clock = half_second_clock(20.0, [(0.0, LATER), (1.0, SIX)])
        readings = [ClockReading(t, s, "") for t, s in clock]
        kept = [r.t for r in stable_readings(readings, DecideConfig())]
        self.assertEqual(kept[:2], [0.0, 0.5])


class CutMergeTests(unittest.TestCase):
    """Near-duplicate candidates coalesce; tape edges reject."""

    def test_near_duplicates_give_one_boundary_and_no_sliver(self) -> None:
        result = decide(signals(20.0, cuts=[10.0, 10.04]), DecideConfig())
        self.assertEqual(len(result.boundaries), 1)
        self.assertEqual(len(result.clips), 2)

    def test_near_duplicates_across_a_jump_give_one_cut_and_clock(self) -> None:
        clock = ticking(0, 10, SIX) + ticking(10, 20, LATER)
        result = decide(signals(20.0, cuts=[9.97, 10.0], clock=clock), DecideConfig())
        self.assertEqual(
            [(b.start, b.kind) for b in result.boundaries], [(9.97, "cut+clock")]
        )

    def test_scenedetect_cut_beats_a_neighboring_glitch(self) -> None:
        sig = signals(20.0, {(10.0, 10.2): "snow"})
        sig = Signals(
            sig.duration, sig.step, sig.junk, (CutCandidate(10.25, "scenedetect"),), ()
        )
        result = decide(sig, DecideConfig())
        self.assertEqual([b.start for b in result.boundaries], [10.25])

    def test_cut_near_the_tape_start_is_rejected_at_the_edge(self) -> None:
        result = decide(signals(20.0, cuts=[0.03, 19.8]), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            [r.reason for r in result.rejected], ["at the tape's edge"] * 2
        )


class CalibrationTests(unittest.TestCase):
    """The calibration on real tapes: each tuned default's situation, from synthetic signals."""

    def test_flashes_every_0_4_s_with_no_stamp_give_one_boundary(self) -> None:
        flashes = [round(5.0 + 0.4 * i, 6) for i in range(26)]
        result = decide(signals(20.0, cuts=flashes), DecideConfig())
        self.assertEqual([b.start for b in result.boundaries], [5.0])

    def test_cuts_exactly_cut_merge_s_apart_merge(self) -> None:
        result = decide(signals(20.0, cuts=[10.0, 11.0]), DecideConfig())
        self.assertEqual([b.start for b in result.boundaries], [10.0])
        # 10.3 - 10.0 is a hair over 0.3 in floating point; rounding keeps it equal.
        cfg = DecideConfig(cut_merge_s=0.3)
        result = decide(signals(20.0, cuts=[10.0, 10.3]), cfg)
        self.assertEqual([b.start for b in result.boundaries], [10.0])

    def test_cuts_just_over_cut_merge_s_apart_stay_two(self) -> None:
        result = decide(signals(20.0, cuts=[10.0, 11.1]), DecideConfig())
        self.assertEqual([b.start for b in result.boundaries], [10.0, 11.1])

    def test_a_cut_0_7_s_before_snow_is_the_gaps_own_edge(self) -> None:
        # Rec, then 0.7 s of a dim field no rule labels (content), then snow.
        sig = signals(20.0, {(10.7, 12.0): "snow"}, cuts=[10.0])
        result = decide(sig, DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["gap"])
        # Absorbed, not rejected: a cut at a junk run's edge is that run's own edge.
        self.assertEqual(result.rejected, ())

    def test_a_cut_1_2_s_before_snow_stays_a_boundary(self) -> None:
        # The demo recipe's last real cut sits 1.2 s before its trailing snow; a junk_edge_s
        # raised past that would swallow it.
        sig = signals(20.0, {(11.2, 13.0): "snow"}, cuts=[10.0])
        result = decide(sig, DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["cut", "gap"])

    def test_a_sub_second_fragment_between_two_gaps_is_dropped(self) -> None:
        sig = signals(20.0, {(10.0, 11.0): "snow", (11.6, 13.0): "snow"})
        result = decide(sig, DecideConfig())
        self.assertEqual([b.kind for b in result.boundaries], ["gap", "gap"])
        spans = [(c.index, c.start, c.end) for c in result.clips]
        self.assertEqual(spans, [(1, 0.0, 10.0), (2, 13.0, 20.0)])
        kept = decide(sig, DecideConfig(min_clip_s=None)).clips
        self.assertEqual([c.flags for c in kept], [(), ("short",), ()])

    def test_a_dropped_fragment_is_recorded_with_its_span_and_reason(self) -> None:
        sig = signals(20.0, {(10.0, 11.0): "snow", (11.6, 13.0): "snow"})
        result = decide(sig, DecideConfig())
        (dropped,) = result.dropped
        self.assertEqual((dropped.start, dropped.end), (11.0, 11.6))
        self.assertIn("--min-clip", dropped.reason)
        self.assertIn("1 s", dropped.reason)

    def test_min_clip_zero_keeps_every_positive_span_and_drops_none(self) -> None:
        sig = signals(20.0, {(10.0, 11.0): "snow", (11.6, 13.0): "snow"})
        result = decide(sig, DecideConfig(min_clip_s=0.0))
        self.assertEqual(len(result.clips), 3)
        self.assertEqual(result.dropped, ())

    def test_nothing_is_dropped_when_every_span_is_long_enough(self) -> None:
        self.assertEqual(decide(signals(20.0), DecideConfig()).dropped, ())


if __name__ == "__main__":
    unittest.main()
