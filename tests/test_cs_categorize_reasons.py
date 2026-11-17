"""No failed read's reason in a categorize text record names a folder of the machine.

A failed program's message starts with its absolute path, and its stderr names the
files it read, which sit under the home folder, the temporary folder, or the clips and
models folders. Each record ships beside its clip, so these suites run categorize with
the real title and transcript reads over a fake ffmpeg that fails naming a file under
the home folder, and check that no record holds the home folder, the fake's own folder,
or any other folder the run was given.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_names  # noqa: E402 - import follows the sys.path bootstrap above
import cs_titles  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from _categorize_run import FakeReads, OrchestratorCase  # noqa: E402 - same bootstrap
from cs_categorize import Seams  # noqa: E402 - same bootstrap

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
    """The real title and transcript reads, which run the case's fake programs."""

    def seams(self) -> Seams:
        return Seams(
            read_titles=cs_titles.read_titles, transcribe=cs_transcribe.transcribe
        )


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
        shown = f"(ffmpeg exited 1: {HOME_FILE}{PROBLEM})"
        for text in self._records():
            self.assertIn(f"Title text:  not read {shown}", text)
            self.assertIn(f"Transcript:  not made {shown}", text)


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
