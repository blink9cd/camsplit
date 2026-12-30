"""Tests for cs_clean_record: each clip's result, and clean.json's layout."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_clean  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_record  # noqa: E402 - same bootstrap
from cs_clean import CleanSettings, Deinterlace  # noqa: E402 - same bootstrap
from cs_clean_record import CleanRun, ClipResult, Skipped  # noqa: E402 - same bootstrap
from cs_compare import IdetCounts  # noqa: E402 - same bootstrap

COUNTS = IdetCounts(tff=2, bff=300, progressive=10, undetermined=7)
CHOICE = Deinterlace(True, "bff", "idet read it interlaced")
CLEANED = ClipResult("a.mp4", COUNTS, CHOICE, "bwdif=x", None)
FAILED = ClipResult("b.mp4", None, None, None, "ffmpeg exited 1: broken")
RUN = CleanRun(
    "9.9.9", "clips", CleanSettings(), (CLEANED, FAILED), (Skipped("n.txt", "why"),)
)


class ResultTests(unittest.TestCase):
    def test_a_result_is_ok_only_without_a_reason(self) -> None:
        self.assertTrue(CLEANED.ok)
        self.assertFalse(FAILED.ok)


class RecordTests(unittest.TestCase):
    def test_the_record_holds_the_settings_every_clip_and_every_skip(self) -> None:
        self.assertEqual(
            cs_clean_record.clean_doc(RUN),
            {
                "schema": 2,
                "tool_version": "9.9.9",
                "source": "clips",
                "settings": {
                    "deinterlace": "auto",
                    "band_lines": 12,
                    "chroma_shift": 4,
                    "denoise": "light",
                    "crf": 18,
                    "preset": "medium",
                    "audio": {
                        "codec": "aac",
                        "filter": cs_clean.AUDIO_CHAIN,
                        "bitrate": "192k",
                    },
                },
                "clips": [
                    {
                        "file": "a.mp4",
                        "status": "OK",
                        "reason": None,
                        "idet": {
                            "tff": 2,
                            "bff": 300,
                            "progressive": 10,
                            "undetermined": 7,
                            "verdict": "interlaced",
                        },
                        "deinterlace": {
                            "applied": True,
                            "parity": "bff",
                            "why": "idet read it interlaced",
                        },
                        "filter": "bwdif=x",
                    },
                    {
                        "file": "b.mp4",
                        "status": "FAIL",
                        "reason": "ffmpeg exited 1: broken",
                        "idet": None,
                        "deinterlace": None,
                        "filter": None,
                    },
                ],
                "skipped": [{"file": "n.txt", "reason": "why"}],
            },
        )

    def test_the_schema_is_2(self) -> None:
        self.assertEqual(cs_clean_record.SCHEMA, 2)
        self.assertEqual(cs_clean_record.clean_doc(RUN)["schema"], 2)

    def test_a_no_audio_run_records_copy_with_null_filter_and_bitrate(self) -> None:
        run = CleanRun("1", "clips", CleanSettings(audio=False), (), ())
        settings = cs_clean_record.clean_doc(run)["settings"]
        assert isinstance(settings, dict)
        self.assertEqual(
            settings["audio"],
            {"codec": "copy", "filter": None, "bitrate": None},
        )

    def test_the_bytes_are_that_record_as_utf8_json_with_a_final_newline(self) -> None:
        run = CleanRun("1", "clïps", CleanSettings(), (), ())
        payload = cs_clean_record.clean_json(run)
        self.assertTrue(payload.endswith(b"}\n"))
        self.assertIn("clïps".encode(), payload)
        self.assertEqual(json.loads(payload), cs_clean_record.clean_doc(run))

    def test_a_name_undecodable_as_utf8_is_still_written(self) -> None:
        # A name read from bytes that are not UTF-8 holds lone surrogates.
        failed = ClipResult("tape\udc80.mp4", None, None, None, "bad \ud800")
        run = CleanRun("1", "cl\udcffips", CleanSettings(), (failed,), ())
        payload = cs_clean_record.clean_json(run)
        self.assertEqual(json.loads(payload), cs_clean_record.clean_doc(run))

    def test_custom_audio_bitrate_is_recorded(self) -> None:
        run = CleanRun("1", "clips", CleanSettings(audio_bitrate="256k"), (), ())
        settings = cs_clean_record.clean_doc(run)["settings"]
        assert isinstance(settings, dict)
        audio = settings["audio"]
        assert isinstance(audio, dict)
        self.assertEqual(audio["bitrate"], "256k")


if __name__ == "__main__":
    unittest.main()
