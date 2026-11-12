"""Tests for the motion rule: a `pairs` cut the flow explains is motion, not a camera stop.

Every tape is test_cs_flash's: 20 s of picture with no clock, frame scores at 10 frames a
second, and a spike at frame 100, 10.0 s, which the `pairs` detector flags. Here both of
the spike's pairs are unguarded, so the flash rule never fires on it, and a motion series
puts a residual at the spike and NaN elsewhere.
"""

from __future__ import annotations

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_motion  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig, decide  # noqa: E402 - same bootstrap
from cs_types import CutCandidate, FrameScores, Rejected, Signals  # noqa: E402 - same bootstrap
from test_cs_flash import (  # noqa: E402 - shared fixture builders
    FLASH_SKIP,
    GLITCH_REASON,
    GLITCH_T,
    HIGH_HOLD,
    SPIKE,
    SPIKE_SCORE,
    SPIKE_T,
    cut_starts,
    tape,
)
from test_cs_flash import REASON as FLASH_REASON  # noqa: E402 - same bootstrap
from test_cs_decide import signals  # noqa: E402 - shared fixture builders
from test_cs_days import VOTE_2S  # noqa: E402 - shared fixture builders
from test_cs_snap import N, dated_tape, scores  # noqa: E402 - shared fixture builders

# The default, 0.80, which a replay on real tapes found no cleaner bound than.
DEFAULT_MAX = 0.80
# A residual the flow explains, and one it does not.
LOW = 0.3
HIGH = 0.95
REASON = "motion: flow explains the change, residual at or under 0.8"
# A second spike, half a second after the first: within --cut-merge, so one group.
LATER = 105
LATER_T = 10.5


def series(values: dict[int, float]) -> tuple[float, ...]:
    """One value a frame: `values` where given, NaN elsewhere."""
    return tuple(values.get(t, math.nan) for t in range(N))


def moved(residual: float, *, hold: tuple[float, ...] | None = None) -> FrameScores:
    """The spike tape's frames, both pairs unguarded, with `residual` at the spike."""
    found = scores({SPIKE: SPIKE_SCORE})
    return found._replace(hold=hold, motion=series({SPIKE: residual}))


def mixed() -> Signals:
    """A flash at the spike and a motion cut half a second later, one merged group."""
    found = scores(
        {SPIKE: SPIKE_SCORE, LATER: SPIKE_SCORE},
        {SPIKE - 1: FLASH_SKIP, SPIKE: FLASH_SKIP},
    )
    hold = [0.0] * N
    hold[SPIKE] = HIGH_HOLD
    frames = found._replace(hold=tuple(hold), motion=series({LATER: LOW}))
    cuts = (CutCandidate(SPIKE_T, "pairs"), CutCandidate(LATER_T, "pairs"))
    return tape(frames, cuts)


class MotionRuleTests(unittest.TestCase):
    def test_the_default_is_the_ruled_bound(self) -> None:
        self.assertEqual(DecideConfig().motion_residual_max, DEFAULT_MAX)

    def test_a_cut_the_flow_explains_is_dropped(self) -> None:
        result = decide(tape(moved(LOW)), DecideConfig())
        self.assertEqual(cut_starts(result), [])
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)
        self.assertEqual(len(result.clips), 1)

    def test_the_reason_names_the_bound(self) -> None:
        cfg = DecideConfig(motion_residual_max=0.5)
        why = cs_motion.REASON + ", residual at or under 0.5"
        self.assertIn(Rejected(SPIKE_T, why), decide(tape(moved(LOW)), cfg).rejected)

    def test_a_cut_the_flow_does_not_explain_is_kept(self) -> None:
        result = decide(tape(moved(HIGH)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_residual_at_the_bound_is_motion(self) -> None:
        cfg = DecideConfig(motion_residual_max=LOW)
        self.assertEqual(cut_starts(decide(tape(moved(LOW)), cfg)), [])

    def test_an_unknown_residual_keeps_the_cut(self) -> None:
        result = decide(tape(moved(math.nan)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_bound_of_0_or_less_turns_the_rule_off(self) -> None:
        for bound in (0.0, -1.0):
            with self.subTest(bound=bound):
                cfg = DecideConfig(motion_residual_max=bound)
                result = decide(tape(moved(0.0)), cfg)
                self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_frame_scores_without_a_motion_series_is_no_rule(self) -> None:
        found = moved(LOW)._replace(motion=None)
        self.assertEqual(cut_starts(decide(tape(found), DecideConfig())), [SPIKE_T])

    def test_no_frame_scores_is_no_rule(self) -> None:
        self.assertEqual(cut_starts(decide(tape(None), DecideConfig())), [SPIKE_T])

    def test_another_detectors_candidate_at_the_frame_is_kept(self) -> None:
        cuts = (CutCandidate(SPIKE_T, "scenedetect"),)
        result = decide(tape(moved(LOW), cuts), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_kept_candidate_merged_with_the_motion_keeps_its_cut(self) -> None:
        cuts = (CutCandidate(SPIKE_T, "pairs"), CutCandidate(10.4, "scenedetect"))
        result = decide(tape(moved(LOW), cuts), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_glitch_the_motion_alone_supported_drops_with_it(self) -> None:
        base = tape(moved(LOW))
        sig = replace(base, junk=signals(20.0, {(10.2, 10.4): "snow"}).junk)
        result = decide(sig, DecideConfig())
        self.assertEqual(cut_starts(result), [])
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)
        # The glitch rule drops the glitch left behind: a motion cut is no support.
        self.assertIn(Rejected(GLITCH_T, GLITCH_REASON), result.rejected)

    def test_a_group_of_a_flash_and_a_motion_cut_names_both(self) -> None:
        result = decide(mixed(), DecideConfig())
        self.assertEqual(cut_starts(result), [])
        both = f"{FLASH_REASON}; {REASON}"
        self.assertIn(Rejected(SPIKE_T, both), result.rejected)

    def test_a_group_of_a_flash_and_a_kept_cut_is_kept(self) -> None:
        cfg = DecideConfig(motion_residual_max=0.0)
        result = decide(mixed(), cfg)
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_flash_that_is_also_motion_gives_the_flash_reason(self) -> None:
        found = scores({SPIKE: SPIKE_SCORE}, {SPIKE - 1: FLASH_SKIP, SPIKE: FLASH_SKIP})
        hold = [0.0] * N
        hold[SPIKE] = HIGH_HOLD
        frames = found._replace(hold=tuple(hold), motion=series({SPIKE: LOW}))
        result = decide(tape(frames), DecideConfig())
        self.assertIn(Rejected(SPIKE_T, FLASH_REASON), result.rejected)

    def test_a_group_of_motion_cuts_one_also_a_flash_gives_the_motion_reason(
        self,
    ) -> None:
        sig = mixed()
        frames = sig.frames
        assert frames is not None
        both = frames._replace(motion=series({SPIKE: LOW, LATER: LOW}))
        result = decide(replace(sig, frames=both), DecideConfig())
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)

    def test_a_date_mark_never_moves_onto_a_motion_frame(self) -> None:
        # The snap keeps off a motion frame as it does off a flash,
        # so the mark takes the softer change at 9.7 s, not the dropped cut at 9.3 s.
        found = scores({93: SPIKE_SCORE, 97: 19.2})._replace(motion=series({93: LOW}))
        sig = replace(dated_tape(found), cuts=(CutCandidate(9.3, "pairs"),))
        result = decide(sig, VOTE_2S)
        self.assertIn(Rejected(9.3, REASON), result.rejected)
        dates = [b.start for b in result.boundaries if b.kind == "date"]
        self.assertEqual(dates, [9.7])


class MotionFramesTests(unittest.TestCase):
    def test_every_frame_at_or_under_the_bound_and_no_nan(self) -> None:
        found = scores({})._replace(
            motion=series({5: 0.2, 6: 0.8, 7: 0.81, 8: math.nan})
        )
        self.assertEqual(cs_motion.motion_frames(found, DecideConfig()), {5, 6})

    def test_none_without_a_series_or_with_the_rule_off(self) -> None:
        found = scores({})._replace(motion=series({5: 0.2}))
        off = DecideConfig(motion_residual_max=0.0)
        self.assertEqual(cs_motion.motion_frames(found, off), set())
        self.assertEqual(cs_motion.motion_frames(scores({}), DecideConfig()), set())

    def test_a_series_of_another_length_is_refused(self) -> None:
        found = scores({})._replace(motion=(0.5,))
        with self.assertRaisesRegex(ValueError, "motion"):
            cs_motion.motion_frames(found, DecideConfig())
        with self.assertRaisesRegex(ValueError, "motion"):
            decide(tape(found), DecideConfig())

    def test_the_reason_text(self) -> None:
        self.assertEqual(cs_motion.REASON, "motion: flow explains the change")
        self.assertEqual(cs_motion.reason(DecideConfig()), REASON)


if __name__ == "__main__":
    unittest.main()
