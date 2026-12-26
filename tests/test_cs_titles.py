"""Tests for cs_titles: the sample times, the line filter, reading titles through fake
ffmpeg and tesseract, and a live tesseract read of a title drawn on synthetic frames."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_titles  # noqa: E402 - import follows the sys.path bootstrap above
from cs_categorize_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    ClipSource,
    TitleRead,
)
from cs_errors import ProcessError  # noqa: E402 - import follows the sys.path bootstrap above

FRAME_W, FRAME_H = 320, 240
#: The stamp box the masking tests black out, as (x, y, w, h).
BOX = (200, 180, 100, 40)
WHITE = 255


def _clip(
    path: Path, duration: float, box: tuple[int, int, int, int] | None
) -> ClipSource:
    """A clip spanning `duration` seconds from 100 s into its tape."""
    return ClipSource(path, "tape", "Tape", 1, 100.0, 100.0 + duration, box)


class SampleTimesTests(unittest.TestCase):
    def test_a_long_clip_gets_half_in_the_window_and_half_after(self) -> None:
        times = cs_titles.sample_times(90.5)
        self.assertEqual(len(times), cs_titles.SAMPLES)
        half = cs_titles.SAMPLES // 2
        head = [t for t in times if t < cs_titles.TITLE_WINDOW_S]
        self.assertEqual(len(head), half)
        self.assertEqual(times, (1.25, 3.75, 6.25, 8.75, 20.0, 40.0, 60.0, 80.0))

    def test_a_clip_inside_the_window_gets_only_the_window_half(self) -> None:
        self.assertEqual(cs_titles.sample_times(4.5), (0.5, 1.5, 2.5, 3.5))

    def test_a_clip_barely_over_the_window_keeps_a_tail_margin(self) -> None:
        # Clips just over TITLE_WINDOW_S must not pack tail seeks into the last few
        # milliseconds where the video stream can end before container duration.
        for duration in (10.01, 10.12, 10.5):
            with self.subTest(duration=duration):
                times = cs_titles.sample_times(duration)
                self.assertEqual(len(times), cs_titles.SAMPLES // 2)
                self.assertTrue(
                    all(t <= duration - cs_titles.TAIL_MARGIN_S for t in times)
                )

    def test_a_clip_exactly_the_window_long_gets_only_the_window_half(self) -> None:
        self.assertEqual(
            len(cs_titles.sample_times(cs_titles.TITLE_WINDOW_S)),
            cs_titles.SAMPLES // 2,
        )

    def test_a_zero_length_negative_or_non_finite_clip_gets_none(self) -> None:
        for duration in (0.0, -3.0, float("nan"), float("inf"), float("-inf")):
            self.assertEqual(cs_titles.sample_times(duration), ())

    def test_a_very_short_clip_gets_fewer_distinct_times_before_its_end(self) -> None:
        # Times are whole milliseconds, so a 3 ms clip has room for only three.
        self.assertEqual(cs_titles.sample_times(0.003), (0.0, 0.001, 0.002))
        tiny = 5e-324  # the least positive float: every time floors onto 0
        self.assertEqual(cs_titles.sample_times(tiny), (0.0,))

    @given(st.floats(min_value=0.0, max_value=1e9, allow_nan=False))
    def test_fuzz_sample_times(self, duration: float) -> None:
        times = cs_titles.sample_times(duration)
        self.assertEqual(list(times), sorted(set(times)))
        self.assertLessEqual(len(times), cs_titles.SAMPLES)
        self.assertTrue(all(0.0 <= t < duration for t in times))
        if duration > 2 * cs_titles.TAIL_MARGIN_S:
            self.assertTrue(all(t <= duration - cs_titles.TAIL_MARGIN_S for t in times))


class FoldTests(unittest.TestCase):
    def test_case_and_spaces_fold_away(self) -> None:
        self.assertEqual(cs_titles.fold("  Happy\t BIRTHDAY  "), "happy birthday")


class StampLikeTests(unittest.TestCase):
    def test_dates_and_times_are_stamp_like(self) -> None:
        for line in ("JUN 14 1997", "12/25/1998", "5:59:30 PM", "AM 10:30"):
            with self.subTest(line=line):
                self.assertTrue(cs_titles.is_stamp_like(line))

    def test_a_stamp_alone_is_stamp_like(self) -> None:
        for line in ("JUN 14 1997", "3:41PM", "06/14/1997"):
            with self.subTest(line=line):
                self.assertTrue(cs_titles.is_stamp_like(line))

    def test_a_title_holding_a_date_or_time_is_not_stamp_like(self) -> None:
        for line in ("CHRISTMAS DEC 25 1997", "PARTY 7:30 PM"):
            with self.subTest(line=line):
                self.assertFalse(cs_titles.is_stamp_like(line))

    def test_a_date_and_a_time_together_are_both_removed(self) -> None:
        self.assertTrue(cs_titles.is_stamp_like("JUN 14 1997 3:41 PM"))
        self.assertFalse(cs_titles.is_stamp_like("BEACH JUN 14 1997 3:41 PM"))

    def test_digits_and_separators_alone_are_stamp_like(self) -> None:
        for line in ("12 25", "1-2-3", "99.", " 7 "):
            with self.subTest(line=line):
                self.assertTrue(cs_titles.is_stamp_like(line))

    def test_words_and_empty_lines_are_not(self) -> None:
        for line in ("HAPPY BIRTHDAY", "CHRISTMAS 1997", "", " - ", "ROOM 12"):
            with self.subTest(line=line):
                self.assertFalse(cs_titles.is_stamp_like(line))


class KeepLinesTests(unittest.TestCase):
    def test_a_title_in_two_frames_is_kept_in_its_first_spelling(self) -> None:
        reads = ["Happy Birthday\nJUN 14 1997\n", "x\n\nHAPPY  birthday\f", ""]
        self.assertEqual(cs_titles.keep_lines(reads), ("Happy Birthday",))

    def test_a_line_in_one_frame_only_is_dropped(self) -> None:
        self.assertEqual(cs_titles.keep_lines(["OUR TRIP\nBEACH", "BEACH"]), ("BEACH",))

    def test_a_line_twice_in_one_frame_counts_once(self) -> None:
        self.assertEqual(cs_titles.keep_lines(["BEACH\nbeach", "SAND"]), ())

    def test_short_and_stamp_like_lines_are_dropped(self) -> None:
        reads = ["AB 1\n12:30 PM\nOK", "AB 1\n12:30 PM\nOK"]
        self.assertEqual(cs_titles.keep_lines(reads), ())

    def test_lines_keep_first_seen_order(self) -> None:
        reads = ["ZEBRA\nAPPLE", "APPLE", "ZEBRA"]
        self.assertEqual(cs_titles.keep_lines(reads), ("ZEBRA", "APPLE"))

    @given(
        st.lists(st.text(alphabet="aAbBJUNP :./0179\n\f\t", max_size=30), max_size=6)
    )
    def test_fuzz_keep_lines(self, reads: list[str]) -> None:
        kept = cs_titles.keep_lines(reads)
        lines = {line.strip() for read in reads for line in read.splitlines()}
        self.assertTrue(set(kept) <= lines)
        self.assertEqual(len({cs_titles.fold(k) for k in kept}), len(kept))


# A fake ffmpeg: copies the frame file named by the `-ss` time's position in FRAMES into
# its output, and logs its argv. The JSON config sits beside the bin folder.
_FAKE_FFMPEG = """\
import json, shutil, sys
from pathlib import Path
cfg = json.loads((Path(sys.argv[0]).parent.parent / "cfg.json").read_text())
with open(cfg["log"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if cfg.get("ffmpeg_fail"):
    sys.stderr.write("ffmpeg broke")
    sys.exit(1)
out = sys.argv[-1].removeprefix("file:")
if Path(out).exists():
    sys.exit(3)
calls = sum(1 for _ in open(cfg["log"])) - 1
frames = cfg["frames"]
if calls < len(frames) and frames[calls]:
    shutil.copyfile(frames[calls], out)
"""

# A fake tesseract: prints the next read from READS, and keeps a copy of each image.
_FAKE_TESSERACT = """\
import json, shutil, sys
from pathlib import Path
cfg = json.loads((Path(sys.argv[0]).parent.parent / "cfg.json").read_text())
seen = Path(cfg["seen"])
n = len(list(seen.iterdir()))
shutil.copyfile(sys.argv[1], seen / f"{n:02d}.png")
if sys.argv[2:] != ["stdout"]:
    sys.exit(4)
sys.stdout.write(cfg["reads"][n])
"""


def _write_frame(path: Path) -> Path:
    """A plain white frame as a PNG at `path`."""
    cv2.imwrite(str(path), np.full((FRAME_H, FRAME_W, 3), WHITE, np.uint8))
    return path


class MaskTests(unittest.TestCase):
    """The stamp box is clipped to the frame before it is painted."""

    @staticmethod
    def _masked(box: tuple[int, int, int, int]) -> np.ndarray:
        """Which pixels of a white 4 by 6 frame `box` paints black, as 0s and 1s."""
        frame = np.full((4, 6, 3), 255, np.uint8)
        return (cs_titles._mask(frame, box)[:, :, 0] == 0).astype(np.uint8)

    def test_a_huge_box_paints_only_the_frame(self) -> None:
        want = np.zeros((4, 6), np.uint8)
        want[0, :] = 1
        np.testing.assert_array_equal(self._masked((0, 0, 2**40, 1)), want)

    def test_a_box_hanging_off_the_left_paints_its_inside_part(self) -> None:
        want = np.zeros((4, 6), np.uint8)
        want[1:3, 0:2] = 1
        np.testing.assert_array_equal(self._masked((-2, 1, 4, 2)), want)

    def test_a_box_wholly_outside_paints_nothing(self) -> None:
        for box in ((6, 0, 2, 2), (0, 4, 2, 2), (-5, 0, 5, 2), (-9, 0, 5, 2)):
            with self.subTest(box=box):
                self.assertFalse(self._masked(box).any())


class ReadTitlesTests(_fakes.FakeToolsCase):
    def setUp(self) -> None:
        super().setUp()
        self._fake("ffmpeg", _FAKE_FFMPEG)
        self._fake("tesseract", _FAKE_TESSERACT)
        self.frame = _write_frame(self.tmp / "white.png")
        self.seen = self.tmp / "seen"
        self.seen.mkdir()
        self.log = self.tmp / "ffmpeg.log"
        self.clip = self.tmp / "-clip.mp4"

    def _run(
        self,
        reads: list[str],
        box: tuple[int, int, int, int] | None = BOX,
        frames: list[str] | None = None,
        **extra: object,
    ) -> TitleRead:
        """Read titles from a 4 s clip whose frames OCR as `reads`."""
        cfg = {
            "log": str(self.log), "seen": str(self.seen), "reads": reads,
            "frames": [str(self.frame)] * len(reads) if frames is None else frames,
            **extra,
        }  # fmt: skip
        (self.tmp / "cfg.json").write_text(json.dumps(cfg), newline="\n")
        return cs_titles.read_titles(
            _clip(self.clip, 4.5, box),
            ffmpeg=str(_fakes.fake_tool_path(self.bin, "ffmpeg")),
            tesseract=str(_fakes.fake_tool_path(self.bin, "tesseract")),
            scratch=self.scratch,
        )

    def _first_ocr_image(self) -> np.ndarray:
        """The first image the fake tesseract was handed, in gray."""
        image = cv2.imread(str(self.seen / "00.png"), cv2.IMREAD_GRAYSCALE)
        assert image is not None  # the fake copied every image it was given
        return image

    def _argvs(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_a_recurring_title_is_read(self) -> None:
        got = self._run(["HAPPY BIRTHDAY\n", "Happy Birthday\nJUN 1 1997", "", "x"])
        self.assertEqual(got, TitleRead(("HAPPY BIRTHDAY",), "read"))

    def test_ffmpeg_seeks_each_time_to_one_frame_with_file_protocol(self) -> None:
        self._run(["", "", "", ""])
        argvs = self._argvs()
        self.assertEqual(
            [a[a.index("-ss") + 1] for a in argvs], ["0.500", "1.500", "2.500", "3.500"]
        )
        for argv in argvs:
            self.assertLess(argv.index("-ss"), argv.index("-i"))
            self.assertEqual(argv[argv.index("-i") + 1], f"file:{self.clip}")
            self.assertEqual(argv[argv.index("-frames:v") + 1], "1")
            self.assertIn("-n", argv)
            self.assertTrue(argv[-1].startswith(f"file:{self.scratch}"))

    def test_every_grab_reads_the_clip_as_mp4_whatever_it_holds(self) -> None:
        # Unforced, ffmpeg sniffs the content: an ffconcat script named `.mp4` would
        # be read as one, pulling in a file categorize never listed.
        self._run(["", "", "", ""])
        for argv in self._argvs():
            at = argv.index("-i")
            self.assertEqual(argv[at - 2 : at], ["-f", "mp4"])

    def test_the_stamp_box_is_blacked_out_before_ocr(self) -> None:
        self._run(["", "", "", ""])
        image = self._first_ocr_image()
        x, y, w, h = BOX
        self.assertEqual(int(image[y : y + h, x : x + w].max()), 0)
        for outside in (
            image[:y, :],
            image[:, :x],
            image[y + h :, :],
            image[:, x + w :],
        ):
            self.assertGreater(outside.size, 0)
            self.assertEqual(int(outside.min()), WHITE)

    def test_without_a_stamp_box_the_frame_goes_to_ocr_unmasked(self) -> None:
        self._run(["", "", "", ""], box=None)
        image = self._first_ocr_image()
        self.assertEqual(int(image.min()), WHITE)

    def test_no_kept_line_is_none(self) -> None:
        self.assertEqual(self._run(["ONE", "TWO", "", ""]), TitleRead((), "none"))

    def test_a_zero_length_clip_runs_nothing_and_is_none(self) -> None:
        got = cs_titles.read_titles(
            _clip(self.clip, 0.0, BOX), ffmpeg="ffmpeg", tesseract="tesseract",
            scratch=self.scratch,
        )  # fmt: skip
        self.assertEqual(got, TitleRead((), "none"))
        self.assertFalse(self.log.exists())

    def test_a_scratch_that_is_a_file_fails_the_read(self) -> None:
        self.scratch.parent.mkdir(parents=True)
        self.scratch.write_bytes(b"")
        got = self._run(["", "", "", ""])
        self.assertEqual((got.lines, got.status), ((), "failed"))
        # The reason ships in a text record: it names the scratch, never its folder.
        self.assertIn(f"'{self.scratch.name}'", got.detail)
        self.assertNotIn(str(self.scratch.parent), got.detail)

    def test_an_existing_ocr_file_fails_the_read_and_is_kept(self) -> None:
        self.scratch.mkdir(parents=True)
        (self.scratch / "ocr_00.png").write_bytes(b"keep")
        got = self._run(["", "", "", ""])
        self.assertEqual(got.status, "failed")
        self.assertIn("ocr_00.png", got.detail)
        self.assertEqual((self.scratch / "ocr_00.png").read_bytes(), b"keep")

    def test_an_ffmpeg_failure_fails_the_read_with_its_message(self) -> None:
        got = self._run(["", "", "", ""], ffmpeg_fail=True)
        self.assertEqual(got.status, "failed")
        self.assertEqual(got.lines, ())
        self.assertIn("ffmpeg broke", got.detail)

    def test_a_tesseract_failure_fails_the_read(self) -> None:
        self._fake("tesseract", "import sys\nsys.stderr.write('no ocr')\nsys.exit(2)\n")
        got = self._run(["", "", "", ""])
        self.assertEqual(got.status, "failed")
        self.assertIn("no ocr", got.detail)

    def test_a_frame_ffmpeg_did_not_write_fails_the_read(self) -> None:
        got = self._run(["", "", "", ""], frames=[str(self.frame), ""])
        self.assertEqual(got.status, "failed")
        self.assertIn("no frame", got.detail)
        self.assertIn("1.500", got.detail)


@unittest.skipIf(
    shutil.which("tesseract") is None, "tesseract is needed for a live read"
)
class TitlesLiveTests(unittest.TestCase):
    def test_a_drawn_title_comes_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = []
            for n in range(2):
                image = np.zeros((FRAME_H, FRAME_W, 3), np.uint8)
                cv2.putText(
                    image, "HAPPY BIRTHDAY", (20 + n * 4, 100),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (WHITE,) * 3, 2,
                )  # fmt: skip
                frames.append(root / f"frame{n}.png")
                cv2.imwrite(str(frames[-1]), image)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            # Copies the two frames in turn: the n-th call gets frame n mod 2.
            body = (
                "import shutil, sys\nfrom pathlib import Path\n"
                f"frames = {[str(f) for f in frames]!r}\n"
                "out = Path(sys.argv[-1].removeprefix('file:'))\n"
                f"counter = Path({str(root / 'calls')!r})\n"
                "n = len(counter.read_text()) if counter.exists() else 0\n"
                "counter.write_text('x' * (n + 1))\n"
                "shutil.copyfile(frames[n % 2], out)\n"
            )
            ffmpeg = _fakes.write_fake_tool(bin_dir, "ffmpeg", body)
            got = cs_titles.read_titles(
                _clip(root / "clip.mp4", 4.0, (0, 200, 60, 30)),
                ffmpeg=str(ffmpeg),
                tesseract=str(shutil.which("tesseract")),
                scratch=root / "scratch",
            )
        self.assertEqual(got, TitleRead(("HAPPY BIRTHDAY",), "read"))


class PublicFrameHelperTests(unittest.TestCase):
    """The grab, the mask, the spread, and the reason the scene caption shares."""

    def test_grab_frame_is_the_title_readers_bounded_grab(self) -> None:
        frame = np.zeros((2, 2, 3), np.uint8)
        with mock.patch.object(cs_titles, "_grab", return_value=frame) as grab:
            got = cs_titles.grab_frame("ff", Path("c.mp4"), 1.5, Path("o.png"))
        self.assertIs(got, frame)
        grab.assert_called_once_with("ff", Path("c.mp4"), 1.5, Path("o.png"))

    def test_mask_stamp_paints_the_box_black_and_nothing_else(self) -> None:
        image = np.full((4, 6, 3), 255, np.uint8)
        got = cs_titles.mask_stamp(image, (2, 1, 3, 2))
        self.assertTrue((got[1:3, 2:5] == 0).all())
        self.assertTrue((got[0] == 255).all())
        self.assertTrue((got[:, :2] == 255).all())

    def test_evenly_puts_each_time_in_its_slots_middle(self) -> None:
        self.assertEqual(cs_titles.evenly(1.0, 4.0, 2), [2.0, 4.0])

    def test_failure_detail_names_programs_and_files_but_no_folder(self) -> None:
        folder = Path(tempfile.gettempdir()).resolve() / "tapes"
        ffmpeg = str(folder / "bin" / "ffmpeg")
        exc = ProcessError(f"{ffmpeg} exited 1: {folder / 'c.mp4'}: Invalid data")
        source = _clip(folder / "c.mp4", 4.0, None)
        got = cs_titles.failure_detail(exc, source, (ffmpeg,), folder / "scratch")
        self.assertTrue(got.startswith("ffmpeg exited 1"), got)
        self.assertIn("c.mp4", got)
        self.assertNotIn(str(folder), got)

    def test_failure_detail_hides_the_extra_folders_it_is_given(self) -> None:
        models = Path("/Volumes/camsplit-test-card/models/ollama")
        exc = ProcessError(f"open {models / 'blobs' / 'sha256-ab'}: no such file")
        source = _clip(Path("c.mp4").absolute(), 4.0, None)
        scratch = Path(tempfile.gettempdir()) / "s"
        shown = cs_titles.failure_detail(exc, source, (), scratch)
        self.assertIn(str(models), shown)
        got = cs_titles.failure_detail(exc, source, (), scratch, (models,))
        self.assertEqual(got, f"open {Path('blobs') / 'sha256-ab'}: no such file")


if __name__ == "__main__":
    unittest.main()
