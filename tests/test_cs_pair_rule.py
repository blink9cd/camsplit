"""Tests for cs_pair_rule: the single-frame adaptive rule, the flash-guarded pair rule, their
union under min_scene_len, and a Hypothesis property over arbitrary score arrays."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_pair_rule  # noqa: E402 - import follows the sys.path bootstrap above
from cs_pair_rule import PairRule  # noqa: E402 - import follows the sys.path bootstrap above

# A registered profile loaded at import time, never an `@settings` decorator: a `@given`
# test snapshots its settings when decorated, and a longer fuzzing campaign re-applies
# its own. derandomize=True keeps the in-suite run reproducible; deadline=None and the
# too_slow suppression keep a loaded machine from reading as a flaky property.
settings.register_profile(
    "deterministic",
    derandomize=True,
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

#: The quiet background score every built tape holds between its events.
BG = 4.0
#: The built tapes' length in frames.
N = 40
#: A skip score that says the frame before a pair and its second frame differ: a real cut's.
CUT_SKIP = 60.0


def tape(
    events: dict[int, float], *, n: int = N, bg: float = BG
) -> tuple[list[float], list[float]]:
    """Scores at `bg` but `events`, frame 0 at 0.0 as PySceneDetect scores it, and skips
    at CUT_SKIP, so no pair in the tape reads as a flash."""
    scores = [bg] * n
    scores[0] = 0.0
    for t, value in events.items():
        scores[t] = value
    return scores, [CUT_SKIP] * n


class AdaptiveRatioTests(unittest.TestCase):
    """The single-frame half is AdaptiveDetector's rule, ratio for ratio."""

    def test_the_ratio_is_the_score_over_its_four_neighbors_mean(self) -> None:
        scores = [4.0, 4.0, 20.0, 2.0, 6.0]
        self.assertEqual(cs_pair_rule.adaptive_ratio(scores, 2, 15.0), 20.0 / 4.0)

    def test_a_zero_background_is_the_cap_when_the_score_is_content(self) -> None:
        scores = [0.0, 0.0, 20.0, 0.0, 0.0]
        self.assertEqual(cs_pair_rule.adaptive_ratio(scores, 2, 15.0), 255.0)

    def test_a_zero_background_is_zero_when_the_score_is_not_content(self) -> None:
        scores = [0.0, 0.0, 10.0, 0.0, 0.0]
        self.assertEqual(cs_pair_rule.adaptive_ratio(scores, 2, 15.0), 0.0)

    def test_the_ratio_is_capped_at_255(self) -> None:
        scores = [1.0, 1.0, 1000.0, 1.0, 1.0]
        self.assertEqual(cs_pair_rule.adaptive_ratio(scores, 2, 15.0), 255.0)

    def test_a_frame_at_the_threshold_is_a_cut_and_one_below_is_not(self) -> None:
        # 12 over a background of 4 is exactly 3.0; 11.9 is under it.
        at, _ = tape({20: 12.0}, bg=4.0)
        below, _ = tape({20: 11.9}, bg=4.0)
        rule = PairRule(min_content=0.0)
        self.assertEqual(cs_pair_rule.single_frames(at, rule), [20])
        self.assertEqual(cs_pair_rule.single_frames(below, rule), [])

    def test_a_score_under_min_content_is_no_cut_whatever_its_ratio(self) -> None:
        scores, _ = tape({20: 14.9}, bg=0.5)
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [])
        scores, _ = tape({20: 15.0}, bg=0.5)
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [20])

    def test_frames_without_two_neighbors_each_side_are_never_scored(self) -> None:
        # AdaptiveDetector's window: the first two frames and the last two are never targets.
        scores, _ = tape({1: 200.0, N - 2: 200.0})
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [])

    def test_the_threshold_is_the_rules_single_threshold(self) -> None:
        scores, _ = tape({20: 20.0})
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [20])
        rule = PairRule(single_threshold=6.0)
        self.assertEqual(cs_pair_rule.single_frames(scores, rule), [])


class PairRuleTests(unittest.TestCase):
    """A change split over two frames, scored against the window outside them."""

    def test_a_change_split_over_two_frames_is_missed_by_the_single_rule(self) -> None:
        # Each half sits in the other's denominator: 30 / ((4 + 4 + 30 + 4) / 4) = 2.86.
        scores, _ = tape({20: 30.0, 21: 30.0})
        self.assertLess(cs_pair_rule.adaptive_ratio(scores, 20, 15.0), 3.0)
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [])

    def test_the_pair_rule_finds_it_at_the_earlier_frame_on_a_tie(self) -> None:
        scores, skips = tape({20: 30.0, 21: 30.0})
        self.assertEqual(cs_pair_rule.pair_ratio(scores, 20, 15.0), 60.0 / 4.0)
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_the_pair_is_emitted_at_its_larger_half(self) -> None:
        # Neither half reaches 3.0 alone (2.63 and 2.97), so the pair rule places each.
        scores, skips = tape({20: 27.0, 21: 29.0})
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [])
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [21])
        scores, skips = tape({20: 29.0, 21: 27.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_a_pair_under_the_pair_threshold_is_no_cut(self) -> None:
        # (12 + 11) / 4 = 5.75, under 6.0; each half alone is under 3.0 too.
        scores, skips = tape({20: 12.0, 21: 11.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])

    def test_a_pair_at_the_pair_threshold_is_a_cut(self) -> None:
        # (12 + 12) / 4 = 6.0 exactly.
        scores, skips = tape({20: 12.0, 21: 12.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_a_pair_under_min_content_is_no_cut_whatever_its_ratio(self) -> None:
        scores, skips = tape({20: 7.0, 21: 7.0}, bg=0.5)
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])
        scores, skips = tape({20: 8.0, 21: 7.0}, bg=0.5)
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_a_zero_background_pair_is_the_cap_or_zero(self) -> None:
        scores = [0.0, 0.0, 10.0, 10.0, 0.0, 0.0]
        self.assertEqual(cs_pair_rule.pair_ratio(scores, 2, 15.0), 255.0)
        scores = [0.0, 0.0, 5.0, 5.0, 0.0, 0.0]
        self.assertEqual(cs_pair_rule.pair_ratio(scores, 2, 15.0), 0.0)

    def test_a_pair_without_two_frames_each_side_is_never_scored(self) -> None:
        # The last scorable pair starts 4 frames from the end: it needs 2 after its second.
        scores, skips = tape({N - 3: 30.0, N - 2: 30.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])
        scores, skips = tape({N - 4: 30.0, N - 3: 30.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [N - 4])

    def test_the_pair_threshold_is_the_rules_pair_threshold(self) -> None:
        scores, skips = tape({20: 30.0, 21: 30.0})
        rule = PairRule(pair_threshold=16.0)
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, rule), [])


class FlashGuardTests(unittest.TestCase):
    """A one-frame flash returns to the earlier picture, so its skip score is small."""

    def test_a_one_frame_flash_is_dropped(self) -> None:
        scores, skips = tape({20: 30.0, 21: 30.0})
        skips[20] = 2.0
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])

    def test_a_skip_at_the_larger_half_is_kept_and_one_under_it_dropped(self) -> None:
        # The skip score is read at the pair's first frame: frame 19 against frame 21.
        scores, skips = tape({20: 28.0, 21: 26.0})
        skips[20] = 28.0
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])
        skips[20] = 27.9
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])

    def test_the_guard_share_is_the_whole_larger_half(self) -> None:
        self.assertEqual(cs_pair_rule.FLASH_GUARD_SHARE, 1.0)

    def test_an_unknown_skip_score_keeps_the_pair(self) -> None:
        scores, skips = tape({20: 30.0, 21: 30.0})
        skips[20] = math.nan
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_the_guard_never_drops_a_single_frame_cut(self) -> None:
        # A lone 60 is a single-frame cut; a small skip score only guards the pair half.
        scores, skips = tape({20: 60.0})
        skips[:] = [0.0] * N
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])


class UnionTests(unittest.TestCase):
    def test_single_and_pair_cuts_are_both_kept(self) -> None:
        scores, skips = tape({12: 60.0, 25: 30.0, 26: 30.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [12, 25])

    def test_a_cut_found_by_both_rules_is_one_cut(self) -> None:
        scores, skips = tape({20: 60.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [20])

    def test_a_cut_within_min_scene_len_of_the_last_is_dropped(self) -> None:
        scores, skips = tape({12: 60.0, 19: 60.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [12])
        scores, skips = tape({12: 60.0, 20: 60.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [12, 20])

    def test_min_scene_len_counts_from_the_first_frame(self) -> None:
        # AdaptiveDetector's last cut starts at the tape's first frame.
        scores, skips = tape({7: 60.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [])
        scores, skips = tape({8: 60.0})
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [8])

    def test_min_scene_len_is_the_rules(self) -> None:
        scores, skips = tape({12: 60.0, 16: 60.0})
        rule = PairRule(min_scene_len=4)
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, rule), [12, 16])

    def test_the_single_rule_alone_applies_min_scene_len_too(self) -> None:
        scores, _ = tape({12: 60.0, 19: 60.0})
        self.assertEqual(cs_pair_rule.single_frames(scores, PairRule()), [12])

    def test_an_empty_tape_has_no_cuts(self) -> None:
        self.assertEqual(cs_pair_rule.cut_frames([], [], PairRule()), [])

    def test_skips_of_another_length_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "skip"):
            cs_pair_rule.cut_frames([0.0, 1.0], [0.0], PairRule())

    def test_the_default_rule_is_the_shipped_settings(self) -> None:
        rule = PairRule()
        self.assertEqual(
            (rule.single_threshold, rule.pair_threshold, rule.min_content),
            (3.0, 6.0, 15.0),
        )
        self.assertEqual(rule.min_scene_len, 8)


_SCORE = st.floats(min_value=0.0, max_value=1e6, allow_nan=False)
_RULE = st.builds(
    PairRule,
    single_threshold=st.floats(min_value=0.5, max_value=300.0),
    pair_threshold=st.floats(min_value=0.5, max_value=300.0),
    min_content=st.floats(min_value=0.0, max_value=100.0),
    min_scene_len=st.integers(min_value=0, max_value=12),
)


@st.composite
def _scored_tape(draw: st.DrawFn) -> tuple[list[float], list[float]]:
    """Arbitrary non-negative scores and skip scores of the same length."""
    scores = draw(st.lists(_SCORE, max_size=80))
    skips = draw(st.lists(_SCORE, min_size=len(scores), max_size=len(scores)))
    return scores, skips


def _is_single_cut(scores: list[float], t: int, rule: PairRule) -> bool:
    """Whether frame t passes the single-frame rule, re-derived from its stated terms."""
    return (
        scores[t] >= rule.min_content
        and cs_pair_rule.adaptive_ratio(scores, t, rule.min_content)
        >= rule.single_threshold
    )


def _is_guarded_pair_cut(
    scores: list[float], skips: list[float], cut: int, rule: PairRule
) -> bool:
    """Whether `cut` is the larger half of a pair over the pair threshold whose skip
    score reaches FLASH_GUARD_SHARE of that half, re-derived from the stated terms."""
    for t in (cut - 1, cut):
        if not cs_pair_rule.WINDOW <= t < len(scores) - cs_pair_rule.WINDOW - 1:
            continue
        larger_at = t if scores[t] >= scores[t + 1] else t + 1
        larger = scores[larger_at]
        if (
            larger_at == cut
            and scores[t] + scores[t + 1] >= rule.min_content
            and cs_pair_rule.pair_ratio(scores, t, rule.min_content)
            >= rule.pair_threshold
            # Written as the guard's negation so a NaN skip, which keeps its pair, agrees.
            and not skips[t] < cs_pair_rule.FLASH_GUARD_SHARE * larger
        ):
            return True
    return False


@given(_scored_tape(), _RULE)
def test_fuzz_cut_frames(
    tape_: tuple[list[float], list[float]], rule: PairRule
) -> None:
    """The union never crashes, keeps its cuts in order, spaced and inside the scored
    window; each cut is a single-frame cut or a guarded pair's larger half; and no
    single-frame cut is left without a union cut at it or in the min_scene_len frames
    before it."""
    scores, skips = tape_
    cuts = cs_pair_rule.cut_frames(scores, skips, rule)
    assert cuts == sorted(set(cuts)), cuts
    last = 0
    for cut in cuts:
        assert cut - last >= rule.min_scene_len, (cut, last)
        assert cs_pair_rule.WINDOW <= cut < len(scores) - cs_pair_rule.WINDOW, cut
        assert _is_single_cut(scores, cut, rule) or _is_guarded_pair_cut(
            scores, skips, cut, rule
        ), (cut, scores, skips)
        last = cut
    # A cut at most min_scene_len - 1 frames before it, or at it: at min_scene_len 0
    # nothing is spaced out, so the window is the single frame itself.
    reach = max(rule.min_scene_len, 1)
    for single in cs_pair_rule.single_frames(scores, rule):
        assert any(single - reach < cut <= single for cut in cuts), (single, cuts)


class CandidateTests(unittest.TestCase):
    """The candidates before spacing, the set the motion rule measures motion at."""

    def test_the_candidates_are_both_rules_before_min_scene_len(self) -> None:
        # Frame 19 is under min_scene_len of 12, so cut_frames spaces it out; it stays here.
        scores, skips = tape({12: 60.0, 19: 60.0, 25: 30.0, 26: 30.0})
        self.assertEqual(
            cs_pair_rule.candidate_frames(scores, skips, PairRule()), {12, 19, 25}
        )
        self.assertEqual(cs_pair_rule.cut_frames(scores, skips, PairRule()), [12, 25])

    def test_candidate_frames_refuses_skips_of_another_length(self) -> None:
        with self.assertRaisesRegex(ValueError, "skip"):
            cs_pair_rule.candidate_frames([0.0, 1.0], [0.0], PairRule())

    def test_a_single_frame_hit_is_a_candidate(self) -> None:
        scores, skips = tape({20: 60.0})
        found = [
            t
            for t in range(N)
            if cs_pair_rule.is_candidate(scores, skips, t, PairRule())
        ]
        self.assertEqual(found, [20])

    def test_a_pair_is_a_candidate_at_its_larger_half_only(self) -> None:
        scores, skips = tape({20: 27.0, 21: 29.0})
        rule = PairRule()
        self.assertFalse(cs_pair_rule.is_candidate(scores, skips, 20, rule))
        self.assertTrue(cs_pair_rule.is_candidate(scores, skips, 21, rule))
        scores, skips = tape({20: 29.0, 21: 27.0})
        self.assertTrue(cs_pair_rule.is_candidate(scores, skips, 20, rule))
        self.assertFalse(cs_pair_rule.is_candidate(scores, skips, 21, rule))

    def test_a_flash_pair_is_no_candidate(self) -> None:
        scores, skips = tape({20: 30.0, 21: 30.0})
        skips[20] = 2.0
        self.assertFalse(cs_pair_rule.is_candidate(scores, skips, 20, PairRule()))

    def test_frames_outside_the_window_are_never_candidates(self) -> None:
        scores, skips = tape({1: 200.0, N - 2: 200.0})
        rule = PairRule()
        self.assertFalse(cs_pair_rule.is_candidate(scores, skips, 1, rule))
        self.assertFalse(cs_pair_rule.is_candidate(scores, skips, N - 2, rule))

    def test_a_frame_is_judged_by_the_scores_to_three_past_it_and_its_own_skip(
        self,
    ) -> None:
        # The streamed judgment's premise: lists cut just past what t reads judge t alike.
        # The pair at 25 and 26 has the earlier half larger and neither half a single, so
        # frame 25 is judged by score 28, three past it: one score fewer misjudges it.
        scores, skips = tape({20: 27.0, 21: 29.0, 25: 14.0, 26: 12.0, 30: 60.0})
        rule = PairRule()
        self.assertTrue(cs_pair_rule.is_candidate(scores, skips, 25, rule))
        short = 25 + cs_pair_rule.WINDOW + 1
        self.assertFalse(
            cs_pair_rule.is_candidate(scores[:short], skips[:26], 25, rule)
        )
        for t in range(N):
            reach = t + cs_pair_rule.WINDOW + 2
            with self.subTest(t=t):
                self.assertEqual(
                    cs_pair_rule.is_candidate(scores[:reach], skips[: t + 1], t, rule),
                    cs_pair_rule.is_candidate(scores, skips, t, rule),
                )


_SKIP = st.one_of(_SCORE, st.just(math.nan))


@st.composite
def _skipped_tape(draw: st.DrawFn) -> tuple[list[float], list[float]]:
    """Arbitrary non-negative scores, and skip scores of the same length, NaN included."""
    scores = draw(st.lists(_SCORE, max_size=60))
    skips = draw(st.lists(_SKIP, min_size=len(scores), max_size=len(scores)))
    return scores, skips


@given(_skipped_tape(), _RULE)
def test_fuzz_is_candidate(
    tape_: tuple[list[float], list[float]], rule: PairRule
) -> None:
    """A frame is a candidate exactly when it is in both rules' pre-spacing union."""
    scores, skips = tape_
    union = cs_pair_rule.candidate_frames(scores, skips, rule)
    found = {
        t
        for t in range(len(scores))
        if cs_pair_rule.is_candidate(scores, skips, t, rule)
    }
    assert found == union, (found, union)


class FuzzTests(unittest.TestCase):
    def test_fuzz_property_runs_under_unittest(self) -> None:
        test_fuzz_cut_frames()

    def test_fuzz_is_candidate_runs_under_unittest(self) -> None:
        test_fuzz_is_candidate()


if __name__ == "__main__":
    unittest.main()
