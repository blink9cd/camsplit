"""Pair plan boundaries with reference spans one-to-one, nearest pair first.

`evaluate` scores a plan against two kinds of reference: the cuts between the
hand clips (cs_evaluate) and the entries of a reviewed boundary list (cs_truth). Both
pair by the one rule here, so a boundary that matches a hand cut would match an entry
of the same span.
"""

from __future__ import annotations

from collections.abc import Sequence

from cs_types import Boundary


def span_gap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """The distance between the spans `a` and `b`; 0 when they overlap."""
    return max(0.0, b[0] - a[1], a[0] - b[1])


def pair_nearest(
    spans: Sequence[tuple[float, float]],
    boundaries: Sequence[Boundary],
    tolerance: float,
) -> dict[int, int]:
    """Each paired span's index mapped to the index of the boundary it paired with.

    A boundary may pair with a span it overlaps once the span is widened by `tolerance`
    on each side. Pairs are taken in order of the gap between the two, the earlier
    span and then the earlier boundary on a tie, so each span takes at most one
    boundary and each boundary at most one span.
    """
    candidates = sorted(
        (span_gap(span, (b.start, b.end)), i, j)
        for i, span in enumerate(spans)
        for j, b in enumerate(boundaries)
    )
    paired: dict[int, int] = {}
    taken: set[int] = set()
    for gap, i, j in candidates:
        if gap <= tolerance and i not in paired and j not in taken:
            paired[i] = j
            taken.add(j)
    return paired
