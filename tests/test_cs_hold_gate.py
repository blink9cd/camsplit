"""Tests for cs_hold_gate: gap picture-hold gate and combined picture-hold cut gate."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_decide  # noqa: E402 - import follows the sys.path bootstrap above
import cs_hold_gate  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig, Run  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    Boundary,
    CutCandidate,
    FrameScores,
    JunkSample,
    Signals,
)


def _frames(
    seconds: tuple[float, ...],
    scores: tuple[float, ...],
    hold: tuple[float, ...] | None,
    audio_step: tuple[float, ...] | None = None,
) -> FrameScores:
    """Build a FrameScores with neutral skips and optional hold / audio_step."""
    skips = tuple(math.nan for _ in seconds)
    return FrameScores(scores, skips, seconds, hold=hold, audio_step=audio_step)


class GapHoldGateTests(unittest.TestCase):
    def test_rejects_gap_when_hold_over_max_and_score_under_max(self) -> None:
        frames = _frames(
            (9.0, 10.0, 10.5, 11.0),
            (2.0, 15.0, 20.0, 3.0),
            (0.9, 0.8, 0.55, 0.9),
        )
        gaps = (Run(10.0, 10.6, "snow"),)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, DecideConfig())
        self.assertEqual(kept, ())
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].t, 10.0)
        self.assertIn(cs_hold_gate.REASON_GAP_HELD, rejected[0].reason)

    def test_keeps_gap_when_score_reaches_or_exceeds_max(self) -> None:
        frames = _frames((10.0, 10.2), (26.0, 5.0), (0.85, 0.85))
        gaps = (Run(10.0, 10.5, "snow"),)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, DecideConfig())
        self.assertEqual(kept, gaps)
        self.assertEqual(rejected, [])

    def test_keeps_gap_when_hold_at_or_under_max(self) -> None:
        frames = _frames((10.0, 10.2), (10.0, 5.0), (0.40, 0.20))
        gaps = (Run(10.0, 10.5, "snow"),)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, DecideConfig())
        self.assertEqual(kept, gaps)
        self.assertEqual(rejected, [])

    def test_fallback_to_min_window_hold_when_peak_hold_is_nan(self) -> None:
        frames = _frames(
            (10.0, 10.2, 10.4),
            (5.0, 18.0, 4.0),
            (0.60, math.nan, 0.50),
        )
        gaps = (Run(10.0, 10.5, "snow"),)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, DecideConfig())
        self.assertEqual(kept, ())
        self.assertEqual(len(rejected), 1)

    def test_off_switches_and_missing_frames_keep_all_gaps(self) -> None:
        frames = _frames((10.0,), (5.0,), (0.95,))
        gaps = (Run(10.0, 10.5, "snow"),)
        for cfg in (
            DecideConfig(gap_hold_max=0.0),
            DecideConfig(gap_hold_max=1.0),
            DecideConfig(gap_score_max=0.0),
        ):
            kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, cfg)
            self.assertEqual(kept, gaps)
            self.assertEqual(rejected, [])
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, None, DecideConfig())
        self.assertEqual(kept, gaps)
        self.assertEqual(rejected, [])
        no_hold = _frames((10.0,), (5.0,), None)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, no_hold, DecideConfig())
        self.assertEqual(kept, gaps)
        self.assertEqual(rejected, [])

    def test_empty_window_keeps_gap(self) -> None:
        frames = _frames((1.0, 2.0), (5.0, 5.0), (0.95, 0.95))
        gaps = (Run(10.0, 10.5, "snow"),)
        kept, rejected = cs_hold_gate.filter_held_gaps(gaps, frames, DecideConfig())
        self.assertEqual(kept, gaps)
        self.assertEqual(rejected, [])


class CutHoldGateTests(unittest.TestCase):
    def test_rejects_unconfirmed_cut_with_high_hold_and_burst_neighbor(self) -> None:
        # Cut at 10.0 with hold=0.80 and a high-score (>=30) frame at 12.0 (within 5 s).
        frames = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 32.0),
            (0.9, 0.80, 0.9),
        )
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], frames, DecideConfig())
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].t, 10.0)
        self.assertEqual(rejected[0].reason, cs_hold_gate.REASON_CUT_BURST)

    def test_rejects_unconfirmed_cut_with_high_hold_and_low_audio_step(self) -> None:
        # No burst neighbor, but audio_step=0.03 < 0.06.
        frames = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 5.0),
            (0.9, 0.80, 0.9),
            audio_step=(math.nan, 0.03, math.nan),
        )
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], frames, DecideConfig())
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].reason, cs_hold_gate.REASON_CUT_AUDIO)

    def test_keeps_unconfirmed_cut_when_audio_step_high_and_no_burst(self) -> None:
        frames = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 5.0),
            (0.9, 0.80, 0.9),
            audio_step=(math.nan, 0.25, math.nan),
        )
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], frames, DecideConfig())
        self.assertEqual(kept, [cut])
        self.assertEqual(rejected, [])

    def test_never_rejects_confirmed_cut_clock_or_cut_date(self) -> None:
        frames = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 40.0),
            (0.9, 0.95, 0.9),
            audio_step=(math.nan, 0.01, math.nan),
        )
        clock_cut = Boundary(10.0, 10.0, "cut+clock", "high", "cut and clock jump")
        date_cut = Boundary(10.0, 10.0, "cut+date", "high", "cut and date change")
        kept, rejected = cs_hold_gate.filter_held_cuts(
            [clock_cut, date_cut], frames, DecideConfig()
        )
        self.assertEqual(kept, [clock_cut, date_cut])
        self.assertEqual(rejected, [])

    def test_off_switches_disable_cut_gate_or_audio_half(self) -> None:
        frames = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 5.0),
            (0.9, 0.85, 0.9),
            audio_step=(math.nan, 0.02, math.nan),
        )
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        # Disabling audio half keeps a cut with no burst neighbor.
        kept, rejected = cs_hold_gate.filter_held_cuts(
            [cut], frames, DecideConfig(cut_audio_step_min=0.0)
        )
        self.assertEqual(kept, [cut])
        self.assertEqual(rejected, [])
        # Disabling cut_hold_max keeps everything.
        for val in (0.0, 1.0):
            kept, rejected = cs_hold_gate.filter_held_cuts(
                [cut], frames, DecideConfig(cut_hold_max=val)
            )
            self.assertEqual(kept, [cut])
            self.assertEqual(rejected, [])

    def test_keeps_cut_with_low_hold_or_unavailable_audio_step(self) -> None:
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        # Low hold keeps the cut even with burst neighbor and low audio step.
        low_hold = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 40.0),
            (0.9, 0.30, 0.9),
            audio_step=(math.nan, 0.01, math.nan),
        )
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], low_hold, DecideConfig())
        self.assertEqual(kept, [cut])
        self.assertEqual(rejected, [])
        # High hold, no burst, audio_step=None -> kept.
        no_audio = _frames((8.0, 10.0, 12.0), (5.0, 35.0, 5.0), (0.9, 0.85, 0.9))
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], no_audio, DecideConfig())
        self.assertEqual(kept, [cut])
        self.assertEqual(rejected, [])
        # High hold, no burst, all-NaN audio_step -> kept.
        nan_audio = _frames(
            (8.0, 10.0, 12.0),
            (5.0, 35.0, 5.0),
            (0.9, 0.85, 0.9),
            audio_step=(math.nan, math.nan, math.nan),
        )
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], nan_audio, DecideConfig())
        self.assertEqual(kept, [cut])
        self.assertEqual(rejected, [])

    def test_audio_step_falls_back_to_nearest_finite_in_window(self) -> None:
        # Exact frame at 10.0 has NaN audio_step, neighbor at 10.1 has 0.02 -> rejected.
        frames = _frames(
            (8.0, 10.0, 10.1, 12.0),
            (5.0, 35.0, 10.0, 5.0),
            (0.9, 0.85, 0.85, 0.9),
            audio_step=(math.nan, math.nan, 0.02, math.nan),
        )
        cut = Boundary(10.0, 10.0, "cut", "medium", cs_decide.REASON_UNREADABLE)
        kept, rejected = cs_hold_gate.filter_held_cuts([cut], frames, DecideConfig())
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].reason, cs_hold_gate.REASON_CUT_AUDIO)

    def test_decide_integrates_both_gates(self) -> None:
        # Content 0..20s with a snow gap at 5.0..5.5 (held picture, low score -> rejected)
        # and an unconfirmed cut at 12.0 (high hold, low audio_step -> rejected).
        junk = tuple(
            JunkSample(round(i * 0.1, 1), "snow" if 50 <= i < 55 else None)
            for i in range(200)
        )
        frames = _frames(
            (5.0, 5.2, 12.0, 15.0),
            (10.0, 12.0, 35.0, 5.0),
            (0.75, 0.70, 0.85, 0.90),
            audio_step=(math.nan, math.nan, 0.02, math.nan),
        )
        signals = Signals(
            duration=20.0,
            step=0.1,
            junk=junk,
            cuts=(CutCandidate(12.0, "pairs"),),
            clock=(),
            frames=frames,
        )
        decision = cs_decide.decide(signals, DecideConfig())
        self.assertEqual(decision.boundaries, ())
        reasons = {r.reason for r in decision.rejected}
        self.assertIn(cs_hold_gate.REASON_CUT_AUDIO, reasons)
        self.assertTrue(any(cs_hold_gate.REASON_GAP_HELD in r for r in reasons))


class DateHoldGateTests(unittest.TestCase):
    def test_held_date_boundary_is_rejected(self) -> None:
        frames = _frames((9.0, 10.0, 11.0), (5.0, 10.0, 5.0), (0.9, 0.85, 0.9))
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1990-03-18 to 1980-03-18"
        )
        kept, rejected = cs_hold_gate.filter_held_dates([bnd], frames, DecideConfig())
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertIn(cs_hold_gate.REASON_DATE_HELD, rejected[0].reason)

    def test_low_hold_date_boundary_is_kept(self) -> None:
        frames = _frames((9.0, 10.0, 11.0), (5.0, 35.0, 5.0), (0.9, 0.35, 0.9))
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1992-10-31 to 1992-11-22"
        )
        kept, rejected = cs_hold_gate.filter_held_dates([bnd], frames, DecideConfig())
        self.assertEqual(kept, [bnd])
        self.assertEqual(rejected, [])

    def test_nearby_high_score_flash_does_not_reject_low_hold_date_boundary(
        self,
    ) -> None:
        # A flash 0.3 s away with high score and high hold must not shadow the boundary's
        # own low hold.
        frames = _frames((9.7, 10.0), (60.0, 19.2), (0.9, 0.1))
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1997-06-14 to 1997-07-02"
        )
        kept, rejected = cs_hold_gate.filter_held_dates([bnd], frames, DecideConfig())
        self.assertEqual(kept, [bnd])
        self.assertEqual(rejected, [])

    def test_date_boundary_with_no_finite_hold_in_window_is_kept(self) -> None:
        frames = _frames((10.0,), (10.0,), (math.nan,))
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1997-06-14 to 1997-07-02"
        )
        kept, rejected = cs_hold_gate.filter_held_dates([bnd], frames, DecideConfig())
        self.assertEqual(kept, [bnd])
        self.assertEqual(rejected, [])

    def test_disabled_when_threshold_out_of_range_or_no_hold(self) -> None:
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1990-03-18 to 1980-03-18"
        )
        frames = _frames((10.0,), (5.0,), (0.95,))
        for bad in (0.0, 1.0):
            kept, rejected = cs_hold_gate.filter_held_dates(
                [bnd], frames, DecideConfig(date_hold_max=bad)
            )
            self.assertEqual((kept, rejected), ([bnd], []))
        kept, rejected = cs_hold_gate.filter_held_dates([bnd], None, DecideConfig())
        self.assertEqual((kept, rejected), ([bnd], []))

    def test_date_hold_gate_uses_min_hold_across_transition_span(self) -> None:
        # Unsnapped midpoint at 1153.0 sits in a held shot (0.95), while the real cut at
        # 1152.084 inside the transition interval (1149.5, 1156.5) has hold=0.315.
        frames = _frames(
            (1149.5, 1152.084, 1153.0, 1156.5),
            (5.0, 40.4, 5.0, 5.0),
            (0.95, 0.315, 0.95, 0.95),
        )
        bnd = Boundary(
            1153.0, 1153.0, "date", "medium", "date change 1989-03-10 to 1992-06-07"
        )
        kept, rejected = cs_hold_gate.filter_held_dates(
            [bnd], frames, DecideConfig(), spans=[(1149.5, 1156.5)]
        )
        self.assertEqual(kept, [bnd])
        self.assertEqual(rejected, [])

    def test_date_hold_gate_rejects_when_entire_transition_span_is_held(self) -> None:
        frames = _frames(
            (1149.5, 1152.0, 1153.0, 1156.5),
            (5.0, 8.0, 5.0, 5.0),
            (0.90, 0.82, 0.95, 0.88),
        )
        bnd = Boundary(
            1153.0, 1153.0, "date", "medium", "date change 1989-03-10 to 1992-06-07"
        )
        kept, rejected = cs_hold_gate.filter_held_dates(
            [bnd], frames, DecideConfig(), spans=[(1149.5, 1156.5)]
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertIn(cs_hold_gate.REASON_DATE_HELD, rejected[0].reason)

    def test_date_hold_gate_refuses_mismatched_spans_length(self) -> None:
        frames = _frames((10.0,), (5.0,), (0.9,))
        bnd = Boundary(
            10.0, 10.0, "date", "medium", "date change 1990-03-18 to 1980-03-18"
        )
        with self.assertRaises(ValueError):
            cs_hold_gate.filter_held_dates([bnd], frames, DecideConfig(), spans=[])

    def test_date_hold_gate_ignores_distant_low_hold_in_wide_ocr_dropout_span(
        self,
    ) -> None:
        # Wide 60 s OCR-dropout span with a stray low-hold frame 20 s away from midpoint
        # must still reject when hold at the midpoint is high.
        frames = _frames(
            (430.5, 445.0, 463.0, 495.5),
            (5.0, 20.0, 5.0, 5.0),
            (0.95, 0.30, 0.96, 0.95),
        )
        bnd = Boundary(
            463.0, 463.0, "date", "medium", "date change 1988-02-25 to 1989-12-25"
        )
        kept, rejected = cs_hold_gate.filter_held_dates(
            [bnd], frames, DecideConfig(), spans=[(430.5, 495.5)]
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)
        self.assertIn(cs_hold_gate.REASON_DATE_HELD, rejected[0].reason)

    def test_date_hold_gate_checks_snapped_boundary_at_its_own_frame(self) -> None:
        # A snapped boundary whose snapped frame itself has high hold is rejected even if
        # another frame inside the transition span had low hold.
        frames = _frames(
            (53.5, 55.9, 60.0, 62.5),
            (5.0, 25.0, 5.0, 5.0),
            (0.95, 0.94, 0.40, 0.95),
        )
        bnd = Boundary(
            55.9,
            55.9,
            "date",
            "medium",
            "date change 1994-01-16 to 1994-01-10, at the strongest change",
        )
        kept, rejected = cs_hold_gate.filter_held_dates(
            [bnd], frames, DecideConfig(), spans=[(53.5, 62.5)]
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(rejected), 1)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
