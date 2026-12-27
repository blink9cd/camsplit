"""Tests for analyze's and split's step announcements, the source of `--progress-lines`.

`analyze_tape` announces seven steps, the stamp's clock among them even when no stamp
was found, and split's tape step announces the cut as the eighth. The stages are
test_cs_analyze's fakes; the cut is replaced, so no program runs.
"""

from __future__ import annotations

import dataclasses
import io
import sys
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_analyze  # noqa: E402 - import follows the sys.path bootstrap above
import cs_commands  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_progress  # noqa: E402 - same bootstrap
from cs_types import FrameFeatures  # noqa: E402 - same bootstrap
from test_cs_analyze import (  # noqa: E402 - same bootstrap
    SETTINGS,
    VERSION,
    AnalyzeCase,
    FakeStages,
    fake_features,
)

#: The order of analyze's stages and announcements with a stamp found: each step is
#: announced just before its stage, the plan's step between the clock and the report.
WITH_STAMP = [
    "probe", "step", "audio", "step", "features", "step", "cuts", "step", "locate",
    "step", "clock", "step", "step", "report",
]  # fmt: skip


class ProgressCase(AnalyzeCase):
    """analyze_tape over the fakes, every stage and announcement noted in one list."""

    def stages(self, fakes: FakeStages) -> cs_analyze.Stages:
        """The fakes' stages, the feature stream noted when it is asked for."""

        def features(tape: Path, duration: float) -> Iterator[FrameFeatures]:
            fakes.calls.append(("features", (tape, duration)))
            return fake_features(tape, duration)

        return dataclasses.replace(fakes.stages(), features=features)

    def announce_into(self, fakes: FakeStages) -> cs_progress.Announce:
        """An announce noting each step, and whether a plan was saved yet."""

        def announce() -> None:
            saved = any(self.work.rglob(cs_analyze.PLAN_NAME))
            fakes.calls.append(("step", (saved,)))

        return announce

    def run_with_progress(self, fakes: FakeStages) -> Path:
        """Run analyze_tape on the case's tape, announcing into `fakes`' calls."""
        return cs_analyze.analyze_tape(
            self.tape, self.work, SETTINGS, self.stages(fakes),
            tool_version=VERSION, progress=self.announce_into(fakes),
        )  # fmt: skip


class AnalyzeProgressTests(ProgressCase):
    def test_each_step_is_announced_just_before_its_stage(self) -> None:
        fakes = FakeStages()
        self.run_with_progress(fakes)
        self.assertEqual([name for name, _ in fakes.calls], WITH_STAMP)

    def test_the_plans_step_is_announced_before_the_plan_is_saved(self) -> None:
        fakes = FakeStages()
        self.run_with_progress(fakes)
        saved = [args[0] for name, args in fakes.calls if name == "step"]
        self.assertEqual(saved, [False] * 6 + [True])

    def test_no_stamp_still_announces_the_clocks_step(self) -> None:
        fakes = FakeStages(box=None)
        self.run_with_progress(fakes)
        names = [name for name, _ in fakes.calls]
        self.assertEqual(names, [n for n in WITH_STAMP if n != "clock"])
        self.assertEqual(names.count("step"), cs_progress.SPLIT_STEPS - 1)

    def test_without_progress_nothing_is_printed(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            self.analyze(FakeStages())
        self.assertEqual(out.getvalue(), "")


class SplitStepTests(ProgressCase):
    """split's step for one tape: analyze, then the cut, announced as step eight."""

    def split_one(self, fakes: FakeStages) -> list[str]:
        """Run the split step on the case's tape; return every line, the cut's noted."""
        lines: list[str] = []

        def cut(
            _tape: Path,
            plan: Path,
            _enc: cs_cut.EncodeSettings,
            *,
            on_clip: cs_progress.OnClip | None = None,
        ) -> Path:
            lines.append("cut")
            return plan.parent / "clips"

        def counter() -> cs_progress.Announce:
            return cs_progress.step_counter(
                "tape", "step", cs_progress.SPLIT_STEPS, lines.append
            )

        with mock.patch.object(cs_cut, "cut_tape", cut):
            cs_commands._split_one(
                self.tape, self.work, SETTINGS, self.stages(fakes),
                tool_version=VERSION, enc=cs_cut.EncodeSettings(), progress=counter,
                clean=False,
            )  # fmt: skip
        return lines

    def test_a_tape_with_no_stamp_still_prints_all_eight_then_cuts(self) -> None:
        lines = self.split_one(FakeStages(box=None))
        self.assertEqual(lines, [f"tape: step {n} of 8" for n in range(1, 9)] + ["cut"])

    def test_a_tape_with_a_stamp_prints_the_same_eight(self) -> None:
        lines = self.split_one(FakeStages())
        self.assertEqual(lines[:-1], [f"tape: step {n} of 8" for n in range(1, 9)])
