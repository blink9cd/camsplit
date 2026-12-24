"""Tests for the flash rule: a flash or exposure jump the picture holds through is no cut.

Every tape is 20 s of picture with no clock, frame scores at 10 frames a second over a
quiet background (`test_cs_snap.scores`), and one spike at frame 100, 10.0 s, that the
`pairs` single-frame rule flags. Both pairs holding that frame are flash-guarded by a low
skip score unless a test says otherwise, so the cut is a single-rule hit only.
"""

from __future__ import annotations

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_flash  # noqa: E402 - import follows the sys.path bootstrap above
import cs_pair_rule  # noqa: E402 - same bootstrap
from cs_decide import DEFAULT_RULE, DecideConfig, decide  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    CutCandidate,
    Decision,
    FrameScores,
    Rejected,
    Signals,
)
from test_cs_decide import signals  # noqa: E402 - shared fixture builders
from test_cs_snap import N, scores  # noqa: E402 - shared fixture builders

SPIKE = 100
SPIKE_T = 10.0
SPIKE_SCORE = 60.0
# The calibrated defaults: each the midpoint of the gap the owner's
# tapes left between real and false cuts, measured on the 96 x 64 hold thumbnail.
CALIBRATED_SKIP_SHARE_MAX = 0.885
CALIBRATED_HOLD_MIN = 0.734
# A skip score at 0.3 of the spike: under the default share, so the pair is guarded.
FLASH_SKIP = 18.0
HIGH_HOLD = 0.9
LOW_HOLD = 0.3
#: How every flash's reason begins, and its whole reason at the calibrated bounds.
REASON_HEAD = "flash or exposure: picture holds"
REASON = REASON_HEAD + " over 0.734, skip share under 0.885"
# The holds the property test draws: unknown, a cut's, either side of the bound, a flash's.
HOLDS = [math.nan, 0.1, 0.7, 0.8, 0.95]
# The snow glitch's midpoint, within --cut-merge of the flash, and a detector cut past it.
GLITCH_T = 10.3
GLITCH_REASON = "glitch, no detector cut within 1 s"
FAR_T = 12.0
# Frames within the default --junk-edge of either tape end, with a frame to spare for a pair.
EDGE_FRAMES = 12


def frames(
    hold: float | None = HIGH_HOLD, skip: float = FLASH_SKIP, spike: float = SPIKE_SCORE
) -> FrameScores:
    """The spike tape's frame scores, its two pairs' skip at `skip`, and a hold series.

    The hold is `hold` at the spike and 0 elsewhere, or no series at all for None.
    """
    found = scores({SPIKE: spike}, {SPIKE - 1: skip, SPIKE: skip})
    if hold is None:
        return found
    series = [0.0] * N
    series[SPIKE] = hold
    return found._replace(hold=tuple(series))


def tape(
    found: FrameScores | None, cuts: tuple[CutCandidate, ...] | None = None
) -> Signals:
    """The 20 s tape with a `pairs` candidate at the spike unless `cuts` says otherwise."""
    base = signals(20.0)
    chosen = (CutCandidate(SPIKE_T, "pairs"),) if cuts is None else cuts
    return replace(base, cuts=chosen, frames=found)


def glitched(cuts: tuple[CutCandidate, ...] | None = None) -> Signals:
    """The spike tape with a 0.2 s snow glitch at `GLITCH_T`, merged with the flash."""
    base = tape(frames(), cuts)
    return replace(base, junk=signals(20.0, {(10.2, 10.4): "snow"}).junk)


def flash_cuts(cuts: list[CutCandidate], found: FrameScores) -> frozenset[CutCandidate]:
    """The candidates among `cuts` the rule calls flashes on `found`, at the defaults."""
    flashes = cs_flash.flash_frames(found, DEFAULT_RULE, DecideConfig())
    return cs_flash.cuts_on(cuts, found.seconds, flashes)


def cut_starts(result: Decision) -> list[float]:
    """Where each cut boundary lies."""
    return [b.start for b in result.boundaries if b.kind.startswith("cut")]


class FlashRuleTests(unittest.TestCase):
    def test_the_defaults_are_the_calibrated_midpoints(self) -> None:
        cfg = DecideConfig()
        self.assertEqual(cfg.flash_skip_share_max, CALIBRATED_SKIP_SHARE_MAX)
        self.assertEqual(cfg.flash_hold_min, CALIBRATED_HOLD_MIN)

    def test_a_guarded_single_rule_hit_the_picture_holds_through_is_dropped(
        self,
    ) -> None:
        result = decide(tape(frames()), DecideConfig())
        self.assertEqual(cut_starts(result), [])
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)
        self.assertEqual(len(result.clips), 1)

    def test_the_reason_states_the_bounds_it_was_judged_by(self) -> None:
        cfg = DecideConfig(flash_skip_share_max=0.5, flash_hold_min=0.8)
        why = REASON_HEAD + " over 0.8, skip share under 0.5"
        self.assertIn(Rejected(SPIKE_T, why), decide(tape(frames()), cfg).rejected)

    def test_a_low_hold_is_a_real_cut_and_kept(self) -> None:
        result = decide(tape(frames(hold=LOW_HOLD)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_an_unknown_hold_keeps_the_cut(self) -> None:
        result = decide(tape(frames(hold=math.nan)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_cut_an_unguarded_pair_gives_is_kept(self) -> None:
        # Skip scores at the spike's own size: the picture does not return, so no guard.
        result = decide(tape(frames(skip=SPIKE_SCORE)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_skip_share_at_the_bound_keeps_the_cut(self) -> None:
        # The default share of the spike: still guarded as a pair (the guard's bound is the
        # whole larger half), but not under the share the rule drops at.
        cfg = DecideConfig()
        skip = cfg.flash_skip_share_max * SPIKE_SCORE
        result = decide(tape(frames(skip=skip)), cfg)
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_hold_at_the_bound_keeps_the_cut(self) -> None:
        cfg = DecideConfig(flash_hold_min=HIGH_HOLD)
        self.assertEqual(cut_starts(decide(tape(frames()), cfg)), [SPIKE_T])

    def test_a_skip_share_max_of_0_turns_the_rule_off(self) -> None:
        cfg = DecideConfig(flash_skip_share_max=0.0)
        result = decide(tape(frames()), cfg)
        self.assertEqual(cut_starts(result), [SPIKE_T])
        self.assertNotIn(Rejected(SPIKE_T, REASON), result.rejected)

    def test_no_frame_scores_is_no_rule(self) -> None:
        result = decide(tape(None), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_frame_scores_without_a_hold_series_is_no_rule(self) -> None:
        result = decide(tape(frames(hold=None)), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_another_detectors_candidate_at_the_frame_is_kept(self) -> None:
        cuts = (CutCandidate(SPIKE_T, "scenedetect"),)
        self.assertEqual(
            cut_starts(decide(tape(frames(), cuts), DecideConfig())), [10.0]
        )

    def test_a_candidate_at_no_frame_time_is_kept(self) -> None:
        cuts = (CutCandidate(10.05, "pairs"),)
        result = decide(tape(frames(), cuts), DecideConfig())
        self.assertEqual(cut_starts(result), [10.05])

    def test_a_kept_candidate_merged_with_the_flash_keeps_its_cut(self) -> None:
        cuts = (CutCandidate(SPIKE_T, "pairs"), CutCandidate(10.4, "scenedetect"))
        result = decide(tape(frames(), cuts), DecideConfig())
        self.assertEqual(cut_starts(result), [SPIKE_T])

    def test_a_glitch_the_flash_alone_supported_drops_with_it(self) -> None:
        result = decide(glitched(), DecideConfig())
        self.assertEqual(cut_starts(result), [])
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)
        # The glitch rule drops the glitch left behind, under its own reason: the flash
        # is no support.
        self.assertIn(Rejected(GLITCH_T, GLITCH_REASON), result.rejected)

    def test_a_glitch_support_of_0_keeps_the_glitch_merged_with_a_flash(self) -> None:
        # The glitch rule off keeps every glitch, so the flash goes and the glitch's
        # own cut stays.
        result = decide(glitched(), DecideConfig(glitch_support_s=0.0))
        self.assertEqual(cut_starts(result), [GLITCH_T])
        self.assertIn(Rejected(SPIKE_T, REASON), result.rejected)

    def test_a_distant_detector_cut_supports_the_glitch_merged_with_a_flash(
        self,
    ) -> None:
        # A support radius past --cut-merge reaches a detector cut in another group.
        far = CutCandidate(FAR_T, "scenedetect")
        sig = glitched((CutCandidate(SPIKE_T, "pairs"), far))
        cfg = DecideConfig(glitch_support_s=3.0)
        self.assertEqual(cut_starts(decide(sig, cfg)), [GLITCH_T, FAR_T])
        off = replace(cfg, flash_skip_share_max=0.0)
        self.assertEqual(cut_starts(decide(sig, off)), [SPIKE_T, FAR_T])


@st.composite
def content_tapes(draw: st.DrawFn) -> Signals:
    """20 s of picture, random spikes, skips, and holds, and the pairs detector's own cuts.

    No junk run absorbs a cut here, unlike the decide property test's tapes, so every
    flash the flash rule finds changes the decision.
    """
    # Spikes stay clear of the tape's 1 s edges, where a kept cut is a tape-edge rejection
    # rather than a cut, so with the rule off a flash there would show as no cut.
    events = draw(
        st.dictionaries(
            st.integers(EDGE_FRAMES, N - EDGE_FRAMES), st.floats(0.0, 80.0), max_size=12
        )
    )
    # Each spike's two pairs guarded (0) or not (60), so many a spike is single-only.
    pick = st.sampled_from([0.0, 60.0])
    skips = {t + d: draw(pick) for t in sorted(events) for d in (-1, 0)}
    holds = draw(st.lists(st.sampled_from(HOLDS), min_size=N, max_size=N))
    found = scores(events, skips)._replace(hold=tuple(holds))
    cut = cs_pair_rule.cut_frames(found.scores, found.skips, DEFAULT_RULE)
    return tape(found, tuple(CutCandidate(found.seconds[t], "pairs") for t in cut))


class FlashProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(content_tapes(), st.sampled_from([0.5, 0.885, 1.5]))
    def test_the_flash_rule_only_ever_removes_cuts(
        self, sig: Signals, share_max: float
    ) -> None:
        # Isolate the flash rule from the cut picture-hold gate, which would otherwise
        # reject a held flash in a burst when the flash rule is turned off.
        cfg = DecideConfig(flash_skip_share_max=share_max, cut_hold_max=0.0)
        on, off = decide(sig, cfg), decide(sig, replace(cfg, flash_skip_share_max=0.0))
        self.assertLessEqual(set(cut_starts(on)), set(cut_starts(off)))
        frames = sig.frames
        assert frames is not None and frames.hold is not None
        for r in on.rejected:
            if r.reason.startswith(REASON_HEAD):
                t = frames.seconds.index(r.t)
                self.assertLess(cs_flash.skip_share(frames, t), share_max)
                self.assertGreater(frames.hold[t], cfg.flash_hold_min)
                self.assertNotIn(r.t, cut_starts(on))
                self.assertIn(r.t, cut_starts(off))


class FlashPartsTests(unittest.TestCase):
    def test_the_skip_share_is_the_skip_over_the_larger_half(self) -> None:
        found = frames()
        self.assertAlmostEqual(cs_flash.skip_share(found, SPIKE), 0.3)

    def test_the_last_frame_and_a_zero_pair_have_no_skip_share(self) -> None:
        found = frames()
        self.assertTrue(math.isnan(cs_flash.skip_share(found, N - 1)))
        flat = FrameScores((0.0, 0.0), (math.nan, math.nan), (0.0, 0.1))
        self.assertTrue(math.isnan(cs_flash.skip_share(flat, 0)))

    def test_a_time_two_frames_share_is_a_flash_only_when_both_are(self) -> None:
        # Variable frame rate can stamp two frames alike: the candidate's own is unknown.
        found = frames()
        seconds = list(found.seconds)
        seconds[SPIKE + 1] = seconds[SPIKE]
        twin = found._replace(seconds=tuple(seconds))
        cut = CutCandidate(SPIKE_T, "pairs")
        self.assertEqual(flash_cuts([cut], twin), frozenset())
        self.assertEqual(flash_cuts([cut], found), {cut})

    def test_a_hold_series_of_another_length_is_refused(self) -> None:
        found = frames()._replace(hold=(0.5,))
        with self.assertRaisesRegex(ValueError, "hold"):
            decide(tape(found), DecideConfig())


if __name__ == "__main__":
    unittest.main()
