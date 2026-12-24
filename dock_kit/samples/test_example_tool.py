"""The sample's stand-in tool: its counts line, in-process and through its CLI."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import example_tool  # noqa: E402 - beside this file


class ExampleToolTest(unittest.TestCase):
    """Visible files are written, visible folders skipped, hidden entries ignored."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        for name in ("one.txt", "two.txt", ".hidden"):
            (self.folder / name).write_bytes(b"x")
        (self.folder / "Extras").mkdir()

    def test_count_line(self) -> None:
        self.assertEqual(
            example_tool.count_line(self.folder), "written 2 · skipped 1 · errors 0"
        )

    def test_main_prints_the_line(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = example_tool.main(["--path", str(self.folder)])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), "written 2 · skipped 1 · errors 0\n")


class ProgressAndUndoTest(ExampleToolTest):
    """--progress prints a step per entry and writes a record; --undo removes the newest."""

    def run_tool(self, *argv: str) -> list[str]:
        """Run main with *argv* on the folder; its stdout lines, exit 0 checked."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(example_tool.main(["--path", str(self.folder), *argv]), 0)
        return out.getvalue().splitlines()

    def test_progress_prints_steps_and_writes_a_record(self) -> None:
        lines = self.run_tool("--progress")
        # The record line comes first, so a watcher knows the record while steps arrive.
        record_line = lines[0]
        self.assertRegex(record_line, r"^record: \.example/run-[0-9]+/$")
        self.assertEqual(lines[1:4], ["step 1 of 3", "step 2 of 3", "step 3 of 3"])
        self.assertEqual(lines[-1], "written 2 · skipped 1 · errors 0")
        folder = record_line.removeprefix("record: ")
        record = json.loads((self.folder / folder / "record.json").read_text("utf-8"))
        self.assertEqual(record["schema"], 1)
        self.assertEqual(
            [(each["name"], each["after"]["status"]) for each in record["entries"]],
            [("Extras", "skipped"), ("one.txt", "written"), ("two.txt", "written")],
        )

    def test_undo_removes_the_newest_record_only(self) -> None:
        runs = self.folder / ".example"
        (runs / "run-1").mkdir(parents=True)
        (runs / "run-2").mkdir()
        (runs / "run-2" / "record.json").write_text(
            "{}", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.run_tool("--undo"), ["undone 1"])
        self.assertEqual(sorted(path.name for path in runs.iterdir()), ["run-1"])

    def test_undo_with_nothing_to_undo(self) -> None:
        self.assertEqual(self.run_tool("--undo"), ["undone 0"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
