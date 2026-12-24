"""Tests for ephemeral local clock scratch in cs_analyze."""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_analyze  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import ClockReading, ProbeFacts, StampBox  # noqa: E402 - same bootstrap
from test_cs_analyze import (  # noqa: E402 - shared analyze fixtures
    SETTINGS,
    VERSION,
    AnalyzeCase,
    FakeStages,
)


class EphemeralClockScratchTests(AnalyzeCase):
    def test_ephemeral_scratch_copies_clock_log_and_drops_raw_crops(self) -> None:
        fakes = FakeStages()
        seen_scratch: list[Path] = []

        def clock_writing_log(
            tape: Path, facts: ProbeFacts, box: StampBox, scratch: Path
        ) -> tuple[ClockReading, ...]:
            seen_scratch.append(scratch)
            (scratch / "clock.log").write_text(
                "crops: 1\n", encoding="utf-8", newline="\n"
            )
            (scratch / "line_000001.pgm").write_bytes(b"P5")
            return tuple(fakes.clock(tape, facts, box, scratch))

        stages = replace(fakes.stages(), clock=clock_writing_log)
        run = cs_analyze.analyze_tape(
            self.tape, self.work, SETTINGS, stages, tool_version=VERSION
        )
        self.assertEqual(len(seen_scratch), 1)
        self.assertFalse(seen_scratch[0].exists())
        kept_dir = run / ".scratch" / "clock"
        self.assertEqual(
            (kept_dir / "clock.log").read_text(encoding="utf-8"), "crops: 1\n"
        )
        self.assertFalse((kept_dir / "line_000001.pgm").exists())


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
