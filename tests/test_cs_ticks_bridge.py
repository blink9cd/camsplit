"""Tests for chaining clock readings across a short black run.

A camera's fade dims the burned-in stamp with the picture, so before a fade the reader may
parse one full stamp only. That reading ticks on with the readings after the black run,
but they lie farther apart than readings chain, so without a bridge it would never be
stable and the fade would stay a gap. A black run under `fade_gap_s` widens the chain
window by its own length; the tick tolerance is unchanged, so only a reading that really
ticks on is vouched for.
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cs_decide import DecideConfig, decide  # noqa: E402 - after bootstrap
from cs_ticks import stable_readings  # noqa: E402 - after bootstrap
from cs_types import ClockReading, Decision, JunkKind  # noqa: E402 - after bootstrap
from test_cs_decide import SIX, signals  # noqa: E402 - after bootstrap

DURATION = 30.0
# Readings every half second, as the reader samples a tape: the chain window is then the
# 1.5 s tolerance plus 0.5 s spacing, 2.0 s, and the lone reading's partner is 2.5 s off.
HALF = 0.5
EARLIER = SIX - timedelta(days=3)
SNOW = (3.0, 6.0)
LONE_T = 8.5
FADE = (10.0, 11.0)
# 1.02 s before the black run: just outside its 1.0 s absorbing edge, as on a real tape.
EDGE_CUT = 8.98
FADE_REASON = "black gap of 1.0 s, clock continuous"

Clock = list[tuple[float, datetime | None]]


def half_ticks(start_t: float, end_t: float, moment: datetime) -> Clock:
    """Readings every half second from `start_t` up to `end_t`, ticking on from `moment`."""
    count = round((end_t - start_t) / HALF)
    return [
        (start_t + i * HALF, moment + timedelta(seconds=i * HALF)) for i in range(count)
    ]


def faded_clock(after: datetime = SIX + timedelta(seconds=FADE[1])) -> Clock:
    """An earlier recording, the snow, one lone reading, the black run, then `after` on."""
    return (
        half_ticks(0.0, SNOW[0], EARLIER)
        + [(LONE_T, SIX + timedelta(seconds=LONE_T))]
        + half_ticks(FADE[1], DURATION, after)
    )


def run(
    clock: Clock,
    fade: tuple[float, float] = FADE,
    kind: JunkKind = "black",
    cuts: tuple[float, ...] = (),
    cfg: DecideConfig | None = None,
) -> Decision:
    """`decide` on the faded tape: a snow gap, then a junk run of `kind` over `fade`."""
    sig = signals(DURATION, {SNOW: "snow", fade: kind}, cuts, clock)
    return decide(sig, cfg or DecideConfig())


def readings(clock: Clock) -> list[ClockReading]:
    """The clock as `ClockReading`s with no OCR text."""
    return [ClockReading(t, s, "") for t, s in clock]


def kept_times(clock: Clock, bridges: tuple[tuple[float, float], ...]) -> list[float]:
    """The times of the readings `stable_readings` keeps, at the default config."""
    return [r.t for r in stable_readings(readings(clock), DecideConfig(), bridges)]


class BridgeReadingTests(unittest.TestCase):
    """`stable_readings` chains two readings across a bridge, by the bridge's length."""

    def test_without_a_bridge_the_lone_reading_is_unstable(self) -> None:
        self.assertNotIn(LONE_T, kept_times(faded_clock(), ()))

    def test_a_bridge_between_them_chains_the_lone_reading(self) -> None:
        self.assertIn(LONE_T, kept_times(faded_clock(), (FADE,)))

    def test_a_bridge_elsewhere_does_not_widen_the_window(self) -> None:
        self.assertNotIn(LONE_T, kept_times(faded_clock(), ((20.0, 21.0),)))

    def test_a_bridge_keeps_the_tick_tolerance(self) -> None:
        drifted = SIX + timedelta(seconds=FADE[1] + 2.0)
        self.assertNotIn(LONE_T, kept_times(faded_clock(drifted), (FADE,)))


class FadeBridgeTests(unittest.TestCase):
    """On the decided tape, the lone reading vouches for the fade and the cut before it."""

    def test_the_fade_after_a_lone_reading_is_rejected(self) -> None:
        result = run(faded_clock())
        self.assertIn(FADE[0], [r.t for r in result.rejected])
        self.assertIn(FADE_REASON, [r.reason for r in result.rejected])
        self.assertNotIn(FADE[0], [b.start for b in result.boundaries])

    def test_a_cut_just_before_the_fade_is_rejected_too(self) -> None:
        result = run(faded_clock(), cuts=(EDGE_CUT,))
        self.assertIn(EDGE_CUT, [r.t for r in result.rejected])
        self.assertNotIn(EDGE_CUT, [b.start for b in result.boundaries])

    def test_a_clock_jump_across_the_fade_keeps_the_gap(self) -> None:
        jumped = SIX + timedelta(seconds=FADE[1] + 60.0)
        result = run(faded_clock(jumped))
        self.assertIn((FADE[0], "gap"), [(b.start, b.kind) for b in result.boundaries])

    def test_a_black_run_at_the_bound_stays_a_gap(self) -> None:
        long_fade = (FADE[0], FADE[0] + 3.0)
        clock = faded_clock(SIX + timedelta(seconds=long_fade[1]))
        clock = [(t, s) for t, s in clock if not long_fade[0] <= t < long_fade[1]]
        result = run(clock, fade=long_fade)
        self.assertIn((FADE[0], "gap"), [(b.start, b.kind) for b in result.boundaries])

    def assert_unbridged(self, result: Decision) -> None:
        """The run stays a gap, and the edge cut, judged by no lone reading, stays a cut."""
        starts = [(b.start, b.kind) for b in result.boundaries]
        self.assertIn((FADE[0], "gap"), starts)
        self.assertIn((EDGE_CUT, "cut"), starts)

    def test_a_snow_run_does_not_bridge(self) -> None:
        self.assert_unbridged(run(faded_clock(), kind="snow", cuts=(EDGE_CUT,)))

    def test_fade_gap_zero_bridges_nothing(self) -> None:
        cfg = DecideConfig(fade_gap_s=0.0)
        self.assert_unbridged(run(faded_clock(), cuts=(EDGE_CUT,), cfg=cfg))


if __name__ == "__main__":
    unittest.main()
