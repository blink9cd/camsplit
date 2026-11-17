"""Tests for cs_categorize: validate everything, copy and describe each clip, then record.

The title and transcript reads are replaced by fakes, so no frame or audio is read; the
programs are fakes on a PATH holding nothing else (`_categorize_fixtures`).
"""

from __future__ import annotations

import errno
import gc
import json
import os
import sys
import tempfile
import warnings
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
from _categorize_run import (  # noqa: E402 - same bootstrap
    DATED,
    SPEECH,
    TITLE,
    UNDATED,
    OrchestratorCase,
)
import cs_area  # noqa: E402 - same bootstrap
import cs_categorize  # noqa: E402 - same bootstrap
from cs_categorize import Request  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    Flag,
    TitleRead,
    Transcript,
)
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    UsageError,
)


class SortTests(OrchestratorCase):
    def test_a_dated_clip_goes_by_year_and_an_undated_one_to_undated(self) -> None:
        before = self.prints([self.tape])
        outcome = self.run_on()
        self.assertEqual(outcome.run_dir, self.categorized() / "run-01")
        first, second = outcome.records
        self.assertEqual((first.destination, first.flags), (DATED, ()))
        self.assertEqual(
            (second.destination, second.flags), (UNDATED, (Flag.NO_STAMP,))
        )
        self.assertTrue(all(r.ok and r.reason is None for r in outcome.records))
        for record, source in zip(outcome.records, self.tape.files(), strict=False):
            self.assertEqual(record.source, source)
            copy = outcome.run_dir / str(record.destination)
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            self.assertFalse(os.path.samefile(copy, source))
        self.assertEqual(list(outcome.run_dir.rglob("*.part.mp4")), [])
        self.assert_unchanged(before)

    def test_each_clip_gets_its_text_record_beside_its_copy(self) -> None:
        outcome = self.run_on()
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn("1997-06-14 15:41 (camera clock, 3 of 3 readings agree", text)
        self.assertIn("[machine-read] HAPPY BIRTHDAY", text)
        self.assertIn("blow out the candles", text)
        undated = (outcome.run_dir / str(UNDATED.with_suffix(".txt"))).read_text(
            "utf-8"
        )
        self.assertIn("undated: no stamp read", undated)
        self.assertIn("no-stamp", undated)

    def test_every_read_gets_a_fresh_empty_scratch_outside_the_work_area(self) -> None:
        self.run_on()
        scratches = self.reads.scratches
        self.assertEqual(len(scratches), 4)
        self.assertEqual(len(set(scratches)), 4)
        self.assertEqual(self.reads.scratch_was_empty, [True] * 4)
        for scratch in scratches:
            self.assertFalse(scratch.exists())
            self.assertNotIn(self.work, scratch.resolve().parents)

    def test_a_failed_title_or_transcript_fails_the_clip_but_keeps_its_files(
        self,
    ) -> None:
        self.reads.title = TitleRead((), "failed", "tesseract exited 1")
        self.reads.speech = Transcript("", "failed", "whisper-cli timed out")
        outcome = self.run_on()
        self.assertFalse(any(r.ok for r in outcome.records))
        self.assertEqual(
            outcome.records[0].reason,
            "title not read: tesseract exited 1; "
            "transcript not made: whisper-cli timed out",
        )
        self.assertTrue((outcome.run_dir / str(DATED)).is_file())
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn("not read (tesseract exited 1)", text)
        self.assertIn("not made (whisper-cli timed out)", text)
        row = self.record(outcome)["clips"][0]
        self.assertEqual(
            row["title"], {"status": "failed", "detail": "tesseract exited 1"}
        )
        self.assertEqual(
            row["transcript"], {"status": "failed", "detail": "whisper-cli timed out"}
        )
        self.assertFalse(row["ok"])

    def test_a_failed_transcript_alone_fails_the_clip(self) -> None:
        self.reads.speech = Transcript("", "failed", "whisper-cli exited 3")
        outcome = self.run_on()
        self.assertEqual(
            outcome.records[0].reason, "transcript not made: whisper-cli exited 3"
        )

    def test_no_title_and_no_speech_are_not_failures(self) -> None:
        self.reads.title = TitleRead((), "none")
        self.reads.speech = Transcript("", "no-speech", "no audio")
        outcome = self.run_on()
        self.assertTrue(all(r.ok for r in outcome.records))

    def test_a_scratch_that_cannot_be_made_fails_the_reads_and_the_clip(self) -> None:
        with mock.patch.object(
            cs_categorize.tempfile,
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

    def test_each_clip_is_reported_as_it_finishes(self) -> None:
        seen: list[int] = []
        self.reads.on_call = lambda: seen.append(len(self.reported))
        outcome = self.run_on()
        self.assertEqual(self.reported, list(outcome.records))
        self.assertEqual(seen, [0, 0, 1, 1])

    def test_no_transcript_skips_whisper_its_program_and_its_models(self) -> None:
        (self.bin / "whisper-cli").unlink()
        self.model.unlink()
        settings = self.settings(transcript=False)
        outcome = self.run_on(settings=settings)
        self.assertEqual(self.reads.transcribed, [])
        self.assertTrue(all(r.ok for r in outcome.records))
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn("not made (--no-transcript)", text)

    def test_link_makes_hard_links(self) -> None:
        outcome = self.run_on(settings=self.settings(link=True))
        copy = outcome.run_dir / str(DATED)
        self.assertTrue(os.path.samefile(copy, self.tape.clips / "family_clip01.mp4"))

    def test_a_cross_volume_link_fails_that_clip_and_says_a_copy_needs_none(
        self,
    ) -> None:
        with mock.patch.object(
            cs_categorize.os,
            "link",
            side_effect=OSError(errno.EXDEV, "Cross-device link"),
        ):
            outcome = self.run_on(settings=self.settings(link=True))
        self.assertFalse(any(r.ok for r in outcome.records))
        reason = outcome.records[0].reason or ""
        self.assertIn("Cross-device link", reason)
        self.assertIn("without --link", reason)
        self.assertEqual(self.reads.scratches, [])

    def test_the_default_year_is_this_one(self) -> None:
        request = Request(clips_dirs=(self.tape.clips,), settings=self.settings())
        outcome = cs_categorize.categorize(
            request, tool_version="9.9.9", seams=self.reads.seams()
        )
        self.assertEqual(
            self.record(outcome)["settings"]["this_year"], date.today().year
        )


class FailureTests(OrchestratorCase):
    def test_a_copy_that_fails_midway_removes_its_part_and_the_run_goes_on(
        self,
    ) -> None:
        real = cs_categorize.shutil.copyfileobj
        calls: list[int] = []

        def flaky(src: Any, dst: Any) -> None:
            calls.append(1)
            if len(calls) == 1:
                raise OSError(errno.EIO, "Input/output error")
            real(src, dst)

        with mock.patch.object(cs_categorize.shutil, "copyfileobj", flaky):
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

        with mock.patch.object(cs_categorize, "publish_file", taken):
            outcome = self.run_on()
        self.assertFalse(any(r.ok for r in outcome.records))
        self.assertIn(f"{DATED.name} is taken", outcome.records[0].reason or "")
        self.assertEqual(list(outcome.run_dir.rglob("*.part.mp4")), [])

    def test_a_linked_name_taken_meanwhile_fails_the_clip_naming_it(self) -> None:
        real = os.link

        def taken(src: Path, dst: Path) -> None:
            # Only the clip's link is refused: cs_publish links the record into place too.
            if Path(dst).suffix == ".mp4":
                raise FileExistsError(errno.EEXIST, "File exists")
            real(src, dst)

        with mock.patch.object(cs_categorize.os, "link", taken):
            outcome = self.run_on(settings=self.settings(link=True))
        self.assertIn(f"{DATED.name} is taken", outcome.records[0].reason or "")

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

    def test_a_clip_no_splits_row_names_is_reported_and_fails(self) -> None:
        stray = self.tape.clips / "family_clip09.mp4"
        stray.write_bytes(b"stray")
        outcome = self.run_on()
        self.assertEqual(len(outcome.records), 3)
        last = outcome.records[-1]
        self.assertEqual((last.source, last.ok, last.destination), (stray, False, None))
        self.assertIn("no splits row names it", last.reason or "")
        self.assertFalse((outcome.run_dir / "undated" / stray.name).exists())

    def test_an_input_changed_during_the_run_is_recorded_then_raised(self) -> None:
        self.reads.on_title = [self.tape.plan]
        with self.assertRaises(InputChangedError) as caught:
            self.run_on()
        self.assertIn(str(self.tape.plan), str(caught.exception))
        run = self.categorized() / "run-01"
        doc = json.loads((run / cs_categorize.RECORD_NAME).read_text("utf-8"))
        changed = {f["path"]: f["changed"] for f in doc["inputs"][0]["files"]}
        self.assertTrue(changed.pop(str(self.tape.plan)))
        self.assertFalse(any(changed.values()))
        self.assertEqual(len(doc["clips"]), 2)

    def test_an_unexpected_error_still_confirms_the_inputs(self) -> None:
        def explode(*_args: Any, **_kw: Any) -> TitleRead:
            self.tape.signals.write_bytes(b"edited")
            raise RuntimeError("a bug")

        self.reads.read_titles = explode  # type: ignore[method-assign]
        with self.assertRaises(InputChangedError) as caught:
            self.run_on()
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)

    def test_an_unexpected_error_with_inputs_unchanged_propagates(self) -> None:
        def explode(*_args: Any, **_kw: Any) -> TitleRead:
            raise RuntimeError("a bug")

        self.reads.read_titles = explode  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            self.run_on()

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

    def test_an_error_in_the_report_still_confirms_the_inputs(self) -> None:
        def report(_record: object) -> None:
            self.tape.signals.write_bytes(b"edited")
            raise RuntimeError("a broken report")

        request = cs_categorize.Request(
            clips_dirs=(self.tape.clips,), settings=self.settings()
        )
        with self.assertRaises(InputChangedError) as caught:
            cs_categorize.categorize(
                request, tool_version="9.9.9", this_year=fx.THIS_YEAR,
                seams=self.reads.seams(), report=report,
            )  # fmt: skip
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)

    def test_a_failed_record_write_does_not_hide_a_changed_input(self) -> None:
        self.reads.on_title = [self.tape.plan]
        full = OSError(errno.ENOSPC, "No space left on device")
        with (
            mock.patch.object(
                cs_categorize.cs_plan, "write_json_atomic", side_effect=full
            ),
            self.assertRaises(InputChangedError) as caught,
        ):
            self.run_on()
        self.assertIs(caught.exception.__cause__, full)

    def test_a_failed_record_write_with_inputs_unchanged_raises_itself(self) -> None:
        full = OSError(errno.ENOSPC, "No space left on device")
        with (
            mock.patch.object(
                cs_categorize.cs_plan, "write_json_atomic", side_effect=full
            ),
            self.assertRaises(OSError) as caught,
        ):
            self.run_on()
        self.assertIs(caught.exception, full)


class TapesTests(OrchestratorCase):
    def test_flags_are_judged_within_each_tape(self) -> None:
        # Merged into one list, beach's 1990 clip would sit between family's 1997 clip
        # and beach's 2005 clip, earlier than both: out of order. Within its own tape it
        # has no dated clip before it, so it is not.
        early = fx.dated(date(1990, 3, 3), 9, 0, 1.0, 2.0, 3.0)
        late = fx.dated(date(2005, 5, 5), 9, 0, 12.0, 13.0, 14.0)
        beach = self.add_tape("beach", [*early, *late])
        outcome = self.run_on(self.tape.clips, beach.clips)
        flags = [r.flags for r in outcome.records]
        self.assertEqual(flags, [(), (Flag.NO_STAMP,), (), ()])
        self.assertTrue(
            (
                outcome.run_dir / "by_year/1990/1990-03-03_0900_beach_clip01.mp4"
            ).is_file()
        )

    def test_an_empty_clips_folder_sorts_nothing_beside_another_tape(self) -> None:
        empty = self.tape.run / "empty"
        empty.mkdir()
        outcome = self.run_on(self.tape.clips, empty)
        self.assertEqual(len(outcome.records), 2)

    def test_two_folders_of_one_tape_are_refused_naming_both(self) -> None:
        cleaned = self.tape.run / "cleaned"
        cleaned.mkdir()
        for clip in self.tape.clips.iterdir():
            (cleaned / clip.name).write_bytes(clip.read_bytes())
        message = self.assert_refused(UsageError, self.tape.clips, cleaned)
        self.assertIn(str(self.tape.clips), message)
        self.assertIn(str(cleaned), message)

    def test_a_folder_matched_by_name_records_every_splits_file_it_read(self) -> None:
        cleaned = self.tape.run / "cleaned"
        cleaned.mkdir()
        for clip in self.tape.clips.iterdir():
            (cleaned / clip.name).write_bytes(clip.read_bytes())
        outcome = self.run_on(cleaned)
        tape = self.record(outcome)["inputs"][0]
        self.assertIsNone(tape["splits"])
        self.assertEqual(
            [f["path"] for f in tape["files"]],
            [str(p) for p in [*sorted(cleaned.iterdir()), self.tape.plan,
                              self.tape.signals, self.tape.splits]],
        )  # fmt: skip


class RecordTests(OrchestratorCase):
    def test_the_record_holds_the_inputs_the_settings_and_each_clip(self) -> None:
        outcome = self.run_on()
        doc = self.record(outcome)
        self.assertEqual((doc["schema"], doc["tool_version"]), (1, "9.9.9"))
        self.assertEqual(
            doc["settings"],
            {"min_confidence": 0.8, "link": False, "transcript": True,
             "whisper_model": str(self.model), "vad_model": str(self.vad),
             "language": "en", "this_year": fx.THIS_YEAR},
        )  # fmt: skip
        [tape] = doc["inputs"]
        self.assertEqual(tape["clips_dir"], str(self.tape.clips))
        self.assertEqual(
            (tape["plan"], tape["signals"], tape["splits"]),
            (str(self.tape.plan), str(self.tape.signals), str(self.tape.splits)),
        )
        prints = {f["path"]: f for f in tape["files"]}
        plan_print = cs_area.fingerprint(self.tape.plan)
        self.assertEqual(
            prints[str(self.tape.plan)],
            {"path": str(self.tape.plan), "size": plan_print.size,
             "mtime_ns": plan_print.mtime_ns, "sha256": plan_print.sha256,
             "changed": False},
        )  # fmt: skip
        first, second = doc["clips"]
        self.assertEqual(
            first,
            {"source": str(self.tape.clips / "family_clip01.mp4"), "tape": "family",
             "index": 1, "start": 0.0, "end": 10.0, "destination": str(DATED),
             "vote": {"day": "1997-06-14", "time": "15:41", "share": 1.0,
                      "voters": 3, "winners": 3},
             "flags": [], "title": {"status": "read", "detail": ""},
             "transcript": {"status": "made", "detail": ""}, "ok": True, "reason": None},
        )  # fmt: skip
        self.assertEqual(second["flags"], ["no-stamp"])
        self.assertEqual(second["vote"]["day"], None)
        self.assertEqual((doc["passed"], doc["failed"]), (2, 0))

    def test_an_unmatched_clip_has_a_bare_row(self) -> None:
        (self.tape.clips / "family_clip09.mp4").write_bytes(b"stray")
        doc = self.record(self.run_on())
        row = doc["clips"][-1]
        self.assertEqual(
            {k: row[k] for k in ("tape", "index", "destination", "vote", "title")},
            {"tape": None, "index": None, "destination": None, "vote": None,
             "title": None},
        )  # fmt: skip
        self.assertEqual((doc["passed"], doc["failed"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
