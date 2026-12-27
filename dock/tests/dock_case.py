"""Shared fixture for the dock suites: the path bootstrap, a work area, and a fake camsplit.

Importers put this ``tests/`` folder on ``sys.path`` and import it; it puts the dock's
``src/``, camsplit's ``src/`` and ``tests/``, and the project folder there. `JobCase`
holds no tests: it gives each test a temporary home, a work folder, and a tape, scripts
`fake_camsplit.py` through the environment, and runs the job runner in this process,
capturing what it prints and when it flushes.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypedDict
from unittest import mock

_TESTS = Path(__file__).resolve().parent
#: The dock folder this suite tests, and the project it sits in.
DOCK: Final = _TESTS.parent
PROJECT: Final = DOCK.parent
sys.path[:0] = [
    str(DOCK / "src"),
    str(PROJECT / "src"),
    str(PROJECT),
    str(PROJECT / "tests"),
    str(_TESTS),
]

import cd_job  # noqa: E402 - the dock's src/, inserted above
import cd_route  # noqa: E402 - the dock's src/, inserted above
import cs_plan  # noqa: E402 - camsplit's src/, inserted above
import fake_camsplit  # noqa: E402 - this folder, inserted above
from cs_cut import SPLITS_COLUMNS  # noqa: E402 - camsplit's src/, inserted above
from cs_types import ProbeFacts  # noqa: E402 - camsplit's src/, inserted above

#: The stand-in camsplit.py every job runs.
FAKE_CAMSPLIT: Final = _TESTS / "fake_camsplit.py"
#: The tape's file name, and the slug camsplit files its runs under.
TAPE_NAME: Final = "Family Tape.mp4"
SLUG: Final = "family_tape"
#: The first clip's file name, as cut names it.
CLIP: Final = f"{SLUG}_clip01.mp4"
#: Split's two progress lines.
SPLIT_STEPS: Final = ("tape: step 1 of 2", "tape: step 2 of 2")


class Script(TypedDict, total=False):
    """One command's script for the fake: see fake_camsplit.py for each key."""

    files: dict[str, str]
    stdout: list[str]
    stderr: list[str]
    exit: int
    interrupt: bool
    close_stdout: bool
    sleep: float


@dataclass(frozen=True)
class Outcome:
    """One job's exit code, what it printed to each stream, and its stdout's events."""

    code: int
    out: str
    err: str
    events: list[str]


class Recorder(io.StringIO):
    """A stdout stand-in noting each write and each flush, in order."""

    def __init__(self) -> None:
        """Start with no events."""
        super().__init__()
        self.events: list[str] = []

    def write(self, text: str) -> int:
        """Note the write, then keep the text."""
        self.events.append(f"write {text!r}")
        return super().write(text)

    def flush(self) -> None:
        """Note the flush."""
        self.events.append("flush")
        super().flush()


def entry(
    name: str,
    *,
    ok: bool = True,
    destination: str | None = "by_year/1997/clip.mp4",
    flags: Sequence[str] = (),
    reason: str | None = None,
    day: str | None = "1997-06-14",
    time: str | None = "15:41",
) -> dict[str, object]:
    """One clip's entry in categorize.json, with only the keys the dock reads."""
    return {
        "source": f"/somewhere/clips/{name}",
        "destination": destination,
        "vote": {"day": day, "time": time, "share": 1.0, "voters": 3, "winners": 3},
        "flags": list(flags),
        "ok": ok,
        "reason": reason,
    }


class JobCase(unittest.TestCase):
    """A temporary home, work folder, and tape, with the fake camsplit's log."""

    def setUp(self) -> None:
        """Make the folders and point HOME and the fake's log into them."""
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        inputs = self.root / "inputs"
        inputs.mkdir()
        self.tape = inputs / TAPE_NAME
        self.tape.write_bytes(b"tape")
        (self.root / "home").mkdir()
        self.log = self.root / "calls.jsonl"
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(self.root / "home"),
                    fake_camsplit.LOG_VARIABLE: str(self.log),
                },
            )
        )
        self.split_run = self.work / SLUG / "run-01"
        self.categorize_run = self.work / "categorized" / "run-01"

    def script(self, command: str, script: Script) -> None:
        """Give the fake *script* for *command*, for the rest of the test."""
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {fake_camsplit.script_variable(command): json.dumps(script)},
            )
        )

    def cut(self, *, folder: str = "clips", splits: str = "splits.csv") -> Script:
        """Split's script: a run folder with *folder* and its *splits* file, then OK."""
        clips = self.split_run / folder
        row = ["1", f"{folder}/{CLIP}", "0.000", "10.000", "10.000", "", ""]
        table = ",".join(SPLITS_COLUMNS) + "\n" + ",".join(row) + "\n"
        plan = cs_plan.Plan(
            tape=cs_plan.tape_id(self.tape, ProbeFacts(10.0, 30.0, 640, 480, False)),
            slug=SLUG,
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(),
            clips=(cs_plan.PlanClip(1, 0.0, 10.0, (), None),),
            tool_version="1",
        )
        return {
            "files": {
                str(clips / CLIP): "video",
                str(self.split_run / "plan.json"): json.dumps(
                    cs_plan.plan_to_doc(plan)
                ),
                str(self.split_run / splits): table,
                str(self.split_run / "report.html"): "<p>report</p>",
            },
            "stdout": [*SPLIT_STEPS, f"OK {self.tape} -> {clips} (1 clips)"],
        }

    def categorized(
        self, entries: Sequence[Mapping[str, object]], *, code: int = 0
    ) -> Script:
        """Categorize's script: categorize.json holding *entries*, the total, *code*."""
        passed = sum(1 for item in entries if item["ok"])
        doc = {"schema": 1, "clips": list(entries)}
        total = len(entries)
        files = {str(self.categorize_run / "categorize.json"): json.dumps(doc)}
        if any(
            item.get("ok") is True
            and not (item.get("flags") or [])
            and str(item.get("destination")).startswith("by_year/")
            for item in entries
        ):
            files[str(self.categorize_run / "by_year" / "1997" / "clip.mp4")] = "video"
        return {
            "files": files,
            "stdout": [
                *(f"clips: clip {n} of {total}" for n in range(1, total + 1)),
                f"{total} clips: {passed} passed, {total - passed} failed"
                f" -> {self.categorize_run}",
            ],
            "exit": code,
        }

    def cleaned(self, *, folder: str = "clean") -> Script:
        """Clean's script: a clean folder holding the clip, then its arrow line."""
        out = self.split_run / folder
        return {
            "files": {str(out / CLIP): "cleaned"},
            "stdout": [f"-> {out}"],
        }

    def routed(
        self,
        *split: str,
        categorize: Sequence[str] = (),
        clean: str | None = None,
    ) -> cd_route.Routed:
        """Settings routed with this case's work folder."""
        return cd_route.Routed(self.work, list(split), list(categorize), clean=clean)

    def job(self, routed: cd_route.Routed | None = None) -> Outcome:
        """Run the job on the tape under the gate interpreter; capture its streams."""
        out, err = Recorder(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cd_job.run_job(
                self.tape, routed or self.routed(), FAKE_CAMSPLIT, sys.executable
            )
        return Outcome(code, out.getvalue(), err.getvalue(), out.events)

    def calls(self) -> list[list[str]]:
        """Each argv the fake was run with, in order."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]
