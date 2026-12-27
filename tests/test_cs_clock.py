"""Tests for cs_clock's I/O: the PGM writer, page splitting, reading the clock through a
fake tesseract, and a live locate-and-read of the default synthetic tape's stamp where
ffmpeg and tesseract exist. The reader itself is tested in test_cs_clock_read."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock  # noqa: E402 - import follows the sys.path bootstrap above
import cs_locate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth_write  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import (  # noqa: E402 - import follows the sys.path bootstrap above
    MissingToolError,
    ProcessError,
    UsageError,
)
from cs_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    ClockReading,
    ProbeFacts,
    StampBox,
)

TAPE = Path("tape.mp4")
FRAME_W, FRAME_H = 720, 480
FACTS = ProbeFacts(
    duration=10.0, fps=29.97, width=FRAME_W, height=FRAME_H, has_audio=True
)


class WritePgmTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_p5_header_then_the_raw_rows(self) -> None:
        gray = np.arange(6, dtype=np.uint8).reshape(2, 3)
        path = self.tmp / "a.pgm"
        cs_clock.write_pgm(path, gray)
        self.assertEqual(path.read_bytes(), b"P5\n3 2\n255\n" + bytes(range(6)))

    def test_an_existing_file_is_never_overwritten(self) -> None:
        path = self.tmp / "a.pgm"
        path.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            cs_clock.write_pgm(path, np.zeros((1, 1), dtype=np.uint8))
        self.assertEqual(path.read_bytes(), b"keep")

    def test_only_a_2d_uint8_image_is_accepted(self) -> None:
        for bad in (np.zeros((2, 2, 3), dtype=np.uint8), np.zeros((2, 2), np.float32)):
            with self.assertRaises(UsageError):
                cs_clock.write_pgm(self.tmp / "b.pgm", bad)
        self.assertFalse((self.tmp / "b.pgm").exists())


class SplitPagesTests(unittest.TestCase):
    def test_pages_split_on_form_feeds_and_empty_pages_stay(self) -> None:
        self.assertEqual(cs_clock.split_pages("A\n\f\fB\n\f"), ["A\n", "", "B\n", ""])

    def test_no_output_is_one_empty_page(self) -> None:
        self.assertEqual(cs_clock.split_pages(""), [""])

    def test_ocr_argv_prefixes_leading_dash_and_tesseract_rejects_newlines(
        self,
    ) -> None:
        argv = cs_clock.ocr_argv("tesseract", "-weird/crop_list.txt")
        self.assertEqual(argv[1], "./-weird/crop_list.txt")
        with self.assertRaises(UsageError):
            cs_clock._tesseract(
                "tesseract",
                Path("bad\npath"),
                10.0,
                [np.zeros((2, 2), dtype=np.uint8)],
            )


# A fake tesseract that reads its list file and prints one page per listed image, the
# pages joined by form feeds as tesseract does. Page k is TEXTS[k] (cycling), and each
# call's argv is logged beside the list file.
_TESSERACT_PAGES = """\
import json, os, sys
with open(sys.argv[1]) as f:
    names = [line.strip() for line in f if line.strip()]
with open(os.path.join(os.path.dirname(sys.argv[1]), "tesseract.log"), "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
texts = {texts!r}
pages = [texts[i % len(texts)] for i, _ in enumerate(names)]
sys.stdout.write("\\f".join(pages) + {tail!r})
"""

BOX = StampBox(29, 391, 206, 70, level=float(fx.LEVEL))
#: Two crops' lines, time over date: too few to train on, so tesseract's reads stand.
LINES = ["3:41:07PM", "JUN 14 1997"]


def _planes(count: int) -> Iterator[tuple[float, np.ndarray]]:
    """`count` stamp crops as iter_planes yields them, each showing LINES."""
    crop = fx.render(LINES)
    for i in range(count):
        yield i / cs_clock.READ_FPS, crop


class ReadClockTests(_fakes.FakeToolsCase):
    def _read(
        self, count: int, *, texts: tuple[str, ...] = tuple(LINES), tail: str = ""
    ) -> tuple[ClockReading, ...]:
        self._fake("tesseract", _TESSERACT_PAGES.format(texts=list(texts), tail=tail))
        with mock.patch.object(
            cs_clock.cs_frames, "iter_planes", return_value=_planes(count)
        ) as planes:
            got = cs_clock.read_clock(TAPE, FACTS, BOX, self.scratch)
        self.planes_kw = planes.call_args.kwargs
        return got

    def _argv(self) -> list[list[str]]:
        lines = (self.scratch / "tesseract.log").read_text().splitlines()
        return [json.loads(line) for line in lines]

    def test_one_reading_per_crop_at_read_fps_parsed_from_tesseract(self) -> None:
        got = self._read(2)
        self.assertEqual([r.t for r in got], [0.0, 0.5])
        self.assertEqual(got[1].stamp, datetime(1997, 6, 14, 15, 41, 7))
        self.assertEqual(got[1].text, "3:41:07PM\nJUN 14 1997")

    def test_each_reading_keeps_the_time_its_frame_was_streamed_at(self) -> None:
        # t comes from iter_planes, never recomputed from the crop's index.
        planes = [(t, g) for (_, g), t in zip(_planes(2), (0.25, 0.9), strict=True)]
        self._fake("tesseract", _TESSERACT_PAGES.format(texts=LINES, tail=""))
        with mock.patch.object(
            cs_clock.cs_frames, "iter_planes", return_value=iter(planes)
        ):
            got = cs_clock.read_clock(TAPE, FACTS, BOX, self.scratch)
        self.assertEqual([r.t for r in got], [0.25, 0.9])

    def test_the_crop_is_streamed_gray_at_source_size(self) -> None:
        self._read(1)
        kw = self.planes_kw
        self.assertEqual(
            (kw["fps"], kw["width"], kw["height"], kw["pix_fmt"]),
            (cs_clock.READ_FPS, 206, 70, "gray"),
        )
        self.assertEqual(kw["crop"], (206, 70, 29, 391))
        self.assertEqual(kw["timeout"], 120.0)

    def test_every_line_is_one_listed_image_read_in_one_psm_7_call(self) -> None:
        self._read(2)
        listed = (self.scratch / "crop_list.txt").read_text().splitlines()
        self.assertEqual(
            listed, [str(self.scratch / f"line_{n:06d}.pgm") for n in (1, 2, 3, 4)]
        )
        self.assertTrue(Path(listed[0]).read_bytes().startswith(b"P5\n"))
        [argv] = self._argv()
        self.assertEqual(
            argv,
            [str(self.scratch / "crop_list.txt"), "stdout", "--psm", "7",
             "-c", f"tessedit_char_whitelist={cs_clock.OCR_WHITELIST}"],
        )  # fmt: skip

    def test_the_whitelist_is_the_stamp_characters_and_a_space(self) -> None:
        self.assertEqual(cs_clock.OCR_WHITELIST, "0123456789:.-ABCDEFGJLMNOPRSTUVY ")

    def test_the_log_says_which_reader_ran(self) -> None:
        self._read(2)
        log = (self.scratch / cs_clock.LOG_NAME).read_text()
        self.assertIn("reader: tesseract fallback", log)

    def test_one_trailing_separator_is_tolerated(self) -> None:
        self.assertEqual(len(self._read(2, tail="\f")), 2)

    def test_a_page_count_that_does_not_match_is_refused(self) -> None:
        with self.assertRaisesRegex(ProcessError, "5 pages for 4 crops"):
            self._read(2, tail="\fextra")

    def test_no_crops_run_no_tesseract(self) -> None:
        self._fake("tesseract", "raise SystemExit(3)")
        with mock.patch.object(
            cs_clock.cs_frames, "iter_planes", return_value=_planes(0)
        ):
            self.assertEqual(cs_clock.read_clock(TAPE, FACTS, BOX, self.scratch), ())
        self.assertIn("crops: 0", (self.scratch / cs_clock.LOG_NAME).read_text())

    def test_tesseract_gets_a_duration_scaled_timeout(self) -> None:
        long_tape = ProbeFacts(900.0, 29.97, FRAME_W, FRAME_H, True)
        with (
            mock.patch.object(cs_clock.cs_proc, "run_bounded") as run,
            mock.patch.object(
                cs_clock.cs_frames, "iter_planes", return_value=_planes(1)
            ),
            mock.patch.object(
                cs_clock.cs_proc, "require_tool", side_effect=lambda n: n
            ),
        ):
            run.return_value.stdout = "\f".join(LINES)
            cs_clock.read_clock(TAPE, long_tape, BOX, self.scratch)
        argv, timeout = run.call_args.args
        self.assertEqual(argv[0], "tesseract")
        self.assertEqual(timeout, 900.0)

    def test_missing_tesseract_is_named_before_any_decoding(self) -> None:
        with mock.patch.object(cs_clock.cs_frames, "iter_planes") as planes:
            with self.assertRaisesRegex(MissingToolError, "tesseract"):
                cs_clock.read_clock(TAPE, FACTS, BOX, self.scratch)
        planes.assert_not_called()


# How far inside a recording a reading must sit to be scored: one source frame. A slot
# holds the latest frame at or before its t, so only a reading within a
# frame of a junction can show the neighbor's last frame.
LIVE_EDGE_S = cs_synth.DEFAULT_FPS_DEN / cs_synth.DEFAULT_FPS_NUM
LIVE_READ_RATE_MIN = 0.8
LIVE_TOLERANCE_S = 1.0


def _truth_moment(truth: dict[str, object], t: float) -> datetime | None:
    """The stamp truth shows at `t`: a rec segment's epoch plus the time elapsed in it."""
    segments = truth["segments"]
    assert isinstance(segments, list)
    for seg in segments:
        inside = seg["start"] + LIVE_EDGE_S <= t <= seg["end"] - LIVE_EDGE_S
        if seg["kind"] == "rec" and seg["epoch"] is not None and inside:
            return datetime.fromisoformat(seg["epoch"]) + timedelta(
                seconds=t - seg["start"]
            )
    return None


@unittest.skipIf(
    shutil.which("ffmpeg") is None or shutil.which("tesseract") is None,
    "ffmpeg and tesseract are needed for a live read",
)
class ClockLiveTests(unittest.TestCase):
    # One tape, located and read once, serves every assertion.
    box: StampBox | None
    scored: list[bool]
    days: list[bool]
    log: str

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(
                out, cs_synth.DEFAULT_RECIPE, width=FRAME_W, height=FRAME_H
            )
            truth = json.loads(out.with_suffix(".truth.json").read_text())
            facts = ProbeFacts(truth["duration"], 29.97, FRAME_W, FRAME_H, True)
            scratch = Path(tmp) / "scratch"
            cls.box = cs_locate.locate_stamp(out, facts, scratch)
            cls.scored, cls.days, cls.log = [], [], ""
            if cls.box is None:
                return
            for reading in cs_clock.read_clock(out, facts, cls.box, scratch):
                expected = _truth_moment(truth, reading.t)
                if expected is not None:
                    off = None if reading.stamp is None else reading.stamp - expected
                    cls.scored.append(
                        off is not None and abs(off.total_seconds()) <= LIVE_TOLERANCE_S
                    )
                    cls.days.append(reading.day == expected.date())
            cls.log = (scratch / cs_clock.LOG_NAME).read_text()

    def test_the_stamp_is_found_in_the_bottom_left_quarter(self) -> None:
        assert self.box is not None
        self.assertLessEqual(self.box.x + self.box.w, FRAME_W // 2)
        self.assertGreaterEqual(self.box.y, FRAME_H // 2)

    def test_most_readings_inside_recordings_match_the_truth(self) -> None:
        self.assertTrue(self.scored)
        rate = sum(self.scored) / len(self.scored)
        self.assertGreaterEqual(rate, LIVE_READ_RATE_MIN, f"read rate {rate:.2f}")
        days = sum(self.days) / len(self.days)
        self.assertGreaterEqual(days, LIVE_READ_RATE_MIN, f"day rate {days:.2f}")

    def test_the_tapes_own_templates_read_it(self) -> None:
        self.assertIn("reader: templates", self.log)


if __name__ == "__main__":
    unittest.main()
