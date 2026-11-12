"""The sample plan the cs_plan suites share, and a case with its own scratch folder."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_plan  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import (  # noqa: E402 - same bootstrap
    Boundary,
    Clip,
    Decision,
    Dropped,
    ProbeFacts,
    Rejected,
)

FACTS = ProbeFacts(duration=30.0, fps=25.0, width=720, height=576, has_audio=True)
HEX = "ab" * 32


def _clip(index: int, start: float, end: float, stamp: datetime | None) -> Clip:
    """A clip with a small head trim and one flag, so every field is exercised."""
    return Clip(index, start, end, 0.25, 0.5, ("short",), stamp)


def decision() -> Decision:
    """Two clips split by one gap, one rejected candidate, and one dropped span, on a 30 s tape."""
    return Decision(
        boundaries=(Boundary(10.0, 11.5, "gap", "high", "snow run"),),
        rejected=(Rejected(20.0, "clock continuous"),),
        clips=(
            _clip(1, 0.0, 10.0, datetime(1997, 6, 14, 15, 41, 7)),
            _clip(2, 11.5, 30.0, None),
        ),
        dropped=(Dropped(10.2, 10.6, "0.4 s long, under --min-clip 1 s"),),
    )


def sample_plan() -> cs_plan.Plan:
    """A plan built from the two-clip decision."""
    tape = cs_plan.TapeId("tape.mp4", 1234, 30.0, HEX)
    return cs_plan.build_plan(
        tape, "family", (40, 400, 220, 60), decision(), {"decide": {"a": 1}}, "0.1.0"
    )


def sample_doc() -> dict[str, Any]:
    """The sample plan's JSON document, as a hand-editor sees it."""
    doc: dict[str, Any] = json.loads(json.dumps(cs_plan.plan_to_doc(sample_plan())))
    return doc


class TempCase(unittest.TestCase):
    """A case with its own scratch folder and a plan path inside it."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "plan.json"
