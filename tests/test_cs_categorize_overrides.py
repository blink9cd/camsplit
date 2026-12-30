"""Tests for cs_categorize_overrides and `categorize --date-overrides`."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
from _categorize_run import (  # noqa: E402 - same bootstrap
    DATED,
    UNDATED,
    OrchestratorCase,
)
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_overrides  # noqa: E402 - same bootstrap
from cs_categorize import Request  # noqa: E402 - same bootstrap
from cs_categorize_overrides import DateOverride  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    DateVote,
    Flag,
)
from cs_errors import InputError  # noqa: E402 - same bootstrap


def _clip(name: str, index: int = 1) -> ClipSource:
    """A minimal ClipSource for pure override helper tests."""
    return ClipSource(
        path=Path("clips") / name,
        tape_slug="family",
        tape_name="family.mp4",
        index=index,
        start=0.0,
        end=10.0,
        stamp_box=None,
    )


class LoadOverridesTests(unittest.TestCase):
    """Strict validation of overrides.json: valid forms and rejected inputs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write(self, name: str, payload: Any) -> Path:
        path = self.root / name
        text = payload if isinstance(payload, str) else json.dumps(payload)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_loads_dated_with_time_day_only_null_time_and_undated(self) -> None:
        path = self._write(
            "ok.json",
            {
                "tape_clip01.mp4": {"day": "1997-06-14", "time": "15:41"},
                "tape_clip02.mp4": {"day": "1998-07-04"},
                "tape_clip03.mp4": {"day": "1999-01-01", "time": None},
                "tape_clip04.mp4": {"undated": True},
            },
        )
        got = cs_categorize_overrides.load_overrides(path)
        self.assertEqual(
            got,
            {
                "tape_clip01.mp4": DateOverride(date(1997, 6, 14), "15:41"),
                "tape_clip02.mp4": DateOverride(date(1998, 7, 4), None),
                "tape_clip03.mp4": DateOverride(date(1999, 1, 1), None),
                "tape_clip04.mp4": DateOverride(None, None, undated=True),
            },
        )

    def test_empty_object_is_valid(self) -> None:
        path = self._write("empty.json", {})
        self.assertEqual(cs_categorize_overrides.load_overrides(path), {})

    def test_rejects_missing_directory_symlink_and_oversize(self) -> None:
        with self.assertRaises(InputError):
            cs_categorize_overrides.load_overrides(self.root / "missing.json")
        folder = self.root / "dir.json"
        folder.mkdir()
        with self.assertRaises(InputError):
            cs_categorize_overrides.load_overrides(folder)
        target = self._write("real.json", {})
        link = self.root / "link.json"
        os.symlink(target, link)
        with self.assertRaises(InputError):
            cs_categorize_overrides.load_overrides(link)
        big = self.root / "big.json"
        big.write_bytes(b" " * (cs_categorize_overrides.MAX_OVERRIDES_BYTES + 1))
        with self.assertRaises(InputError):
            cs_categorize_overrides.load_overrides(big)

    def test_rejects_bad_utf8_json_duplicate_keys_and_non_object(self) -> None:
        bad_utf8 = self.root / "utf8.json"
        bad_utf8.write_bytes(b"\xff\xfe")
        with self.assertRaises(InputError):
            cs_categorize_overrides.load_overrides(bad_utf8)
        for text in ("{bad", "[]", '"str"', '{"a.mp4": {}, "a.mp4": {}}'):
            with self.subTest(text=text):
                path = self._write("case.json", text)
                with self.assertRaises(InputError):
                    cs_categorize_overrides.load_overrides(path)

    def test_rejects_invalid_clip_filenames(self) -> None:
        for bad_name in ("", ".", "..", "sub/a.mp4", "sub\\a.mp4", "a\x00.mp4"):
            with self.subTest(bad_name=bad_name):
                path = self._write("bad_key.json", {bad_name: {"undated": True}})
                with self.assertRaises(InputError):
                    cs_categorize_overrides.load_overrides(path)

    def test_rejects_invalid_entries_and_formats(self) -> None:
        bad_entries: list[Any] = [
            "1997-06-14",
            {},
            {"day": "1997-06-14", "extra": 1},
            {"undated": False},
            {"undated": "true"},
            {"undated": True, "day": "1997-06-14"},
            {"undated": True, "time": "12:00"},
            {"day": 19970614},
            {"day": "97-06-14"},
            {"day": "1997-02-30"},
            {"day": "1997-06-14", "time": 1200},
            {"day": "1997-06-14", "time": "9:05"},
            {"day": "1997-06-14", "time": "24:00"},
            {"day": "1997-06-14", "time": "12:60"},
        ]
        for entry in bad_entries:
            with self.subTest(entry=entry):
                path = self._write("bad_entry.json", {"clip01.mp4": entry})
                with self.assertRaises(InputError):
                    cs_categorize_overrides.load_overrides(path)


class ApplyOverridesTests(unittest.TestCase):
    """Pure override application and flag resolution."""

    def test_apply_vote_overrides_and_flags(self) -> None:
        clips = [_clip("a.mp4", 1), _clip("b.mp4", 2), _clip("c.mp4", 3)]
        base = [
            DateVote(None, None, 0.0, 0, 0, ""),
            DateVote(date(1999, 1, 1), "08:00", 1.0, 5, 5, "JAN 1 1999"),
            DateVote(date(1998, 5, 1), "10:00", 1.0, 5, 5, "MAY 1 1998"),
        ]
        overrides = {
            "a.mp4": DateOverride(date(1999, 1, 1), "09:30"),
            "b.mp4": DateOverride(None, None, undated=True),
        }
        votes = cs_categorize_overrides.apply_vote_overrides(clips, base, overrides)
        self.assertEqual(
            votes[0],
            DateVote(date(1999, 1, 1), "09:30", 1.0, 1, 1, "override", override=True),
        )
        self.assertEqual(
            votes[1],
            DateVote(None, None, 0.0, 0, 0, "override", override=True),
        )
        self.assertEqual(votes[2], base[2])
        # Dated override gets no flags even on January 1.
        self.assertEqual(
            cs_categorize_overrides.flags_for_clip(
                votes, 0, min_confidence=0.8, this_year=2026
            ),
            (),
        )
        # Undated override gets NO_STAMP.
        self.assertEqual(
            cs_categorize_overrides.flags_for_clip(
                votes, 1, min_confidence=0.8, this_year=2026
            ),
            (Flag.NO_STAMP,),
        )
        # Non-overridden clip uses standard flags_for.
        self.assertEqual(
            cs_categorize_overrides.flags_for_clip(
                votes, 2, min_confidence=0.8, this_year=2026
            ),
            (),
        )

    def test_out_of_order_override_does_not_flag_neighbor_clip(self) -> None:
        clips = [_clip("a.mp4", 1), _clip("b.mp4", 2), _clip("c.mp4", 3)]
        base = [
            DateVote(None, None, 0.0, 0, 0, ""),
            DateVote(date(1998, 5, 1), "10:00", 1.0, 5, 5, "MAY 1 1998"),
            DateVote(date(1999, 6, 1), "11:00", 1.0, 5, 5, "JUN 1 1999"),
        ]
        overrides = {"a.mp4": DateOverride(date(2001, 12, 25), "09:00")}
        votes = cs_categorize_overrides.apply_vote_overrides(clips, base, overrides)
        self.assertEqual(
            cs_categorize_overrides.flags_for_clip(
                votes, 0, min_confidence=0.8, this_year=2026
            ),
            (),
        )
        # Clip b (1998) sits between overridden clip a (2001) and clip c (1999),
        # so skipping overrides prevents a false OUT_OF_ORDER flag on clip b.
        self.assertEqual(
            cs_categorize_overrides.flags_for_clip(
                votes, 1, min_confidence=0.8, this_year=2026
            ),
            (),
        )


class CategorizeOverridesIntegrationTests(OrchestratorCase):
    """End-to-end categorize runs with --date-overrides and --resume."""

    def test_overrides_place_clips_and_update_txt_and_json(self) -> None:
        overrides_path = self.work.parent / "overrides.json"
        overrides_path.write_text(
            json.dumps(
                {
                    "family_clip01.mp4": {"undated": True},
                    "family_clip02.mp4": {"day": "1998-07-04", "time": "21:15"},
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        outcome = self.run_on(date_overrides=overrides_path)
        first, second = outcome.records
        self.assertEqual(
            (first.destination, first.flags),
            (PurePosixPath("undated/no_date/family_clip01.mp4"), (Flag.NO_STAMP,)),
        )
        self.assertEqual(
            (second.destination, second.flags),
            (
                PurePosixPath("by_year/1998/1998-07-04_2115_family_clip02.mp4"),
                (),
            ),
        )
        txt2 = (
            outcome.run_dir / "by_year/1998/1998-07-04_2115_family_clip02.txt"
        ).read_text(encoding="utf-8")
        self.assertIn("1998-07-04 21:15 (verified override)", txt2)
        doc = self.record(outcome)
        self.assertTrue(doc["clips"][0]["vote"]["override"])
        self.assertTrue(doc["clips"][1]["vote"]["override"])
        self.assertEqual(doc["clips"][1]["vote"]["day"], "1998-07-04")
        self.assertEqual(doc["clips"][1]["vote"]["time"], "21:15")

    def test_overrides_with_resume_reuses_descriptions_and_updates_header(
        self,
    ) -> None:
        first_run = self.run_on()
        self.assertEqual(first_run.records[0].destination, DATED)
        self.assertEqual(first_run.records[1].destination, UNDATED)
        overrides_path = self.work.parent / "overrides.json"
        overrides_path.write_text(
            json.dumps({"family_clip02.mp4": {"day": "1998-08-09"}}),
            encoding="utf-8",
            newline="\n",
        )
        calls = 0

        def fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            raise AssertionError("resume should reuse prior descriptions")

        seams = cs_categorize.Seams(
            read_titles=fail_if_called,
            transcribe=fail_if_called,
            describe=fail_if_called,
            open_scene=self.reads.seams().open_scene,
        )
        second_run = cs_categorize.categorize(
            Request(
                clips_dirs=(self.tape.clips,),
                settings=self.settings(),
                resume=True,
                date_overrides=overrides_path,
            ),
            tool_version="test",
            this_year=2026,
            seams=seams,
        )
        self.assertEqual(calls, 0)
        reused_clip = second_run.records[1]
        self.assertEqual(
            reused_clip.destination,
            PurePosixPath("by_year/1998/1998-08-09_family_clip02.mp4"),
        )
        txt = (
            second_run.run_dir / "by_year/1998/1998-08-09_family_clip02.txt"
        ).read_text(encoding="utf-8")
        self.assertIn("1998-08-09 (verified override)", txt)
        self.assertIn("[machine-read] HAPPY BIRTHDAY", txt)
        self.assertIn("blow out the candles", txt)

    def test_cli_accepts_date_overrides_and_refuses_bad_file(self) -> None:
        bad = self.work.parent / "bad.json"
        bad.write_text("not json", encoding="utf-8", newline="\n")
        code, _out, err = _cli_case.run_main(
            [
                "categorize",
                "--clips-dir",
                str(self.tape.clips),
                "--date-overrides",
                str(bad),
                "--no-transcript",
                "--no-scene",
            ]
        )
        self.assertEqual(code, 2, err)
        self.assertIn("date overrides", err)


if __name__ == "__main__":
    unittest.main()
