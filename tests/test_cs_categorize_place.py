"""Tests for cs_categorize_place: each clip's copy or link, its text record, its scratch.

They run categorize through `_categorize_run`'s case, the reads replaced by fakes, and
break one step of placing a clip at a time where cs_categorize_place takes it.
"""

from __future__ import annotations

import errno
import gc
import os
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

from _categorize_run import (  # noqa: E402 - import follows the sys.path bootstrap above
    DATED,
    SPEECH,
    TITLE,
    OrchestratorCase,
)
import cs_area  # noqa: E402 - same bootstrap
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_place  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    TitleRead,
    Transcript,
)


class ScratchTests(OrchestratorCase):
    def test_every_read_gets_a_fresh_empty_scratch_outside_the_work_area(self) -> None:
        self.run_on()
        scratches = self.reads.scratches
        self.assertEqual(len(scratches), 4)
        self.assertEqual(len(set(scratches)), 4)
        self.assertEqual(self.reads.scratch_was_empty, [True] * 4)
        for scratch in scratches:
            self.assertFalse(scratch.exists())
            self.assertNotIn(self.work, scratch.resolve().parents)

    def test_a_scratch_that_cannot_be_made_fails_the_reads_and_the_clip(self) -> None:
        with mock.patch.object(
            cs_categorize_place.tempfile,
            "TemporaryDirectory",
            side_effect=OSError(errno.ENOSPC, "No space left on device"),
        ):
            outcome = self.run_on()
        first = outcome.records[0]
        assert first.title is not None and first.transcript is not None
        self.assertEqual((first.title.status, first.transcript.status), ("failed",) * 2)
        self.assertIn("No space left", first.title.detail)
        self.assertIn("title not read: ", first.reason or "")
        self.assertTrue((outcome.run_dir / str(DATED.with_suffix(".txt"))).is_file())

    def test_a_read_that_raises_oserror_is_a_failed_read(self) -> None:
        def broken(*_args: Any, **_kw: Any) -> Transcript:
            raise OSError(errno.EIO, "Input/output error")

        self.reads.transcribe = broken  # type: ignore[method-assign]
        outcome = self.run_on()
        transcript = outcome.records[0].transcript
        assert transcript is not None
        self.assertEqual(transcript.status, "failed")
        self.assertIn("Input/output error", transcript.detail)

    def test_a_scratch_cleanup_error_keeps_the_reads_and_fails_the_clip(self) -> None:
        real = tempfile.TemporaryDirectory.cleanup

        def cleanup_then_fail(holder: tempfile.TemporaryDirectory[str]) -> None:
            real(holder)
            raise OSError(errno.EBUSY, "Resource busy")

        with mock.patch.object(
            tempfile.TemporaryDirectory, "cleanup", cleanup_then_fail
        ):
            outcome = self.run_on()
        first = outcome.records[0]
        self.assertEqual((first.title, first.transcript), (TITLE, SPEECH))
        self.assertEqual(
            first.reason,
            "scratch not removed: [Errno 16] Resource busy; "
            "scratch not removed: [Errno 16] Resource busy",
        )
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn("HAPPY BIRTHDAY", text)

    def test_a_read_raising_a_bug_still_removes_its_scratch(self) -> None:
        seen: list[Path] = []
        bug = RuntimeError("a bug")

        def explode(*_args: Any, scratch: Path, **_kw: Any) -> TitleRead:
            seen.append(scratch)
            raise bug

        self.reads.read_titles = explode  # type: ignore[method-assign]
        # A folder left to its finalizer is removed late, with a ResourceWarning.
        with warnings.catch_warnings(record=True) as warned:
            warnings.simplefilter("always", ResourceWarning)
            with self.assertRaises(RuntimeError) as caught:
                self.run_on()
            gc.collect()
        self.assertIs(caught.exception, bug)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())
        self.assertEqual([w for w in warned if w.category is ResourceWarning], [])


class CopyTests(OrchestratorCase):
    def test_a_copy_that_fails_midway_removes_its_part_and_the_run_goes_on(
        self,
    ) -> None:
        real = cs_categorize_place.shutil.copyfileobj
        calls: list[int] = []

        def flaky(src: Any, dst: Any) -> None:
            calls.append(1)
            if len(calls) == 1:
                raise OSError(errno.EIO, "Input/output error")
            real(src, dst)

        with mock.patch.object(cs_categorize_place.shutil, "copyfileobj", flaky):
            outcome = self.run_on()
        first, second = outcome.records
        self.assertFalse(first.ok)
        self.assertIn("Input/output error", first.reason or "")
        self.assertIsNone(first.title)
        self.assertTrue(second.ok)
        self.assertEqual(list(outcome.run_dir.rglob("*.part.mp4")), [])
        self.assertFalse((outcome.run_dir / str(DATED)).exists())

    def test_a_part_name_another_program_holds_fails_the_clip_and_is_kept(self) -> None:
        real = cs_area.new_run_dir

        def run_dir_with_a_part(folder: Path) -> Path:
            made = real(folder)
            part = made / "undated" / "family_clip02.part.mp4"
            part.parent.mkdir(parents=True)
            part.write_bytes(b"not ours")
            return made

        with mock.patch.object(
            cs_categorize.cs_area, "new_run_dir", run_dir_with_a_part
        ):
            outcome = self.run_on()
        second = outcome.records[1]
        self.assertFalse(second.ok)
        self.assertIn("family_clip02.part.mp4 is taken", second.reason or "")
        part = outcome.run_dir / "undated" / "family_clip02.part.mp4"
        self.assertEqual(part.read_bytes(), b"not ours")

    def test_a_copy_name_taken_meanwhile_fails_the_clip_naming_it(self) -> None:
        def taken(tmp: Path, _target: Path) -> None:
            tmp.unlink()
            raise FileExistsError(errno.EEXIST, "File exists")

        with mock.patch.object(cs_categorize_place, "publish_file", taken):
            outcome = self.run_on()
        self.assertFalse(any(r.ok for r in outcome.records))
        self.assertIn(f"{DATED.name} is taken", outcome.records[0].reason or "")
        self.assertEqual(list(outcome.run_dir.rglob("*.part.mp4")), [])

    def test_a_text_name_taken_meanwhile_fails_the_clip_and_keeps_its_copy(
        self,
    ) -> None:
        self.reads.on_title = [
            self.categorized() / "run-01" / str(DATED.with_suffix(".txt"))
        ]
        outcome = self.run_on()
        first = outcome.records[0]
        self.assertFalse(first.ok)
        self.assertIn(".txt is taken", first.reason or "")
        self.assertEqual(first.title, TITLE)
        self.assertTrue((outcome.run_dir / str(DATED)).is_file())
        row = self.record(outcome)["clips"][0]
        self.assertEqual((row["ok"], row["title"]["status"]), (False, "read"))


class LinkTests(OrchestratorCase):
    def test_link_makes_hard_links(self) -> None:
        outcome = self.run_on(settings=self.settings(link=True))
        copy = outcome.run_dir / str(DATED)
        self.assertTrue(os.path.samefile(copy, self.tape.clips / "family_clip01.mp4"))

    def test_a_cross_volume_link_fails_that_clip_and_says_a_copy_needs_none(
        self,
    ) -> None:
        with mock.patch.object(
            cs_categorize_place.os,
            "link",
            side_effect=OSError(errno.EXDEV, "Cross-device link"),
        ):
            outcome = self.run_on(settings=self.settings(link=True))
        self.assertFalse(any(r.ok for r in outcome.records))
        reason = outcome.records[0].reason or ""
        self.assertIn("Cross-device link", reason)
        self.assertIn("without --link", reason)
        self.assertEqual(self.reads.scratches, [])

    def test_a_linked_name_taken_meanwhile_fails_the_clip_naming_it(self) -> None:
        real = os.link

        def taken(src: Path, dst: Path) -> None:
            # Only the clip's link is refused: cs_publish links the record into place too.
            if Path(dst).suffix == ".mp4":
                raise FileExistsError(errno.EEXIST, "File exists")
            real(src, dst)

        with mock.patch.object(cs_categorize_place.os, "link", taken):
            outcome = self.run_on(settings=self.settings(link=True))
        self.assertIn(f"{DATED.name} is taken", outcome.records[0].reason or "")


if __name__ == "__main__":
    unittest.main()
