"""The demuxer whitelist against real ffmpeg: an ffconcat script is refused, tapes still read.

Skipped without ffmpeg and ffprobe. A file named `.mkv` whose contents are an `ffconcat`
script naming a real sibling clip is what a format detected from content would read as
a concat list; unwhitelisted, ffprobe reads it so (the fixture is proven live first), and
through cs_probe.input_args both probe and a frame read refuse it. A tiny real clip in
each container camsplit accepts (cs_evaluate.VIDEO_SUFFIXES) must still probe, and
still decode frames.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import cs_evaluate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_frames  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

#: A bound on each helper ffmpeg or ffprobe call, seconds.
LIVE_TIMEOUT_S = 120.0
HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
#: One second of test pattern and tone, small enough to write into every container.
_SOURCE = (
    "-f", "lavfi", "-i", "testsrc=d=1:s=160x120:r=25",
    "-f", "lavfi", "-i", "sine=d=1:r=48000", "-shortest",
)  # fmt: skip
#: DV takes only its own frame sizes and rates, so its clip is PAL DV.
_DV_SOURCE = (
    "-f", "lavfi", "-i", "testsrc=d=1:s=720x576:r=25",
    "-f", "lavfi", "-i", "sine=d=1:r=48000", "-shortest", "-target", "pal-dv",
)  # fmt: skip


def _ffmpeg(*args: str) -> None:
    """Run ffmpeg quietly with `args`, never overwriting."""
    cs_proc.run(["ffmpeg", "-v", "error", "-nostdin", "-n", *args], LIVE_TIMEOUT_S)


def _first_frame(path: Path) -> list[object]:
    """The first gray frame cs_frames reads of `path`, as a one-item list (or none)."""
    planes = cs_frames.iter_planes(
        path, fps=1.0, width=16, height=12, pix_fmt="gray", timeout=LIVE_TIMEOUT_S
    )
    return [next(planes, None)]


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for the live whitelist")
class WhitelistLiveTests(unittest.TestCase):
    tmp: ClassVar[Path]
    _dir: ClassVar[tempfile.TemporaryDirectory[str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._dir.name)
        for suffix in sorted(cs_evaluate.VIDEO_SUFFIXES):
            source = _DV_SOURCE if suffix == ".dv" else _SOURCE
            _ffmpeg(*source, cs_proc.ffmpeg_file(cls.tmp / f"clip{suffix}"))
        (cls.tmp / "concat.mkv").write_bytes(b"ffconcat version 1.0\nfile clip.mp4\n")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    def test_the_script_is_read_as_a_concat_list_without_the_whitelist(self) -> None:
        argv = [
            "ffprobe", "-v", "error", "-show_entries", "format=format_name",
            "-of", "csv=p=0", cs_proc.ffmpeg_file(self.tmp / "concat.mkv"),
        ]  # fmt: skip
        self.assertEqual(cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.strip(), "concat")

    def test_probe_refuses_an_ffconcat_script(self) -> None:
        with self.assertRaisesRegex(ProcessError, "exited"):
            cs_probe.probe(self.tmp / "concat.mkv")

    def test_a_frame_read_refuses_an_ffconcat_script(self) -> None:
        with self.assertRaisesRegex(ProcessError, "exited"):
            _first_frame(self.tmp / "concat.mkv")

    def test_a_clip_in_every_accepted_container_still_probes_and_reads(self) -> None:
        for suffix in sorted(cs_evaluate.VIDEO_SUFFIXES):
            with self.subTest(suffix=suffix):
                clip = self.tmp / f"clip{suffix}"
                facts = cs_probe.probe(clip)
                self.assertGreater(facts.duration, 0.5)
                self.assertTrue(facts.has_audio)
                self.assertIsNotNone(_first_frame(clip)[0])


if __name__ == "__main__":
    unittest.main()
