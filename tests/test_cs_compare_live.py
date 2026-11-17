"""The live compare runs: synthetic clips, compared through camsplit.main by real ffmpeg.

Skipped without ffmpeg and ffprobe. One run serves most assertions: a synthetic tape,
aged by ffmpeg, compared over a 1 s excerpt at a small size with a fast denoiser, the
`null` filter (whose stills must be the unfiltered ones, pixel for pixel), two filters
that change the frame rate, one that halves the width and one that halves the height,
the last four of which must fail and leave nothing behind. A second, tiny clip carries 1 s
of video and 2 s of audio, so an excerpt past its video's end must be refused cleanly. A
third run compares over a --baseline that doubles the frames and halves the width.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import cs_area  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_recipe import parse_recipe  # noqa: E402 - same bootstrap

W, H = 160, 120
RECIPE = '[{"kind": "rec", "seconds": 2, "epoch": "1997-06-14T15:41:07"}]'
#: What ages the synthetic tape: grain in every plane, the chroma shifted right, and a
#: gray band of head-switching noise along the bottom.
AGE_FILTER = (
    "noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,"
    "chromashift=cbh=3:crh=3,"
    "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill"
)
VARIANTS = [
    {"name": "soft", "filter": "hqdn3d=4:3:6:4.5"},
    {"name": "null", "filter": "null"},
    {"name": "rate", "filter": "fps=10"},
    {"name": "double", "filter": "fps=60"},
    {"name": "wide", "filter": "crop=iw/2:ih"},
    {"name": "flat", "filter": "crop=iw:ih/2"},
]
PASSING, FAILING = ("soft", "null"), ("rate", "double", "wide", "flat")
#: A bound on each helper ffmpeg or ffprobe call, seconds.
LIVE_TIMEOUT_S = 120.0
HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _size(path: Path) -> tuple[int, int]:
    """The first video stream's width and height, as ffprobe reads them."""
    argv = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0",
        cs_proc.ffmpeg_file(path),
    ]  # fmt: skip
    width, height = cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.strip().split(",")
    return int(width), int(height)


def _pixels_md5(png: Path) -> str:
    """The MD5 of `png`'s decoded RGB pixels, so two encodings of one picture compare."""
    argv = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", cs_proc.ffmpeg_file(png),
        "-pix_fmt", "rgb24", "-f", "md5", "-",
    ]  # fmt: skip
    return cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.strip()


def _ffmpeg(*args: str) -> None:
    """Run ffmpeg quietly with `args`, never overwriting."""
    cs_proc.run(["ffmpeg", "-v", "error", "-nostdin", "-n", *args], LIVE_TIMEOUT_S)


def _aged_clip(tmp: Path) -> Path:
    """A synthetic tape under `tmp`'s area/inputs, aged by AGE_FILTER into aged.mp4."""
    inputs = tmp / "area" / "inputs"
    inputs.mkdir(parents=True)
    tape = cs_synth_write.write_tape(
        inputs / "tape.mp4", parse_recipe(RECIPE), width=W, height=H
    )
    aged = inputs / "aged.mp4"
    _ffmpeg("-i", cs_proc.ffmpeg_file(tape), "-vf", AGE_FILTER, "-an",
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            cs_proc.ffmpeg_file(aged))  # fmt: skip
    return aged


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class CompareLiveTests(unittest.TestCase):
    tmp: ClassVar[Path]
    code: ClassVar[int]
    out: ClassVar[str]
    folder: ClassVar[Path]
    unchanged: ClassVar[bool]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        aged = _aged_clip(cls.tmp)
        before = cs_area.fingerprint(aged)
        cls.code, cls.out, _ = _cli_case.run_main(
            ["compare", "--input", str(aged), "--seconds", "1", "--stills", "2",
             "--variants", json.dumps(VARIANTS)]
        )  # fmt: skip
        cls.unchanged = cs_area.fingerprint(aged) == before
        cls.folder = cls.tmp.resolve() / "area" / "work" / "aged" / "compare"

    def test_each_failing_filter_fails_with_a_one_line_reason(self) -> None:
        self.assertEqual(self.code, 1)
        lines = self.out.splitlines()
        self.assertTrue(lines[0].startswith("OK soft ("), lines)
        self.assertTrue(lines[1].startswith("OK null ("), lines)
        # At a third of the frames, fps=10 leaves the second still's pick unreached, so
        # ffmpeg itself refuses; at twice as many, fps=60 reaches both picks and only
        # the frame count shows it.
        self.assertRegex(lines[2], r"^FAIL rate: ffmpeg exited \d+: ")
        self.assertRegex(
            lines[3],
            r"^FAIL double: the filter changed the frame count: the side-by-side video "
            r"holds \d+ frames where the excerpt has \d+$",
        )
        self.assertRegex(lines[4], r"^FAIL wide: the filter changed the picture's size")
        # hstack refuses the halved height; the reason is the size that broke it.
        self.assertEqual(
            lines[5],
            "FAIL flat: the filter changed the picture's size: the filtered picture is "
            f"{W}x{H // 2}, not {W}x{H}",
        )
        self.assertEqual(lines[6], f"-> {self.folder}")
        for line in lines[2:6]:
            self.assertLessEqual(len(line), 220, line)

    def test_each_passing_video_is_the_two_pictures_side_by_side(self) -> None:
        for name in PASSING:
            with self.subTest(name=name):
                video = self.folder / "videos" / f"{name}.mp4"
                self.assertEqual(_size(video), (2 * W, H))
                self.assertGreater(cs_probe.probe(video).duration, 0.9)

    def test_every_still_is_the_clips_size(self) -> None:
        stills = sorted((self.folder / "stills").iterdir())
        self.assertEqual(
            [p.name for p in stills],
            ["null_01.png", "null_02.png", "original_01.png", "original_02.png",
             "soft_01.png", "soft_02.png"],
        )  # fmt: skip
        for still in stills:
            with self.subTest(still=still.name):
                self.assertEqual(_size(still), (W, H))

    def test_the_null_filters_stills_are_the_originals_pixel_for_pixel(self) -> None:
        # Proves the stills come off the filter's output before any encode.
        stills = self.folder / "stills"
        for n in ("01", "02"):
            with self.subTest(still=n):
                self.assertEqual(
                    _pixels_md5(stills / f"null_{n}.png"),
                    _pixels_md5(stills / f"original_{n}.png"),
                )
        self.assertNotEqual(
            _pixels_md5(stills / "soft_01.png"), _pixels_md5(stills / "original_01.png")
        )

    def test_the_failed_variants_left_no_file(self) -> None:
        left = [p for p in self.folder.rglob("*") if p.name.startswith(FAILING)]
        self.assertEqual(left, [])

    def test_the_clip_is_unchanged(self) -> None:
        self.assertTrue(self.unchanged)

    def test_the_page_names_every_variant_and_the_json_its_verdict(self) -> None:
        page = (self.folder / "compare.html").read_text(encoding="utf-8")
        for variant in VARIANTS:
            self.assertIn(variant["name"], page)
        doc = json.loads((self.folder / "compare.json").read_text(encoding="utf-8"))
        self.assertIn(
            doc["idet"]["verdict"], {"interlaced", "progressive", "undetermined"}
        )
        self.assertEqual(
            [v["status"] for v in doc["variants"]], ["OK", "OK", *["FAIL"] * 4]
        )


#: A baseline that doubles the frame rate (bwdif sending a frame per field) and halves
#: the width, so every check must hold against the baselined picture, not the clip.
BASELINE = "bwdif=mode=send_field:parity=auto:deint=all,crop=iw/2:ih"
BASED_VARIANTS = [{"name": "null", "filter": "null"}, VARIANTS[0]]


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class BaselineLiveTests(unittest.TestCase):
    code: ClassVar[int]
    folder: ClassVar[Path]
    doc: ClassVar[dict[str, object]]

    @classmethod
    def setUpClass(cls) -> None:
        tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        aged = _aged_clip(tmp)
        cls.code, _, _ = _cli_case.run_main(
            ["compare", "--input", str(aged), "--seconds", "1", "--stills", "2",
             "--baseline", BASELINE, "--variants", json.dumps(BASED_VARIANTS)]
        )  # fmt: skip
        cls.folder = tmp.resolve() / "area" / "work" / "aged" / "compare"
        cls.doc = json.loads((cls.folder / "compare.json").read_text(encoding="utf-8"))

    def test_every_variant_passes_on_the_baselined_picture(self) -> None:
        self.assertEqual(self.code, 0)
        self.assertEqual((self.doc["width"], self.doc["height"]), (W // 2, H))
        frames, fps = self.doc["frames"], self.doc["fps"]
        assert isinstance(frames, int) and isinstance(fps, float)
        # One frame per field: about twice the 1 s excerpt's frames at the clip's rate.
        self.assertGreater(frames, 1.8 * fps)
        for still in sorted((self.folder / "stills").iterdir()):
            with self.subTest(still=still.name):
                self.assertEqual(_size(still), (W // 2, H))
        self.assertEqual(_size(self.folder / "videos" / "soft.mp4"), (W, H))

    def test_the_unfiltered_stills_are_the_baselined_picture(self) -> None:
        # The null variant over the baseline is the baseline, pixel for pixel.
        stills = self.folder / "stills"
        for n in ("01", "02"):
            with self.subTest(still=n):
                self.assertEqual(
                    _pixels_md5(stills / f"null_{n}.png"),
                    _pixels_md5(stills / f"original_{n}.png"),
                )

    def test_the_record_names_the_baseline(self) -> None:
        baseline = self.doc["baseline"]
        assert isinstance(baseline, dict)
        self.assertEqual(baseline["filter"], BASELINE)
        page = (self.folder / "compare.html").read_text(encoding="utf-8")
        self.assertIn(BASELINE, page)


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class ShortVideoLiveTests(unittest.TestCase):
    def test_an_excerpt_past_the_videos_end_is_refused_cleanly(self) -> None:
        # The container's duration is the audio's 2 s; the video stops at 1 s.
        with tempfile.TemporaryDirectory() as tmp:
            inputs = Path(tmp) / "area" / "inputs"
            inputs.mkdir(parents=True)
            clip = inputs / "short.mp4"
            _ffmpeg("-f", "lavfi", "-i", f"testsrc=size={W}x{H}:rate=10:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264",
                    "-c:a", "aac", cs_proc.ffmpeg_file(clip))  # fmt: skip
            code, out, err = _cli_case.run_main(
                ["compare", "--input", str(clip), "--start", "1.5",
                 "--variants", '[{"name": "n", "filter": "null"}]']
            )  # fmt: skip
            self.assertEqual((code, out), (2, ""))
            self.assertIn("no video frame", err)
            self.assertNotIn("Traceback", err)
            self.assertFalse((Path(tmp) / "area" / "work").exists())


if __name__ == "__main__":
    unittest.main()
