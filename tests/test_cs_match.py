"""Tests for cs_match: the gap between two spans, and nearest-first one-to-one pairing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

import cs_match  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import Boundary  # noqa: E402 - same bootstrap


def _boundary(start: float, end: float) -> Boundary:
    """A plan boundary over [start, end]."""
    return Boundary(start, end, "cut", "high", "")


class SpanGapTests(unittest.TestCase):
    def test_overlapping_spans_have_no_gap(self) -> None:
        self.assertEqual(cs_match.span_gap((1.0, 3.0), (2.0, 5.0)), 0.0)

    def test_the_gap_is_measured_either_way_round(self) -> None:
        self.assertEqual(cs_match.span_gap((1.0, 2.0), (4.5, 5.0)), 2.5)
        self.assertEqual(cs_match.span_gap((4.5, 5.0), (1.0, 2.0)), 2.5)


class PairNearestTests(unittest.TestCase):
    def test_each_span_maps_to_the_boundary_it_paired_with(self) -> None:
        spans = [(10.0, 10.0), (20.0, 21.0)]
        boundaries = [_boundary(20.5, 20.5), _boundary(10.4, 10.4)]
        self.assertEqual(cs_match.pair_nearest(spans, boundaries, 1.0), {0: 1, 1: 0})

    def test_a_pair_past_the_tolerance_is_not_taken(self) -> None:
        got = cs_match.pair_nearest([(10.0, 10.0)], [_boundary(11.5, 11.5)], 1.0)
        self.assertEqual(got, {})

    def test_the_nearer_boundary_wins_a_contested_span(self) -> None:
        boundaries = [_boundary(10.8, 10.8), _boundary(10.1, 10.1)]
        got = cs_match.pair_nearest([(10.0, 10.0)], boundaries, 1.0)
        self.assertEqual(got, {0: 1})


if __name__ == "__main__":
    unittest.main()
