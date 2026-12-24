"""What the CLI suites share: running main() captured, and an area whose analyze is faked.

`AnalyzeCliCase` holds no tests; it is the base the analyze and split suites build on.
"""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import _plan_fixtures  # noqa: E402 - same bootstrap
import camsplit  # noqa: E402 - same bootstrap
import cs_analyze  # noqa: E402 - same bootstrap
import cs_area  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_progress  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap

#: Every program analyze looks up, each faked on PATH by AnalyzeCliCase.
TOOLS = ("ffmpeg", "ffprobe", "tesseract")


def run_main(argv: list[str]) -> tuple[int, str, str]:
    """Run camsplit.main(argv) isolated from the host fstab; return code, stdout, stderr."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(cs_scratch, "LIVE_FSTAB", None),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = camsplit.main(argv)
    return code, out.getvalue(), err.getvalue()


class AnalyzeCliCase(_fakes.FakeToolsCase):
    """An area with two tapes under inputs/, every tool faked, analyze_tape replaced."""

    def setUp(self) -> None:
        super().setUp()
        for tool in TOOLS:
            self._fake(tool, "pass\n")
        inputs = self.tmp / "area" / "inputs"
        inputs.mkdir(parents=True)
        # Resolved, as cs_area.work_root resolves it: a temp folder may sit behind a link.
        self.work = self.tmp.resolve() / "area" / "work"
        self.a, self.b = inputs / "a.mp4", inputs / "b.mp4"
        for tape in (self.a, self.b):
            tape.write_bytes(b"tape")
        self.failing: set[Path] = set()
        self.calls: list[tuple[Path, Path, cs_analyze.AnalyzeSettings]] = []
        self.announces: list[cs_progress.Announce] = []
        self.enterContext(
            mock.patch.object(cs_analyze, "analyze_tape", self._fake_analyze)
        )

    def _fake_analyze(
        self,
        tape: Path,
        work: Path,
        settings: cs_analyze.AnalyzeSettings,
        _stages: cs_analyze.Stages,
        *,
        tool_version: str,
        progress: cs_progress.Announce = cs_progress.silent,
        slug: str | None = None,
    ) -> Path:
        """Write the two-clip sample plan into a new run dir, or fail a chosen tape.

        A passing tape announces analyze's seven steps, as the real one does.
        """
        self.calls.append((tape, work, settings))
        self.announces.append(progress)
        self.assertEqual(tool_version, camsplit.__version__)
        if tape in self.failing:
            raise InputError("no video stream")
        for _ in range(cs_progress.SPLIT_STEPS - 1):
            progress()
        tape_slug = cs_area.slug(tape.stem) if slug is None else slug
        run = cs_area.new_run_dir(work / tape_slug)
        cs_plan.save_plan(run / "plan.json", _plan_fixtures.sample_plan())
        return run
