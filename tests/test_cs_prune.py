"""Tests for two rules: stamp-read snow is no gap, a lone glitch is no cut.

Stamped snow (`--snow-stamp-readings`): a snow run long enough to be a gap in which the camcorder stamp
still parses is picture, so it is rejected, still absorbs the cuts at its edges, and its
frames stay in the clip. Glitch-only cuts (`--glitch-support`): a glitch candidate with no detector cut
candidate near it is dropped and listed as rejected.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cs_prune  # noqa: E402 - after bootstrap
from cs_decide import DecideConfig, Run, decide  # noqa: E402 - after bootstrap
from cs_types import (  # noqa: E402 - after bootstrap
    ClockReading,
    CutCandidate,
    Decision,
    JunkKind,
    Rejected,
    Signals,
)
from test_cs_decide import SIX, signals, ticking  # noqa: E402 - after bootstrap

DURATION = 30.0
RUN_START = 12.0
RUN_END = 13.0
SNOW_REASON = "snow gap of 1.0 s with 1 stamp reading: picture, not snow"
GLITCH_AT = 10.1
GLITCH_REASON = "glitch, no detector cut within 1 s"
DAY = date(1997, 6, 14)
# A second recording's clock, 40 days after the first's.
LATER_TAPE = SIX + timedelta(days=40)
SNOW: dict[tuple[float, float], JunkKind] = {(RUN_START, RUN_END): "snow"}
# A detector's cuts at either edge of the snow, which a gap absorbs.
EDGE_CUTS = (RUN_START, 13.05)


def run(sig: Signals, cfg: DecideConfig | None = None) -> Decision:
    """`decide` at the default thresholds unless others are given."""
    return decide(sig, cfg or DecideConfig())


def kinds(result: Decision) -> list[tuple[float, str]]:
    """Each boundary's start and kind."""
    return [(b.start, b.kind) for b in result.boundaries]


def spans(result: Decision) -> list[tuple[float, float]]:
    """Each clip's start and end."""
    return [(c.start, c.end) for c in result.clips]


def run_tape(
    readings: tuple[float, ...],
    kind: JunkKind = "snow",
    end: float = RUN_END,
    cuts: tuple[float, ...] = (),
) -> Signals:
    """A 30 s tape with one junk run from 12 s to `end`, and a stamp read at `readings`.

    No other reading, so the stable clock is empty and the clock judges nothing: only the
    stamp-read rule can tell the run from a gap.
    """
    clock = [(t, SIX + timedelta(seconds=t)) for t in readings]
    return signals(DURATION, {(RUN_START, end): kind}, cuts, clock)


def glitch_tape(cuts: tuple[float, ...] = (), glitch: float = 10.0) -> Signals:
    """A 30 s tape with one 0.2 s snow glitch at `glitch`, the given detector cuts, no clock."""
    return signals(DURATION, {(glitch, round(glitch + 0.2, 6)): "snow"}, cuts)


class StampedSnowTests(unittest.TestCase):
    """A snow gap the stamp is still read in is rejected, not taken as a gap."""

    def test_one_reading_in_the_run_rejects_it(self) -> None:
        result = run(run_tape((12.5,)))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(RUN_START, SNOW_REASON),))
        # Its frames are kept, not trimmed: the run is picture.
        self.assertEqual(spans(result), [(0.0, DURATION)])

    def test_no_reading_in_the_run_keeps_the_gap(self) -> None:
        result = run(run_tape((11.0, 13.0)))
        self.assertEqual(kinds(result), [(RUN_START, "gap")])
        self.assertEqual(result.rejected, ())

    def test_zero_turns_the_rule_off(self) -> None:
        result = run(run_tape((12.5,)), DecideConfig(snow_stamp_readings=0))
        self.assertEqual(kinds(result), [(RUN_START, "gap")])

    def test_the_count_is_a_floor(self) -> None:
        cfg = DecideConfig(snow_stamp_readings=2)
        self.assertEqual(kinds(run(run_tape((12.5,)), cfg)), [(RUN_START, "gap")])
        reason = "snow gap of 1.0 s with 2 stamp readings: picture, not snow"
        result = run(run_tape((12.2, 12.6)), cfg)
        self.assertEqual(result.rejected, (Rejected(RUN_START, reason),))

    def test_the_rejected_run_still_absorbs_the_cuts_at_its_edges(self) -> None:
        result = run(run_tape((12.5,), cuts=(11.6, 13.5)))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(RUN_START, SNOW_REASON),))

    def test_a_date_only_reading_counts(self) -> None:
        # On the owner's tapes most false gaps held date-only readings; no real gap held any.
        sig = run_tape(())
        dated = (ClockReading(12.5, None, "", DAY),)
        result = run(Signals(sig.duration, sig.step, sig.junk, sig.cuts, dated))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(RUN_START, SNOW_REASON),))

    def test_an_unparsed_reading_does_not_count(self) -> None:
        sig = run_tape(())
        garbled = (ClockReading(12.5, None, "garbled"),)
        result = run(Signals(sig.duration, sig.step, sig.junk, sig.cuts, garbled))
        self.assertEqual(kinds(result), [(RUN_START, "gap")])

    def test_a_negative_count_turns_the_rule_off_like_zero(self) -> None:
        result = run(run_tape((12.5,)), DecideConfig(snow_stamp_readings=-1))
        self.assertEqual(kinds(result), [(RUN_START, "gap")])

    def test_a_reading_at_the_run_end_is_outside_it(self) -> None:
        self.assertEqual(kinds(run(run_tape((RUN_END,)))), [(RUN_START, "gap")])

    def test_a_blue_run_stays_a_gap(self) -> None:
        self.assertEqual(
            kinds(run(run_tape((12.5,), kind="blue"))), [(RUN_START, "gap")]
        )

    def test_a_long_black_run_stays_a_gap(self) -> None:
        # Past --fade-gap, so the fade rule leaves it alone too.
        result = run(run_tape((12.5, 14.0), kind="black", end=16.0))
        self.assertEqual(kinds(result), [(RUN_START, "gap")])

    def test_a_short_black_fade_is_still_judged_by_the_clock(self) -> None:
        result = run(
            signals(DURATION, {(RUN_START, RUN_END): "black"}, (), ticking(0, 30, SIX))
        )
        self.assertEqual(
            result.rejected,
            (Rejected(RUN_START, "black gap of 1.0 s, clock continuous"),),
        )


def dated(sig: Signals, days: list[tuple[float, date]]) -> Signals:
    """`sig` with its clock replaced by date-only readings of the given days."""
    clock = tuple(ClockReading(t, None, "", d) for t, d in days)
    return Signals(sig.duration, sig.step, sig.junk, sig.cuts, clock)


class StampChangeVetoTests(unittest.TestCase):
    """A stamp-read snow run the stable stamp changes across stays a gap (it splits two tapes).

    Rejected, it would absorb the cuts at its edges and take the stamp change as its own,
    so two recordings would be one clip.
    """

    def assert_gap(self, sig: Signals) -> None:
        """The run is the one boundary, nothing is rejected, and it splits two clips."""
        result = run(sig)
        self.assertEqual(kinds(result), [(RUN_START, "gap")])
        self.assertEqual(result.rejected, ())
        self.assertEqual(
            spans(result), [(0.0, RUN_START - 0.1), (RUN_END + 0.1, DURATION)]
        )

    def test_a_clock_jump_across_the_snow_keeps_the_gap(self) -> None:
        # Recording A's last reading lies on the snow's first sample.
        clock = ticking(0, 13, SIX) + ticking(13, 30, LATER_TAPE)
        self.assert_gap(signals(DURATION, SNOW, EDGE_CUTS, clock))

    def test_a_clock_jump_from_far_outside_the_window_keeps_the_gap(self) -> None:
        # The jump's readings lie past --clock-window, but its span holds the snow.
        clock = [*ticking(0, 5, SIX), *ticking(20, 30, LATER_TAPE), (12.5, SIX)]
        self.assert_gap(signals(DURATION, SNOW, EDGE_CUTS, clock))

    def test_a_date_change_across_the_snow_keeps_the_gap(self) -> None:
        later = DAY + timedelta(days=40)
        days = [(float(t), DAY if t <= RUN_START else later) for t in range(30)]
        self.assert_gap(dated(signals(DURATION, SNOW, EDGE_CUTS), days))

    def test_a_midnight_across_the_snow_still_rejects_it(self) -> None:
        # One day on is a recording running past midnight: no change to keep.
        after = DAY + timedelta(days=1)
        days = [(float(t), DAY if t <= RUN_START else after) for t in range(30)]
        result = run(dated(signals(DURATION, SNOW, EDGE_CUTS), days))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(RUN_START, SNOW_REASON),))

    def test_a_ticking_clock_through_the_snow_still_rejects_it(self) -> None:
        result = run(signals(DURATION, SNOW, EDGE_CUTS, ticking(0, 30, SIX)))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(RUN_START, SNOW_REASON),))


class GlitchSupportTests(unittest.TestCase):
    """A glitch candidate needs a detector cut candidate within --glitch-support."""

    def test_a_lone_glitch_is_dropped_and_listed(self) -> None:
        result = run(glitch_tape())
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(GLITCH_AT, GLITCH_REASON),))
        self.assertEqual(spans(result), [(0.0, DURATION)])

    def test_a_glitch_near_a_detector_cut_coalesces_as_before(self) -> None:
        result = run(glitch_tape(cuts=(11.1,)))
        self.assertEqual(kinds(result), [(11.1, "cut")])
        self.assertEqual(result.rejected, ())

    def test_a_kept_glitch_stays_a_candidate_of_its_own(self) -> None:
        # Supported from 1.4 s away, past --cut-merge, so it is judged on its own.
        result = run(glitch_tape(cuts=(11.5,)), DecideConfig(glitch_support_s=2.0))
        self.assertEqual(kinds(result), [(GLITCH_AT, "cut"), (11.5, "cut")])

    def test_zero_keeps_every_glitch(self) -> None:
        result = run(glitch_tape(), DecideConfig(glitch_support_s=0.0))
        self.assertEqual(kinds(result), [(GLITCH_AT, "cut")])
        self.assertEqual(result.rejected, ())

    def test_a_dropped_glitch_beside_a_gap_is_not_listed(self) -> None:
        sig = signals(DURATION, {(10.0, 10.2): "snow", (10.8, 12.0): "blue"})
        result = run(sig)
        self.assertEqual(kinds(result), [(10.8, "gap")])
        self.assertEqual(result.rejected, ())

    def test_a_chain_of_dropped_glitches_is_listed_once(self) -> None:
        sig = signals(DURATION, {(10.0, 10.2): "snow", (10.6, 10.8): "snow"})
        result = run(sig)
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(GLITCH_AT, GLITCH_REASON),))

    def test_a_dropped_glitch_never_splits_a_cut_chain(self) -> None:
        # The glitches bridge the two detector cuts into one event: dropping them must not
        # split it in two, so the rule on gives what it off gives.
        junk: dict[tuple[float, float], JunkKind] = {
            (10.8, 11.0): "snow",
            (11.7, 11.9): "snow",
            (12.6, 12.8): "snow",
        }
        sig = signals(DURATION, junk, cuts=(10.0, 13.6))
        for cfg in (DecideConfig(), DecideConfig(glitch_support_s=0.0)):
            result = run(sig, cfg)
            self.assertEqual(kinds(result), [(10.0, "cut")])
            self.assertEqual(result.rejected, ())

    def test_a_dropped_glitch_at_the_tape_edge_is_listed_as_a_glitch(self) -> None:
        result = run(glitch_tape(glitch=0.4))
        self.assertEqual(result.rejected, (Rejected(0.5, GLITCH_REASON),))

    def test_a_negative_support_keeps_every_glitch_like_zero(self) -> None:
        result = run(glitch_tape(), DecideConfig(glitch_support_s=-1.0))
        self.assertEqual(kinds(result), [(GLITCH_AT, "cut")])

    def test_a_dropped_glitch_in_a_kept_cut_chain_is_not_listed(self) -> None:
        # 10.1 is unsupported, 10.9 supported by the cut at 11.8; one event, one cut.
        sig = signals(
            DURATION, {(10.0, 10.2): "snow", (10.8, 11.0): "snow"}, cuts=(11.8,)
        )
        result = run(sig)
        self.assertEqual(kinds(result), [(11.8, "cut")])
        self.assertEqual(result.rejected, ())


class HelperTests(unittest.TestCase):
    """The pure helpers, on their own."""

    def test_stamped_snow_counts_parsed_readings_in_snow_runs_only(self) -> None:
        clock = (
            ClockReading(1.5, SIX, ""),
            ClockReading(1.6, None, "garbled"),
            ClockReading(5.5, SIX, ""),
        )
        gaps = (Run(1.0, 2.0, "snow"), Run(5.0, 6.0, "blue"), Run(8.0, 9.0, "snow"))
        self.assertEqual(cs_prune.stamped_snow(gaps, clock, 1), [(gaps[0], 1)])
        self.assertEqual(cs_prune.stamped_snow(gaps, clock, 0), [])

    def test_a_group_is_supported_inclusive_at_the_radius(self) -> None:
        near = [CutCandidate(5.0, cs_prune.GLITCH_SOURCE)]
        far = [CutCandidate(9.0, cs_prune.GLITCH_SOURCE)]
        detector = [CutCandidate(6.0, "pairs")]
        groups = [near, far, detector]
        self.assertEqual(
            cs_prune.split_unsupported(groups, detector, 1.0),
            ([near, detector], [far]),
        )
        self.assertEqual(
            cs_prune.split_unsupported(groups, detector, 0.0), (groups, [])
        )


if __name__ == "__main__":
    unittest.main()
