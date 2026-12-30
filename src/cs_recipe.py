"""Parse `camsplit synth --recipe`: a JSON list of segment objects, into Segments.

cs_synth renders a recipe; every entry is validated here first, and anything malformed is
a UsageError.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Final, cast, get_args

from cs_errors import InputError, UsageError
from cs_json_check import JsonCheck
from cs_synth import JUNK_KINDS, Segment, SegmentKind

_RECIPE_CHECK: Final = JsonCheck("--recipe", "--recipe", "--recipe field ")

_SEGMENT_KEYS = frozenset({"kind", "seconds", "epoch", "pattern"})
#: The longest recipe, and so the longest segment, synth renders: 24 hours, past any
#: tape, and a bound on the frames and audio one run renders.
MAX_RECIPE_S = 24 * 60 * 60


# fuzz-target
def parse_recipe(text: str) -> tuple[Segment, ...]:
    """Parse a JSON list of segment objects into Segments; raise UsageError if invalid."""
    try:
        doc = json.loads(
            text,
            object_pairs_hook=_RECIPE_CHECK._refuse_duplicates,
            parse_constant=_RECIPE_CHECK._refuse_constant,
        )
    except (ValueError, RecursionError, InputError) as exc:
        raise UsageError(f"--recipe is not valid JSON: {exc}") from exc
    if not isinstance(doc, list) or not doc:
        raise UsageError("--recipe must be a non-empty JSON list of segments")
    recipe = tuple(_parse_segment(n, item) for n, item in enumerate(doc, start=1))
    total = sum(seg.seconds for seg in recipe)
    if total > MAX_RECIPE_S:
        raise UsageError(
            f"--recipe totals {total:g} s, over the cap of {MAX_RECIPE_S} s"
        )
    return recipe


def _parse_segment(n: int, item: object) -> Segment:
    """Validate one recipe entry, numbered `n` from 1 for the error message."""
    if not isinstance(item, dict):
        raise UsageError(f"recipe segment {n} is not an object")
    unknown = set(item) - _SEGMENT_KEYS
    if unknown:
        raise UsageError(f"recipe segment {n} has unknown keys {sorted(unknown)}")
    kind = item.get("kind")
    if kind not in get_args(SegmentKind):
        raise UsageError(f"recipe segment {n} has unknown kind {kind!r}")
    seconds = item.get("seconds")
    # bool is an int subclass, and json.loads accepts NaN and Infinity; refuse all three.
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, int | float)
        or not math.isfinite(seconds)
        or seconds <= 0
    ):
        raise UsageError(f"recipe segment {n} needs positive finite seconds")
    if seconds > MAX_RECIPE_S:
        raise UsageError(
            f"recipe segment {n} is {seconds:g} s, over the cap of {MAX_RECIPE_S} s"
        )
    pattern = item.get("pattern", 0)
    if isinstance(pattern, bool) or not isinstance(pattern, int) or pattern < 0:
        raise UsageError(f"recipe segment {n} needs a non-negative integer pattern")
    known = cast(SegmentKind, kind)  # checked against SegmentKind's values above
    return Segment(
        known, float(seconds), _parse_epoch(n, known, item.get("epoch")), pattern
    )


def _parse_epoch(n: int, kind: str, raw: object) -> datetime | None:
    """A rec segment's ISO 8601 epoch; junk segments must have none."""
    if kind in JUNK_KINDS:
        if raw is not None:
            raise UsageError(f"recipe segment {n} is {kind} and takes no epoch")
        return None
    if not isinstance(raw, str):
        raise UsageError(f"recipe segment {n} is rec and needs an ISO 8601 epoch")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise UsageError(f"recipe segment {n} has a bad epoch: {exc}") from exc
    if parsed.tzinfo is not None:
        raise UsageError(
            f"recipe segment {n} epoch must be naive (no timezone offset): {raw!r}"
        )
    return parsed
