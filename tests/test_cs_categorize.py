"""Tests for cs_categorize: validate everything, copy and describe each clip, then record.

The title and transcript reads are replaced by fakes, so no frame or audio is read; the
programs are fakes on a PATH holding nothing else (`_categorize_fixtures`).
"""

from __future__ import annotations

import errno
import json
import os
import sys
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
    UNDATED,
    OrchestratorCase,
)
import cs_area  # noqa: E402 - same bootstrap
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_record  # noqa: E402 - same bootstrap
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

    def test_each_clip_is_reported_as_it_finishes(self) -> None:
        seen: list[int] = []
        self.reads.on_call = lambda: seen.append(len(self.reported))
        outcome = self.run_on()
        self.assertEqual(self.reported, list(outcome.records))
        self.assertEqual(seen, [0, 0, 0, 1, 1, 1])

    def test_off_skips_whisper_its_program_and_its_models(self) -> None:
        self._remove_fake("whisper-cli")
        self.model.unlink()
        outcome = self.run_on(settings=self.settings(transcript="off"))
        self.assertEqual(self.reads.transcribed, [])
        self.assertTrue(all(r.ok for r in outcome.records))
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn("not made (--no-transcript)", text)

    def test_auto_without_a_model_skips_with_the_reason_and_passes_every_clip(
        self,
    ) -> None:
        self.model.unlink()
        outcome = self.run_on()
        self.assertEqual(self.reads.transcribed, [])
        self.assertTrue(all(r.ok for r in outcome.records))
        text = (outcome.run_dir / str(DATED.with_suffix(".txt"))).read_text("utf-8")
        self.assertIn(
            "Transcript:  not made (no Whisper model: model.bin was not found;", text
        )
        row = self.record(outcome)["clips"][0]
        self.assertEqual(row["transcript"]["status"], "skipped")
        self.assertTrue(row["ok"])

    def test_auto_without_whisper_cli_skips_and_passes_every_clip(self) -> None:
        self._remove_fake("whisper-cli")
        outcome = self.run_on()
        self.assertEqual(self.reads.transcribed, [])
        self.assertTrue(all(r.ok for r in outcome.records))

    def test_the_default_year_is_this_one(self) -> None:
        request = Request(clips_dirs=(self.tape.clips,), settings=self.settings())
        outcome = cs_categorize.categorize(
            request, tool_version="9.9.9", seams=self.reads.seams()
        )
        self.assertEqual(
            self.record(outcome)["settings"]["this_year"], date.today().year
        )

    def test_implausible_years_filtered_when_plausible_exist_and_flagged_otherwise(
        self,
    ) -> None:
        # Clip 1 (0..10s): 4 implausible 2032 readings + 3 plausible 1992 readings -> 1992 wins.
        # Clip 2 (11.5..30s): only implausible 2032 readings -> undated with IMPLAUSIBLE.
        readings = [
            *fx.dated(date(2032, 12, 3), 10, 0, 1.0, 2.0, 3.0, 4.0),
            *fx.dated(date(1992, 12, 3), 10, 15, 5.0, 6.0, 7.0),
            *fx.dated(date(2032, 12, 3), 11, 0, 12.0, 13.0, 14.0),
        ]
        mixed = self.add_tape("mixed", readings)
        outcome = self.run_on(mixed.clips)
        first, second = outcome.records
        self.assertEqual(first.flags, ())
        self.assertEqual(
            str(first.destination),
            "by_year/1992/1992-12-03_1015_mixed_clip01.mp4",
        )
        self.assertEqual(second.flags, (Flag.IMPLAUSIBLE,))
        self.assertEqual(
            str(second.destination), "undated/untrusted_date/mixed_clip02.mp4"
        )

    def test_reset_year_drift_and_explicit_reset_years(self) -> None:
        # Clip 1 has Jan 1 1986 (RESET_CLOCK); clip 2 has 1986-07-21 (same year -> drift!).
        readings = [
            *fx.dated(date(1986, 1, 1), 0, 10, 1.0, 2.0, 3.0),
            *fx.dated(date(1986, 7, 21), 14, 0, 12.0, 13.0, 14.0),
        ]
        drift = self.add_tape("drift", readings)
        outcome = self.run_on(drift.clips)
        self.assertEqual(outcome.records[0].flags, (Flag.RESET_CLOCK,))
        self.assertEqual(outcome.records[1].flags, (Flag.RESET_CLOCK,))
        self.assertEqual(
            str(outcome.records[1].destination),
            "undated/untrusted_date/drift_clip02.mp4",
        )

        # Explicit --reset-years flags 1986 even with no Jan 1 clip on the tape.
        no_jan1 = self.add_tape(
            "explicit",
            [
                *fx.dated(date(1986, 7, 21), 14, 0, 1.0, 2.0, 3.0),
                *fx.dated(date(1997, 6, 14), 15, 0, 12.0, 13.0, 14.0),
            ],
        )
        outcome2 = self.run_on(
            no_jan1.clips, settings=self.settings(reset_years=(1986,))
        )
        self.assertEqual(outcome2.records[0].flags, (Flag.RESET_CLOCK,))
        self.assertEqual(outcome2.records[1].flags, ())

    def test_borderline_vote_triggers_reread_and_resolves_to_dated(self) -> None:
        # Clip 1 has 3/4 readings for 2001-12-25 (share 0.75 < 0.8) -> triggers re-read.
        readings = [
            *fx.dated(date(2001, 12, 25), 9, 0, 1.0, 2.0, 3.0),
            *fx.dated(date(2001, 12, 24), 9, 0, 4.0),
        ]
        xmas = self.add_tape("xmas", readings)
        self.reads.extra_readings["xmas_clip01.mp4"] = tuple(
            fx.dated(date(2001, 12, 25), 9, 0, 5.0, 6.0, 7.0, 8.0, 8.5, 9.0)
        )
        outcome = self.run_on(xmas.clips)
        first = outcome.records[0]
        self.assertEqual(first.flags, ())
        assert first.vote is not None
        self.assertEqual(
            (first.vote.day, first.vote.voters, first.vote.winners),
            (date(2001, 12, 25), 10, 9),
        )
        self.assertEqual(
            str(first.destination),
            "by_year/2001/2001-12-25_0900_xmas_clip01.mp4",
        )


class FailureTests(OrchestratorCase):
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

    def test_each_clip_is_counted_across_tapes_before_it_is_sorted(self) -> None:
        # family's unmatched clip is counted in its tape's turn, before beach's clips.
        (self.tape.clips / "family_clip09.mp4").write_bytes(b"stray")
        beach = self.add_tape("beach", fx.READINGS)
        events: list[object] = []
        request = Request(
            clips_dirs=(self.tape.clips, beach.clips), settings=self.settings()
        )
        outcome = cs_categorize.categorize(
            request, tool_version="9.9.9", this_year=fx.THIS_YEAR,
            seams=self.reads.seams(), report=events.append,
            on_clip=lambda n, total: events.append((n, total)),
        )  # fmt: skip
        expected: list[object] = []
        for n, record in enumerate(outcome.records, start=1):
            expected += [(n, 5), record]
        self.assertEqual(events, expected)
        self.assertEqual(outcome.records[2].source.name, "family_clip09.mp4")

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
        self.assertEqual((doc["schema"], doc["tool_version"]), (2, "9.9.9"))
        self.assertEqual(
            doc["settings"],
            {"min_confidence": 0.8, "link": False, "transcript": "auto",
             "whisper_model": str(self.model), "vad_model": str(self.vad),
             "language": "en", "scene": "auto", "caption_model": "qwen2.5vl:3b",
             "ollama_models": str(cs_categorize_record.default_ollama_models()),
             "clean_names": False, "separate_notes": False,
             "reset_years": [], "this_year": fx.THIS_YEAR},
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
             "scene": {"status": "made", "detail": ""},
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
