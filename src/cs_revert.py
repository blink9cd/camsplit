"""Drop a stamp change that changes back within a window: a misread, not a recording.

On real tapes most false `date` and `clock` boundaries are misread stamps that return to
the earlier value: a digit misread for some seconds, then read right again. A real camera
stop never returns to the earlier stamp within a minute without a cut or a gap between.
So two consecutive changes, the second returning to the value before the first, are
dropped together when they fit in the window and no blocker lies between them.

The window is measured from the last reading before the first change to the first
reading after the second, the longest the misread could have lasted, so a run of
unreadable frames around it counts against it rather than for it. Pairs are matched like
brackets: once an inner pair drops, the changes either side of it are consecutive, so an
alternating chain drops in pairs (an odd one left over stays) and a nested one drops
whole. Pure: no IO.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

import cs_days
from cs_ticks import Pair

Span = tuple[float, float]
#: One change between two readings, and the reason its boundary would carry.
Change = tuple[Pair, str]


def reverted_reason(reason: str, window: float) -> str:
    """The reason a mark dropped as a reverted stamp is listed under in `rejected`."""
    return f"{reason}, stamp reverted within {window:g} s"


def _blocked(first: Pair, second: Pair, blockers: Sequence[Span]) -> bool:
    """True when a blocker touches the closed span from `first`'s start to `second`'s end."""
    lo, hi = first[0].t, second[1].t
    return any(start <= hi and end >= lo for start, end in blockers)


def split_reverts(
    changes: Iterable[Change],
    returns: Callable[[Pair, Pair], bool],
    blockers: Sequence[Span],
    window: float,
) -> tuple[list[Change], list[Change]]:
    """Split time-ordered changes into those kept and those dropped as reverted stamps.

    `returns(first, second)` says whether the reading after `second` shows the value
    before `first`. A window of 0 or less drops nothing. Both lists keep time order.
    """
    if window <= 0:
        return list(changes), []
    kept: list[Change] = []
    dropped: list[Change] = []
    for change in changes:
        if kept and _reverts(kept[-1][0], change[0], returns, blockers, window):
            dropped += [kept.pop(), change]
        else:
            kept.append(change)
    return kept, sorted(dropped, key=lambda c: c[0][0].t)


def _reverts(
    first: Pair,
    second: Pair,
    returns: Callable[[Pair, Pair], bool],
    blockers: Sequence[Span],
    window: float,
) -> bool:
    """True when `second` undoes `first` within `window` with no blocker between."""
    # Rounded as `cs_decide` rounds every computed time, so a window edge compares equal.
    span = round(second[1].t - first[0].t, cs_days.TIME_DECIMALS)
    return (
        span <= window
        and returns(first, second)
        and not _blocked(first, second, blockers)
    )
