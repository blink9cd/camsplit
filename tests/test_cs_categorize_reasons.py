"""No failed clip's reason in categorize names a folder of the machine.

A failed program's message starts with its absolute path, and its stderr names the
files it read, which sit under the home folder, the temporary folder, or the clips and
models folders. Each record ships beside its clip, so these suites run categorize with
the real title, caption, and transcript reads over a fake ffmpeg that fails naming a
file under the home folder, and check that no record holds the home folder, the fake's
own folder, or any other folder the run was given. A clip whose copy, link, folder, or
text record fails has its reason checked too, in its record, `categorize.json`, and its
printed line.
"""

from __future__ import annotations

import errno
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize_cli  # noqa: E402 - same bootstrap
import cs_categorize_place  # noqa: E402 - same bootstrap
import cs_names  # noqa: E402 - same bootstrap
import cs_scene  # noqa: E402 - same bootstrap
import cs_titles  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from _categorize_run import (  # noqa: E402 - same bootstrap
    DATED,
    FakeReads,
    OrchestratorCase,
)
from cs_categorize import RECORD_NAME, Outcome, Seams  # noqa: E402 - same bootstrap

#: The file under the home folder the fake ffmpeg names, relative to that folder.
HOME_FILE = Path("tapes", "inputs", "family.mp4")
#: What the fake ffmpeg prints after the file's path, and then exits 1.
PROBLEM = ": Invalid data found when processing input"


def _skip_a_root_home(case: unittest.TestCase) -> None:
    """Skip `case` when the home folder is the root, which hide_folders leaves alone."""
    home = Path.home()
    if home.parent == home:  # pragma: no cover - only a root home folder skips
        case.skipTest("the home folder is the root, which names nothing to hide")


class RealReads(FakeReads):
    """The real title, caption, and transcript reads, over the fake scene service."""

    def seams(self) -> Seams:
        return Seams(
            read_titles=cs_titles.read_titles, transcribe=cs_transcribe.transcribe,
            describe=cs_scene.describe, open_scene=self.open_scene,
        )  # fmt: skip


class SidecarReasonTests(OrchestratorCase):
    def setUp(self) -> None:
        super().setUp()
        _skip_a_root_home(self)
        self.reads = RealReads()
        named = Path.home() / HOME_FILE
        self._fake(
            "ffmpeg",
            f"import sys\nsys.stderr.write({str(named)!r} + {PROBLEM!r} + '\\n')\n"
            "sys.exit(1)\n",
        )

    def _records(self) -> list[str]:
        """Every text record the run wrote, in path order."""
        outcome = self.run_on()
        paths = sorted(outcome.run_dir.rglob("*.txt"))
        self.assertTrue(paths)
        return [path.read_text(encoding="utf-8") for path in paths]

    def test_no_record_names_the_home_folder_or_a_folder_of_the_run(self) -> None:
        hidden = (Path.home(), self.bin, self.tmp, self.models, self.tape.clips)
        for text in self._records():
            for folder in hidden:
                self.assertNotIn(str(folder), text)

    def test_each_failed_read_keeps_the_program_s_name_and_the_problem(self) -> None:
        program = Path(shutil.which("ffmpeg") or "ffmpeg").name
        shown = f"({program} exited 1: {HOME_FILE}{PROBLEM})"
        for text in self._records():
            self.assertIn(f"Title text:  not read {shown}", text)
            self.assertIn(f"Scene:       not made {shown}", text)
            self.assertIn(f"Transcript:  not made {shown}", text)


class ClipFailureReasonTests(OrchestratorCase):
    """A clip that fails to be placed names its files relative to its folders.

    The home and temporary folders are moved off the area, so only the clip's own
    folders, the clips folder and the run folder, can be what hides its paths.
    """

    def setUp(self) -> None:
        super().setUp()
        elsewhere = (self.tmp / "temp", self.tmp / "home")
        self.enterContext(
            mock.patch.object(cs_names, "machine_folders", return_value=elsewhere)
        )

    def assert_no_folder_named(self, outcome: Outcome) -> str:
        """The first clip failed, naming no folder of the area; return its reason.

        The record's inputs name the area's files in full, as they should, so only
        each clip's reason in it is checked.
        """
        first = outcome.records[0]
        assert first.reason is not None
        doc = json.loads((outcome.run_dir / RECORD_NAME).read_text(encoding="utf-8"))
        written = [str(row["reason"]) for row in doc["clips"]]
        shown = (first.reason, *written, cs_categorize_cli.clip_line(first))
        for folder in {self.tmp, self.tmp.resolve()}:
            for text in shown:
                self.assertNotIn(str(folder), text)
        self.assertEqual(written[0], first.reason)
        return first.reason

    def test_a_failed_copy_names_the_clip_by_its_name(self) -> None:
        source = self.tape.clips / "family_clip01.mp4"

        def broken(_src: Any, _dst: Any) -> None:
            raise OSError(errno.EIO, "Input/output error", str(source))

        with mock.patch.object(cs_categorize_place.shutil, "copyfileobj", broken):
            reason = self.assert_no_folder_named(self.run_on())
        self.assertEqual(reason, "[Errno 5] Input/output error: 'family_clip01.mp4'")

    def test_a_refused_link_names_both_files_within_their_folders(self) -> None:
        exdev = OSError(errno.EXDEV, "Cross-device link")
        with mock.patch.object(cs_categorize_place.os, "link", side_effect=exdev):
            outcome = self.run_on(settings=self.settings(link=True))
        reason = self.assert_no_folder_named(outcome)
        self.assertTrue(
            reason.startswith(f"cannot link {Path(DATED)} to family_clip01.mp4")
        )

    def test_a_folder_that_cannot_be_made_is_named_within_the_run(self) -> None:
        real = cs_area.new_run_dir

        def run_dir_with_a_file(folder: Path) -> Path:
            made = real(folder)
            (made / "by_year").write_bytes(b"not a folder")
            return made

        with mock.patch.object(cs_area, "new_run_dir", run_dir_with_a_file):
            reason = self.assert_no_folder_named(self.run_on())
        expected = "'by_year'" if sys.platform == "win32" else "'by_year/1997'"
        self.assertIn(expected, reason)

    def test_a_taken_text_name_is_named_within_the_run(self) -> None:
        text = DATED.with_suffix(".txt")
        self.reads.on_title = [self.categorized() / "run-01" / text]
        reason = self.assert_no_folder_named(self.run_on())
        self.assertTrue(reason.startswith(f"{Path(text)} is taken"))


class HideMachineTests(unittest.TestCase):
    def test_the_home_and_temporary_folders_and_any_given_are_cut(self) -> None:
        _skip_a_root_home(self)
        temp, home = Path(tempfile.gettempdir()), Path.home()
        given = home / "area" / "clips"
        text = f"{temp / 'a.png'} {home / 'b.bin'} {given / 'c.mp4'}"
        self.assertEqual(cs_names.machine_folders(), (temp, home))
        self.assertEqual(cs_names.hide_machine(text, (given,)), "a.png b.bin c.mp4")


if __name__ == "__main__":
    unittest.main()
