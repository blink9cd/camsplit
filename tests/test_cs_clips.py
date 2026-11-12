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
                Clip(1, 0.1, 5.0, 0.1, 0.0, (), None),
                Clip(2, 5.0, 6.5, 0.0, 0.0, (cs_clips.SHORT_FLAG,), None),
            ],
        )
        self.assertEqual(
            dropped, [Dropped(6.5, 7.0, "0.5 s long, under --min-clip 1 s")]
        )


if __name__ == "__main__":
    unittest.main()
