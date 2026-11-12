"""Tests for cs_evaluate.score: one-to-one pairing, recall, and extras inside the hand span."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

import cs_evaluate  # noqa: E402 - import follows the sys.path bootstrap above
from cs_evaluate import Score  # noqa: E402 - same bootstrap
from cs_types import Boundary  # noqa: E402 - same bootstrap


def _boundary(start: float, end: float) -> Boundary:
    """A plan boundary over [start, end]."""
    return Boundary(start, end, "cut", "high", "")


class ScoreTests(unittest.TestCase):
    def test_a_boundary_within_the_widened_gap_matches(self) -> None:
        got = cs_evaluate.score([(10.0, 12.0)], [_boundary(12.9, 12.9)], 1.0)
        self.assertEqual(got, Score(1.0, (0,), (), 0, 0))

    def test_the_tolerance_edge_matches_and_past_it_does_not(self) -> None:
        self.assertEqual(
            cs_evaluate.score([(10.0, 10.0)], [_boundary(9.0, 9.0)], 1.0).matched, (0,)
        )
        got = cs_evaluate.score([(10.0, 10.0)], [_boundary(8.0, 8.9)], 1.0)
        self.assertEqual(got, Score(0.0, (), (0,), 1, 1))

    def test_a_long_boundary_overlapping_the_window_matches(self) -> None:
        got = cs_evaluate.score([(10.0, 10.0)], [_boundary(5.0, 20.0)], 0.0)
        self.assertEqual(got.matched, (0,))

    def test_recall_counts_matched_over_reference_and_extras_are_counted(self) -> None:
        reference = [(10.0, 12.0), (20.0, 20.0), (30.0, 30.0)]
        boundaries = [_boundary(7.5, 7.5), _boundary(11.0, 13.0), _boundary(30.2, 30.2)]
        got = cs_evaluate.score(reference, boundaries, 0.5)
        self.assertEqual(got, Score(2 / 3, (0, 2), (1,), 1, 1))

    def test_one_boundary_between_two_cuts_matches_only_one(self) -> None:
        # One-to-one: the boundary is near both cuts, but it is one boundary.
        got = cs_evaluate.score(
            [(10.0, 10.0), (11.5, 11.5)], [_boundary(10.7, 10.7)], 1.0
        )
        self.assertEqual(got, Score(0.5, (0,), (1,), 0, 0))

    def test_the_nearest_pairs_are_taken_first(self) -> None:
        reference = [(10.0, 10.0), (11.0, 11.0)]
        boundaries = [_boundary(10.4, 10.4), _boundary(10.9, 10.9)]
        got = cs_evaluate.score(reference, boundaries, 1.0)
        self.assertEqual(got, Score(1.0, (0, 1), (), 0, 0))

    def test_a_boundary_near_only_a_taken_cut_is_extra(self) -> None:
        got = cs_evaluate.score(
            [(10.0, 10.0)], [_boundary(10.0, 10.0), _boundary(10.5, 10.5)], 1.0
        )
        self.assertEqual(got, Score(1.0, (0,), (), 1, 1))

    def test_no_reference_cuts_is_full_recall(self) -> None:
        got = cs_evaluate.score([], [_boundary(1.0, 1.0)], 1.0)
        self.assertEqual(got, Score(1.0, (), (), 1, 1))

    def test_extras_inside_the_span_are_counted_apart(self) -> None:
        # The span's edges count as inside: 20.0 touches it, 5.0 and 30.0 lie outside.
        boundaries = [_boundary(t, t) for t in (5.0, 10.0, 15.0, 20.0, 30.0)]
        got = cs_evaluate.score([(10.0, 10.0)], boundaries, 1.0, span=(8.0, 20.0))
        self.assertEqual(got, Score(1.0, (0,), (), 4, 2))

    def test_no_span_counts_every_extra_as_inside(self) -> None:
        got = cs_evaluate.score([], [_boundary(1.0, 1.0)], 1.0)
        self.assertEqual(got.extra_inside, 1)


if __name__ == "__main__":
    unittest.main()
