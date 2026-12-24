"""A clip in a folder of any name fails naming no folder: its reasons spell names raw.

str(OSError) shows a file name as its repr, so a folder named with a no-break space, a
zero-width space, a backslash, or both kinds of quote reads escaped, and no longer
matches the folder hide_folders is given to cut. Each reason categorize builds from an
OSError is read through cs_names.error_text instead, and each scratch read hides the
clip's folder and the run folder as well as the machine's. The home and temporary
folders are moved off the area, as in test_cs_categorize_reasons, so only the clip's
own folders can be what hides its paths.
"""

from __future__ import annotations

import errno
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize_place  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_names  # noqa: E402 - same bootstrap
from _categorize_run import DATED, OrchestratorCase  # noqa: E402 - same bootstrap
from cs_categorize_types import Transcript  # noqa: E402 - same bootstrap

#: Folder names str(OSError) escapes: NBSP, U+200B, a backslash, both quote kinds.
#: Windows forbids `\` and `"` in folder names, so use its legal subset there.
ODD_FOLDERS = (
    (f"clips{chr(0xA0)}x", f"clips{chr(0x200B)}x", "clips'x")
    if sys.platform == "win32"
    else (f"clips{chr(0xA0)}x", f"clips{chr(0x200B)}x", "clips\\x", "clips'\"x")
)
EIO = (errno.EIO, "Input/output error")


class OddFolderCase(OrchestratorCase):
    def setUp(self) -> None:
        super().setUp()
        elsewhere = (self.tmp / "temp", self.tmp / "home")
        self.enterContext(
            mock.patch.object(cs_names, "machine_folders", return_value=elsewhere)
        )

    def odd_tape(self, i: int, folder: str) -> tuple[Path, Path]:
        """A tape whose clips sit in `folder`; its clips folder and its first clip."""
        slug = f"odd{i}"
        tape = self.add_tape(slug, fx.READINGS, folder=folder)
        return tape.clips, tape.clips / cs_cut.clip_name(slug, 1)


class PlacedClipTests(OddFolderCase):
    def test_a_failed_copy_names_the_clip_by_its_name(self) -> None:
        for i, folder in enumerate(ODD_FOLDERS):
            with self.subTest(folder=folder):
                clips, source = self.odd_tape(i, folder)

                def broken(_src: Any, _dst: Any, source: Path = source) -> None:
                    raise OSError(*EIO, str(source))

                with mock.patch.object(
                    cs_categorize_place.shutil, "copyfileobj", broken
                ):
                    outcome = self.run_on(clips)
                self.assertEqual(
                    outcome.records[0].reason,
                    f"[Errno 5] Input/output error: '{source.name}'",
                )


class ScratchReadTests(OddFolderCase):
    def test_a_read_naming_the_clip_names_it_by_its_name(self) -> None:
        for i, folder in enumerate(ODD_FOLDERS):
            with self.subTest(folder=folder):
                clips, source = self.odd_tape(i, folder)

                def broken(clip: Path, **_kw: Any) -> Transcript:
                    raise OSError(*EIO, str(clip))

                self.reads.transcribe = broken  # type: ignore[method-assign]
                transcript = self.run_on(clips).records[0].transcript
                assert transcript is not None
                self.assertEqual(
                    transcript.detail, f"[Errno 5] Input/output error: '{source.name}'"
                )

    def test_a_read_naming_the_copy_names_it_within_the_run(self) -> None:
        clips, _source = self.odd_tape(0, ODD_FOLDERS[0])
        copy = self.categorized() / "run-01" / DATED

        def broken(*_args: Any, **_kw: Any) -> Transcript:
            raise OSError(*EIO, str(copy))

        self.reads.transcribe = broken  # type: ignore[method-assign]
        transcript = self.run_on(clips).records[0].transcript
        assert transcript is not None
        self.assertEqual(
            transcript.detail, f"[Errno 5] Input/output error: '{Path(DATED)}'"
        )

    def test_a_scratch_not_made_names_the_file_by_its_name(self) -> None:
        clips, source = self.odd_tape(3, ODD_FOLDERS[-1])
        fail = OSError(errno.ENOSPC, "No space left on device", str(source))
        with mock.patch.object(
            cs_categorize_place.tempfile, "TemporaryDirectory", side_effect=fail
        ):
            title = self.run_on(clips).records[0].title
        assert title is not None
        self.assertEqual(
            title.detail, f"[Errno 28] No space left on device: '{source.name}'"
        )

    def test_a_scratch_not_removed_names_the_file_by_its_name(self) -> None:
        clips, source = self.odd_tape(2, ODD_FOLDERS[-2])
        real = tempfile.TemporaryDirectory.cleanup

        def cleanup_then_fail(holder: tempfile.TemporaryDirectory[str]) -> None:
            real(holder)
            raise OSError(errno.EBUSY, "Resource busy", str(source))

        with mock.patch.object(
            tempfile.TemporaryDirectory, "cleanup", cleanup_then_fail
        ):
            reason = self.run_on(clips).records[0].reason
        left = f"scratch not removed: [Errno 16] Resource busy: '{source.name}'"
        self.assertEqual(reason, "; ".join([left] * 3))


if __name__ == "__main__":
    unittest.main()
