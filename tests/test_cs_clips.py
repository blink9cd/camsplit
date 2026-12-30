"""Tests for cs_clips, the clips stage on its own: spans from plain values, then clips."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_clips  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import Clip, Dropped, JunkSample  # noqa: E402 - same bootstrap

STEP = 0.1


class ContentSpanTests(unittest.TestCase):
    """The content between its edges, less the gaps, split at each point inside it."""

    def test_gaps_are_cut_out_and_points_split_what_is_left(self) -> None:
        spans = cs_clips.content_spans((1.0, 20.0), [(5.0, 6.0)], [3.0, 6.0, 9.0])
        self.assertEqual(spans, [(1.0, 3.0), (3.0, 5.0), (6.0, 9.0), (9.0, 20.0)])

    def test_no_gap_and_no_point_is_one_span(self) -> None:
        self.assertEqual(cs_clips.content_spans((0.0, 8.0), [], []), [(0.0, 8.0)])


class MakeClipTests(unittest.TestCase):
    """Each span trimmed of its junk edges, flagged when short, dropped when under min."""

    def test_spans_are_trimmed_flagged_and_dropped(self) -> None:
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        junk[0] = JunkSample(0.0, "unstable")
        spans = [(0.0, 5.0), (5.0, 6.5), (6.5, 7.0)]
        clips, dropped = cs_clips.make_clips(
            spans, junk, STEP, ([], []), DecideConfig()
        )
        self.assertEqual(
            clips,
            [
                Clip(1, 0.2, 5.0, 0.2, 0.0, (), None),
                Clip(2, 5.0, 6.5, 0.0, 0.0, (cs_clips.SHORT_FLAG,), None),
            ],
        )
        self.assertEqual(
            dropped, [Dropped(6.5, 7.0, "0.5 s long, under --min-clip 1 s")]
        )

    def test_gap_adjacent_tail_trims_across_none_samples_within_cap(self) -> None:
        # Mimics T5-2 c22: snow/unstable at -0.8..-0.7 s separated by None from gap at 10.0.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        junk[92] = JunkSample(9.2, "snow")
        junk[93] = JunkSample(9.3, "unstable")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges={10.0}
        )
        self.assertEqual(dropped, [])
        self.assertEqual(clips, [Clip(1, 0.0, 9.1, 0.0, 0.9, (), None)])

    def test_gap_adjacent_head_trims_across_none_samples_within_cap(self) -> None:
        # Gap ends at 0.0; unstable at +0.4 s separated by None samples from gap edge.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        junk[4] = JunkSample(0.4, "unstable")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges={0.0}
        )
        self.assertEqual(dropped, [])
        self.assertEqual(clips, [Clip(1, 0.6, 10.0, 0.6, 0.0, (), None)])

    def test_contiguous_cut_edge_stays_conservative_at_first_none(self) -> None:
        # Not in junk_edges: None at 9.9 stops tail trim before unstable at 9.8.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        junk[98] = JunkSample(9.8, "unstable")
        clips, _ = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges=frozenset()
        )
        self.assertEqual(clips, [Clip(1, 0.0, 10.0, 0.0, 0.0, (), None)])

    def test_short_junk_heavy_clip_is_dropped(self) -> None:
        # 1.1 s clip (< short_clip_s=2.0) with 3/11 (~27%) junk samples is dropped.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(20)]
        for idx in (3, 5, 7):
            junk[idx] = JunkSample(round(idx * STEP, 6), "snow")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 1.1)], junk, STEP, ([], []), DecideConfig()
        )
        self.assertEqual(clips, [])
        self.assertEqual(dropped, [Dropped(0.0, 1.1, "1.1 s long with 27% junk")])

    def test_short_clean_clip_is_kept_with_short_flag(self) -> None:
        # 1.1 s clip with 1/11 (~9% < 20%) junk samples stays a short clip.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(20)]
        junk[5] = JunkSample(0.5, "unstable")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 1.1)], junk, STEP, ([], []), DecideConfig()
        )
        self.assertEqual(dropped, [])
        self.assertEqual(
            clips, [Clip(1, 0.0, 1.1, 0.0, 0.0, (cs_clips.SHORT_FLAG,), None)]
        )

    def test_long_contiguous_tail_junk_trims_past_edge_cap(self) -> None:
        # 3.0 s of contiguous trailing unstable junk is trimmed in full, not capped at 1.5 s.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        for idx in range(70, 100):
            junk[idx] = JunkSample(round(idx * STEP, 6), "unstable")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges={10.0}
        )
        self.assertEqual(dropped, [])
        self.assertEqual(clips, [Clip(1, 0.0, 6.9, 0.0, 3.1, (), None)])

    def test_long_contiguous_head_junk_trims_past_edge_cap(self) -> None:
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        for idx in range(0, 25):
            junk[idx] = JunkSample(round(idx * STEP, 6), "unstable")
        clips, dropped = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges={0.0}
        )
        self.assertEqual(dropped, [])
        self.assertEqual(clips, [Clip(1, 2.6, 10.0, 2.6, 0.0, (), None)])

    def test_scan_window_does_not_jump_past_none_beyond_edge_cap(self) -> None:
        # Junk at 8.0 is outside the 1.5 s scan window from 10.0 and separated by None.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(100)]
        junk[80] = JunkSample(8.0, "snow")
        clips, _ = cs_clips.make_clips(
            [(0.0, 10.0)], junk, STEP, ([], []), DecideConfig(), junk_edges={10.0}
        )
        self.assertEqual(clips, [Clip(1, 0.0, 9.9, 0.0, 0.1, (), None)])

    def test_gap_edge_guard_respects_min_clip_duration(self) -> None:
        # Exact 1.0 s span between two gaps must not be shrunk below min_clip_s=1.0.
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(20)]
        clips, dropped = cs_clips.make_clips(
            [(0.0, 1.0)],
            junk,
            STEP,
            ([], []),
            DecideConfig(min_clip_s=1.0),
            junk_edges={0.0, 1.0},
        )
        self.assertEqual(dropped, [])
        self.assertEqual(
            clips, [Clip(1, 0.0, 1.0, 0.0, 0.0, (cs_clips.SHORT_FLAG,), None)]
        )

    def test_gap_edge_guard_does_not_collapse_single_step_when_min_clip_is_none(
        self,
    ) -> None:
        junk = [JunkSample(round(i * STEP, 6), None) for i in range(10)]
        clips, dropped = cs_clips.make_clips(
            [(0.0, 0.1)],
            junk,
            STEP,
            ([], []),
            DecideConfig(min_clip_s=None),
            junk_edges={0.0, 0.1},
        )
        self.assertEqual(dropped, [])
        self.assertEqual(
            clips, [Clip(1, 0.0, 0.1, 0.0, 0.0, (cs_clips.SHORT_FLAG,), None)]
        )


if __name__ == "__main__":
    unittest.main()
