"""Tests for cs_decide's fade rule: a short black gap the clock ticks on through is rejected.

A fade to black inside one recording looks like a short black gap between two; only a clock
reading tells them apart, so the rule runs on stable clock readings alone.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cs_decide import DecideConfig, decide  # noqa: E402 - after bootstrap
from cs_types import (  # noqa: E402 - after bootstrap
    ClockReading,
    Decision,
    JunkKind,
    Rejected,
    Signals,
)
from test_cs_decide import LATER, SIX, signals, ticking  # noqa: E402 - after bootstrap

DURATION = 30.0
FADE_START = 12.0
FADE_END = 13.0
FADE_REASON = "black gap of 1.0 s, clock continuous"


def run(sig: Signals, cfg: DecideConfig | None = None) -> Decision:
    """`decide` at the default thresholds unless others are given."""
    return decide(sig, cfg or DecideConfig())


def kinds(result: Decision) -> list[tuple[float, str]]:
    """Each boundary's start and kind."""
    return [(b.start, b.kind) for b in result.boundaries]


def spans(result: Decision) -> list[tuple[float, float]]:
    """Each clip's start and end."""
    return [(c.start, c.end) for c in result.clips]


def fade_tape(
    clock: list[tuple[float, datetime | None]],
    end: float = FADE_END,
    kind: JunkKind = "black",
    cuts: tuple[float, ...] = (),
) -> Signals:
    """A 30 s tape with one junk run from 12 s to `end`, and the given clock."""
    return signals(DURATION, {(FADE_START, end): kind}, cuts, clock)


class FadeRejectedTests(unittest.TestCase):
    """A black run under --fade-gap whose clock ticks on through it is not a gap."""

    def test_clock_ticking_through_rejects_the_black_gap(self) -> None:
        result = run(fade_tape(ticking(0, 30, SIX)))
        self.assertEqual(result.boundaries, ())
        self.assertEqual(result.rejected, (Rejected(FADE_START, FADE_REASON),))
        self.assertEqual(spans(result), [(0.0, DURATION)])

    def test_no_reading_on_the_black_still_rejects(self) -> None:
        clock = [r for r in ticking(0, 30, SIX) if r[0] != FADE_START]
        self.assertEqual(
            run(fade_tape(clock)).rejected, (Rejected(FADE_START, FADE_REASON),)
        )

    def test_just_under_the_bound_is_rejected(self) -> None:
        result = run(fade_tape(ticking(0, 30, SIX), end=14.9))
        self.assertEqual(
            result.rejected,
            (Rejected(FADE_START, "black gap of 2.9 s, clock continuous"),),
        )

    def test_cuts_at_the_fade_edges_are_absorbed(self) -> None:
        sig = fade_tape(ticking(0, 30, SIX), cuts=(11.6, FADE_START, FADE_END, 13.5))
        result = run(sig)
        self.assertEqual(result.rejected, (Rejected(FADE_START, FADE_REASON),))
        self.assertEqual(spans(result), [(0.0, DURATION)])


class FadeKeptTests(unittest.TestCase):
    """Every case the clock cannot vouch for, or the bound excludes, stays a gap."""

    def assert_gap(self, result: Decision) -> None:
        """The run is the one gap boundary, and nothing is rejected."""
        self.assertEqual(kinds(result), [(FADE_START, "gap")])
        self.assertEqual(result.rejected, ())

    def test_a_clock_jump_across_it_keeps_the_gap(self) -> None:
        clock = ticking(0, 12, SIX) + ticking(13, 30, LATER)
        result = run(fade_tape(clock))
        self.assert_gap(result)
        self.assertEqual(
            spans(result), [(0.0, FADE_START - 0.1), (FADE_END + 0.1, DURATION)]
        )

    def test_a_run_at_the_bound_is_a_gap(self) -> None:
        self.assert_gap(run(fade_tape(ticking(0, 30, SIX), end=15.0)))

    def test_the_fade_rule_never_rejects_a_snow_run(self) -> None:
        # No reading on the snow itself: one there would make it picture (the
        # stamped-snow rule, test_cs_prune).
        clock = [r for r in ticking(0, 30, SIX) if r[0] != FADE_START]
        self.assert_gap(run(fade_tape(clock, kind="snow")))

    def test_a_date_only_stamp_keeps_the_gap(self) -> None:
        day = date(1997, 6, 14)
        sig = fade_tape([])
        dated = tuple(ClockReading(float(t), None, "", day) for t in range(30))
        self.assert_gap(run(Signals(sig.duration, sig.step, sig.junk, sig.cuts, dated)))

    def test_a_clock_on_one_side_only_keeps_the_gap(self) -> None:
        self.assert_gap(run(fade_tape(ticking(13, 30, SIX + timedelta(seconds=13)))))

    def test_readings_outside_the_clock_window_keep_the_gap(self) -> None:
        clock = ticking(0, 9, SIX) + ticking(13, 30, SIX + timedelta(seconds=13))
        self.assert_gap(run(fade_tape(clock)))

    def test_fade_gap_zero_turns_the_rule_off(self) -> None:
        self.assert_gap(
            run(fade_tape(ticking(0, 30, SIX)), DecideConfig(fade_gap_s=0.0))
        )


if __name__ == "__main__":
    unittest.main()
