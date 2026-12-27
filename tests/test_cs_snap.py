"""Tests for cs_snap: a `date` boundary placed on the strongest change between its readings.

Every tape here is 20 s of date-only readings once a second, the day changing between the
readings at 9 s and 10 s, with frame scores at 10 frames a second over a quiet background,
so frame i is at i / 10 s and the readings bracket frames 91 to 99.
"""

from __future__ import annotations

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_decide  # noqa: E402 - same bootstrap
import cs_pair_rule  # noqa: E402 - same bootstrap
import cs_snap  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig, decide  # noqa: E402 - same bootstrap
from cs_pair_rule import PairRule  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    Boundary,
    CutCandidate,
    FrameScores,
    Rejected,
    Signals,
)
from test_cs_days import JULY, JUNE, VOTE_2S, days_from, tape  # noqa: E402 - shared fixture builders

#: Frames a second in the built frame scores.
FPS = 10
#: The built tapes' length in frames: 20 s.
N = 200
#: The quiet background score; under min_content, so no background frame scores alone.
BG = 8.0
#: A skip score that says the frame before a pair and its second frame differ: a real cut's.
CUT_SKIP = 60.0
#: The day change's reason, and the same once snapped.
REASON = "date change 1997-06-14 to 1997-07-02"
SNAPPED = REASON + ", at the strongest change"
RULE = PairRule()
#: The suite's config, its floor pinned at half the thresholds: the ratios below are built
#: around that floor, so the shipped default can move without changing what they test.
AT_HALF = replace(VOTE_2S, date_snap_floor=0.5)


def scores(
    events: dict[int, float],
    skips: dict[int, float] | None = None,
    bg: float = BG,
) -> FrameScores:
    """Frame scores at `bg` but `events`, frame 0 at 0.0, skips at CUT_SKIP but `skips`."""
    values = [bg] * N
    values[0] = 0.0
    for t, value in events.items():
        values[t] = value
    skip = [CUT_SKIP] * N
    skip[0] = skip[-1] = math.nan
    for t, value in (skips or {}).items():
        skip[t] = value
    seconds = tuple(round(i / FPS, 6) for i in range(N))
    return FrameScores(tuple(values), tuple(skip), seconds)


def dated_tape(frames: FrameScores | None) -> Signals:
    """The day-change tape with these frame scores."""
    return replace(tape(days_from([(0.0, JUNE), (10.0, JULY)], 20.0)), frames=frames)


def date_marks(
    frames: FrameScores | None, cfg: DecideConfig = AT_HALF, rule: PairRule = RULE
) -> list[Boundary]:
    """The date boundaries decide places on the day-change tape."""
    result = decide(dated_tape(frames), cfg, rule)
    return [b for b in result.boundaries if b.kind == "date"]


def midpoint() -> list[Boundary]:
    """The unsnapped mark: midway between the readings, the reason as it was."""
    return [Boundary(9.5, 9.5, "date", "medium", REASON)]


#: The flash frame between the readings, its score, its pairs' guarding skip, and its hold:
#: a `pairs` single-frame hit at strength 2.5 that the flash rule rejects as a flash.
FLASH = 93
FLASH_SCORE = 60.0
FLASH_SKIP = 18.0
FLASH_HOLD = 0.9
#: A softer frame between the readings: a single ratio of 2.4, 0.8 of a cut.
SOFT = 97
SOFT_SCORE = 19.2
FLASH_REASON = "flash or exposure: picture holds over 0.734, skip share under 0.885"


def flashed_tape(events: dict[int, float]) -> Signals:
    """The day-change tape with a flash-rule flash at FLASH, its `pairs` cut, and `events`."""
    found = scores(
        {FLASH: FLASH_SCORE, **events}, {FLASH - 1: FLASH_SKIP, FLASH: FLASH_SKIP}
    )
    hold = [0.0] * N
    hold[FLASH] = FLASH_HOLD
    frames = found._replace(hold=tuple(hold))
    cut = CutCandidate(frames.seconds[FLASH], "pairs")
    return replace(dated_tape(frames), cuts=(cut,))


def snapped(t: float) -> list[Boundary]:
    """The mark snapped to the frame at `t`."""
    return [Boundary(t, t, "date", "medium", SNAPPED)]


class DecideSnapTests(unittest.TestCase):
    def test_a_sub_threshold_cut_between_the_readings_takes_the_mark(self) -> None:
        # 20 over a background of 8 is a ratio of 2.5, under the 3.0 a cut needs.
        frames = scores({93: 20.0})
        self.assertLess(cs_pair_rule.adaptive_ratio(frames.scores, 93, 15.0), 3.0)
        self.assertEqual(date_marks(frames), snapped(9.3))
        clips = decide(dated_tape(frames), AT_HALF).clips
        self.assertEqual([(c.start, c.end) for c in clips], [(0.0, 9.3), (9.3, 20.0)])

    def test_a_pair_lands_on_its_larger_half(self) -> None:
        self.assertEqual(date_marks(scores({93: 18.0, 94: 22.0})), snapped(9.4))
        self.assertEqual(date_marks(scores({93: 22.0, 94: 18.0})), snapped(9.3))

    def test_a_flash_pair_is_ignored(self) -> None:
        # Each half alone is under the floor; together they are over it, unless a flash.
        quiet = 10.0
        real = scores({93: 16.0, 94: 16.0}, bg=quiet)
        flash = scores({93: 16.0, 94: 16.0}, {93: 5.0}, bg=quiet)
        self.assertEqual(date_marks(real), snapped(9.3))
        self.assertEqual(date_marks(flash), midpoint())

    def test_a_rejected_flash_never_takes_the_mark(self) -> None:
        # The flash rule drops the flash as a cut; the snap must not put the date back on it.
        result = decide(flashed_tape({SOFT: SOFT_SCORE}), VOTE_2S)
        self.assertIn(Rejected(FLASH / FPS, FLASH_REASON), result.rejected)
        dates = [b for b in result.boundaries if b.kind == "date"]
        self.assertEqual(dates, snapped(SOFT / FPS))

    def test_a_rejected_flash_alone_keeps_the_midpoint(self) -> None:
        result = decide(flashed_tape({}), VOTE_2S)
        self.assertIn(Rejected(FLASH / FPS, FLASH_REASON), result.rejected)
        dates = [b for b in result.boundaries if b.kind == "date"]
        self.assertEqual(dates, midpoint())

    def test_nothing_reaching_the_floor_keeps_the_midpoint(self) -> None:
        self.assertEqual(date_marks(scores({})), midpoint())

    def test_a_floor_of_0_turns_the_snap_off(self) -> None:
        cfg = replace(AT_HALF, date_snap_floor=0.0)
        self.assertEqual(date_marks(scores({93: 20.0}), cfg), midpoint())

    def test_no_frame_scores_keeps_the_midpoint(self) -> None:
        self.assertEqual(date_marks(None), midpoint())

    def test_frames_at_or_outside_the_readings_are_ignored(self) -> None:
        # Frames 90 and 100 sit on the readings themselves, frame 50 far before them.
        frames = scores({50: 30.0, 90: 30.0, 100: 30.0})
        self.assertEqual(date_marks(frames), midpoint())

    def test_the_thresholds_given_normalize_the_strength(self) -> None:
        # At doubled thresholds the 2.5 single ratio and the 3.5 pair ratios are under half.
        tuned = PairRule(single_threshold=6.0, pair_threshold=12.0)
        self.assertEqual(date_marks(scores({93: 20.0}), rule=tuned), midpoint())

    def test_the_default_floor_is_the_calibrated_0_7(self) -> None:
        # Calibrated on real tapes: above every snap onto a not-real entry, below every gain.
        self.assertEqual(DecideConfig().date_snap_floor, 0.7)

    def test_the_default_floor_passes_over_a_change_under_0_7(self) -> None:
        # Single ratios of 2.0 and 2.2 over the 3.0 threshold: 0.67 stays put, 0.73 snaps.
        self.assertEqual(date_marks(scores({93: 16.0}), VOTE_2S), midpoint())
        self.assertEqual(date_marks(scores({93: 17.6}), VOTE_2S), snapped(9.3))

    def test_low_hold_frame_above_fallback_floor_snaps_under_default_floor(
        self,
    ) -> None:
        # Strength 0.667 (< 0.7) with hold=0.315 (< 0.5) snaps directly to frame 93.
        base = scores({93: 16.0})
        hold = [0.9] * N
        hold[93] = 0.315
        frames = base._replace(hold=tuple(hold))
        self.assertEqual(date_marks(frames, VOTE_2S), snapped(9.3))

    def test_high_hold_frame_below_0_7_does_not_snap_under_default_floor(self) -> None:
        # Strength 0.667 with high hold=0.80 stays at the midpoint (then rejected if held).
        base = scores({93: 16.0})
        hold = [0.4] * N
        hold[93] = 0.80
        frames = base._replace(hold=tuple(hold))
        self.assertEqual(date_marks(frames, VOTE_2S), midpoint())

    def test_the_fallback_rule_is_the_detector_s_own(self) -> None:
        # One source: the rule analyze's detector runs at, from cs_cuts' constants.
        want = PairRule(
            single_threshold=cs_cuts.DEFAULT_CUT_THRESHOLD,
            pair_threshold=cs_cuts.DEFAULT_PAIR_THRESHOLD,
            min_scene_len=cs_cuts.MIN_SCENE_LEN,
        )
        self.assertEqual(cs_cuts.DEFAULT_RULE, want)
        self.assertIs(cs_decide.DEFAULT_RULE, cs_cuts.DEFAULT_RULE)


class StrengthTests(unittest.TestCase):
    def test_a_single_frame_scores_its_ratio_over_the_single_threshold(self) -> None:
        frames = scores({93: 20.0})
        strength = cs_snap.frame_strengths(frames, RULE, 91, 100)
        self.assertAlmostEqual(strength[93], 2.5 / RULE.single_threshold)

    def test_a_pair_scores_on_its_larger_half_only(self) -> None:
        frames = scores({93: 18.0, 94: 22.0})
        strength = cs_snap.frame_strengths(frames, RULE, 91, 100)
        pair = cs_pair_rule.pair_ratio(frames.scores, 93, RULE.min_content)
        self.assertAlmostEqual(strength[94], pair / RULE.pair_threshold)
        single = cs_pair_rule.adaptive_ratio(frames.scores, 93, RULE.min_content)
        self.assertAlmostEqual(strength[93], single / RULE.single_threshold)

    def test_a_frame_under_min_content_has_no_single_strength(self) -> None:
        # A background of 8 is under min_content 15: only the pairs score it.
        strength = cs_snap.frame_strengths(scores({}), RULE, 91, 100)
        self.assertAlmostEqual(strength[95], 2.0 / RULE.pair_threshold)

    def test_a_pair_summing_under_min_content_has_no_strength(self) -> None:
        # A background of 4 sums to 8 a pair, under min_content 15: nothing scores.
        self.assertEqual(cs_snap.frame_strengths(scores({}, bg=4.0), RULE, 91, 100), {})

    def test_only_the_frames_asked_for_are_scored(self) -> None:
        strength = cs_snap.frame_strengths(scores({}), RULE, 91, 100)
        self.assertEqual(sorted(strength), list(range(91, 100)))

    def test_frames_too_near_either_end_have_no_strength(self) -> None:
        strength = cs_snap.frame_strengths(scores({}), RULE, 0, N)
        self.assertNotIn(0, strength)
        self.assertNotIn(N - 1, strength)

    def test_a_nan_strength_does_not_wipe_a_valid_one(self) -> None:
        # Frame 96 is unknown: the pair at 93 averages it into a NaN ratio, landing on 93,
        # whose own single ratio does not reach frame 96 and stays a number.
        frames = scores({93: 20.0, 96: math.nan})
        strength = cs_snap.frame_strengths(frames, RULE, 91, 100)
        single = cs_pair_rule.adaptive_ratio(frames.scores, 93, RULE.min_content)
        self.assertAlmostEqual(strength[93], single / RULE.single_threshold)

    def test_mismatched_lists_are_refused(self) -> None:
        frames = scores({})
        short = FrameScores(frames.scores, frames.skips, frames.seconds[:-1])
        with self.assertRaises(ValueError):
            cs_snap.frame_strengths(short, RULE, 91, 100)


class SnapTimeTests(unittest.TestCase):
    def test_the_strongest_frame_wins_and_the_earlier_on_a_tie(self) -> None:
        frames = scores({93: 20.0, 130: 18.0, 140: 20.0})
        self.assertEqual(cs_snap.snap_time(frames, RULE, (5.0, 15.0), [], 0.5), 9.3)

    def test_a_frame_inside_a_taken_span_is_not_chosen(self) -> None:
        frames = scores({93: 20.0, 130: 18.0})
        taken = [(9.2, 9.4)]
        self.assertEqual(cs_snap.snap_time(frames, RULE, (5.0, 15.0), taken, 0.5), 13.0)

    def test_a_frame_under_min_scene_len_of_a_boundary_is_not_chosen(self) -> None:
        frames = scores({93: 20.0})
        near = [(9.9, 9.9)]  # 6 frames on
        clear = [(10.1, 10.1)]  # 8 frames on: min_scene_len, so far enough
        self.assertIsNone(cs_snap.snap_time(frames, RULE, (9.0, 10.0), near, 0.5))
        self.assertEqual(cs_snap.snap_time(frames, RULE, (9.0, 10.0), clear, 0.5), 9.3)

    def test_a_frame_under_the_floor_is_not_chosen(self) -> None:
        frames = scores({93: 20.0})
        self.assertIsNone(cs_snap.snap_time(frames, RULE, (9.0, 10.0), [], 0.9))

    def test_no_frame_strictly_between_gives_none(self) -> None:
        frames = scores({93: 20.0})
        self.assertIsNone(cs_snap.snap_time(frames, RULE, (9.3, 9.3), [], 0.5))

    def test_a_frame_timed_outside_the_span_is_never_chosen(self) -> None:
        # Out-of-order times: frame 16 sits inside the span by index but at 5.0 s.
        values = [BG] * 40
        values[16] = 40.0
        seconds = [i / FPS for i in range(40)]
        seconds[16] = 5.0
        frames = FrameScores(tuple(values), (CUT_SKIP,) * 40, tuple(seconds))
        t = cs_snap.snap_time(frames, RULE, (1.5, 2.5), [], 0.5)
        self.assertTrue(t is None or 1.5 < t < 2.5, t)


class SnapDatesTests(unittest.TestCase):
    def test_a_snap_keeps_clear_of_a_later_mark_left_midway(self) -> None:
        # Frame 99 is 6 frames before the next mark's midpoint at 10.5, which finds
        # nothing to snap to and stays there: so the first mark stays midway too.
        first = Boundary(9.5, 9.5, "date", "medium", REASON)
        second = Boundary(10.5, 10.5, "date", "medium", REASON)
        dates = [(first, (9.0, 10.0)), (second, (10.0, 11.0))]
        marks = cs_snap.snap_dates(dates, scores({99: 20.0}), RULE, [], 0.5)
        self.assertEqual(marks, [first, second])


if __name__ == "__main__":  # pragma: no cover - run directly
    unittest.main()
