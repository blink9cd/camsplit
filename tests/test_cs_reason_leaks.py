"""No failure reason carries a piece of a folder path, however the stderr tail was cut.

cs_proc keeps only the last STDERR_TAIL_CHARS of a program's stderr, so with a deep
enough folder the tail begins partway through a path, where no whole folder is left to
match. Each case here feeds clean's and compare's reason builders what ffmpeg 9 and
ffprobe 9 really print, over a sweep of folder lengths that puts the cut at every point
of the path, and asserts no reason holds any run of the folder's characters. The live
cases run the real ffprobe, skipped without it.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_clean_run  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_cli  # noqa: E402 - same bootstrap
import cs_names  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_clean import CleanSettings  # noqa: E402 - same bootstrap
from cs_compare import Excerpt  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

FFMPEG, FFPROBE = "/opt/bin/ffmpeg", "/opt/bin/ffprobe"
CLIP = "tape_clip01.mp4"
#: The folder above the deep part: a space in it, so a cut path spans two words.
HEAD = Path(os.path.abspath("/area/qxowner/Vq Tapes"))
#: The longest padding component; a real file system caps one at 255 bytes.
PAD_COMPONENT = 120
#: A run of this many of a folder's characters in a reason is a leak.
WINDOW = 6
#: The folder lengths swept: from a tail that holds the whole path to one cut far in.
LENGTHS = range(150, 701)
HAS_FFPROBE = shutil.which("ffprobe") is not None
#: How a real ffprobe run is bounded, seconds.
LIVE_TIMEOUT_S = 60.0
EXCERPT = Excerpt(start=1.0, seconds=2.0, fps=30.0, width=720, height=480, frames=59)


def _run_folder(length: int) -> Path:
    """A run folder about `length` characters long, padded with `zk zk` components."""
    folder = HEAD
    while len(str(folder)) < length - len("/run-01"):
        room = length - len("/run-01") - len(str(folder)) - 1
        # Spaced, so a cut piece of it is short words textwrap would keep.
        folder /= " ".join(["zk"] * max(1, min(room, PAD_COMPONENT) // 3))
    return folder / "run-01"


def open_output_stderr(clip: Path, output: Path) -> str:
    """What ffmpeg 9 prints when it reads `clip` but cannot open `output`."""
    return (
        f"Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:{clip}':\n"
        "  Metadata:\n"
        "    major_brand     : isom\n"
        "  Duration: 00:00:12.00, start: 0.000000, bitrate: 92 kb/s\n"
        "  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), "
        "yuv420p(progressive), 720x480, 29.97 fps (default)\n"
        f"[out#0/mp4 @ 0x1] Error opening output file:{output}: Permission denied\n"
        f"Error opening output file file:{output}.\n"
        "Error opening output files: Permission denied\n"
    )


def probe_stderr(clip: Path, _output: Path) -> str:
    """What ffprobe 9 prints, on one line, for a clip that is not a video."""
    return f"file:{clip}: Invalid data found when processing input\n"


def exited(program: str, stderr: str) -> str:
    """The message cs_proc.run raises for `program` exiting 1 with `stderr`."""
    return f"{program} exited 1: {stderr[-cs_proc.STDERR_TAIL_CHARS :]}"


def leaks(reason: str, folders: Sequence[Path]) -> list[str]:
    """Every run of WINDOW characters of a folder's path that `reason` holds."""
    return sorted(
        {
            str(f)[i : i + WINDOW]
            for f in folders
            for i in range(len(str(f)) - WINDOW + 1)
            if str(f)[i : i + WINDOW] in reason
        }
    )


def _never_called(_clip: Path) -> ProbeFacts:
    """A prober the reason builders never call."""
    raise AssertionError("not called")


def _no_poster(
    _ffmpeg: str, _clip: Path, _duration: float, *, runner: cs_proc.Runner
) -> bool:
    """A poster attacher the reason builders never call."""
    return False


def clean_reason(clips: Path, message: str) -> str:
    """The reason clean records for its first clip failing with `message`."""
    job = cs_clean_run._Job(
        FFMPEG, FFPROBE, CleanSettings(), clips.parent / "clean", cs_proc.run,
        _never_called, _no_poster,
    )  # fmt: skip
    reason = cs_clean_run._failed(job, clips / CLIP, cs_clean_run._Progress(), message)
    return reason.reason or ""


def compare_reason(clips: Path, message: str) -> str:
    """The reason compare records for a variant failing with `message`."""
    folder = clips.parent / "tape_clip01" / "compare"
    job = cs_compare_cli._Job(
        FFMPEG, FFPROBE, clips / CLIP, EXCERPT, (15,), folder, cs_proc.run, float
    )
    return cs_compare_cli._reason(job, ProcessError(message))


class CutTailTests(unittest.TestCase):
    def _sweep(self, program: str, stderr: Callable[[Path, Path], str]) -> None:
        """Every length, through clean's and compare's reasons, leaks nothing."""
        for length in LENGTHS:
            run = _run_folder(length)
            clips = run / "clips"
            for name, build, output in [
                ("clean", clean_reason, run / "clean" / "tape_clip01.part.mp4"),
                ("compare", compare_reason, run / "tape_clip01" / "compare" / "s.png"),
            ]:
                message = exited(program, stderr(clips / CLIP, output))
                reason = build(clips, message)
                with self.subTest(length=length, caller=name):
                    self.assertEqual(leaks(reason, [run]), [], reason)
                    for below in ("/clips", "/clean", "/compare"):
                        self.assertNotIn(below, reason)

    def test_a_cut_open_output_error_leaks_no_folder(self) -> None:
        self._sweep(FFMPEG, open_output_stderr)

    def test_a_cut_single_ffprobe_line_leaks_no_folder(self) -> None:
        self._sweep(FFPROBE, probe_stderr)

    def test_a_cut_line_through_an_unknown_folder_loses_its_path(self) -> None:
        # A path no folder names is still cut off, up to its first separator.
        tail = (
            "x" * 590
            + f" {os.path.abspath('/elsewhere/deep/thing.mp4')}: Invalid data\n"
        )
        reason = clean_reason(
            Path(os.path.abspath("/other/clips")), exited(FFPROBE, tail)
        )
        self.assertEqual(reason, "ffprobe exited 1: Invalid data")


class ControlCharacterTests(unittest.TestCase):
    def test_a_folder_ffprobe_prints_with_question_marks_is_cut(self) -> None:
        # ffprobe 9 prints bytes 0x01-0x07 and 0x0e-0x1f as `?`; this is its real line.
        clips = Path(os.path.abspath("/area/Tape\x1b[31m\x07 Box/clips"))
        logged = str(clips).replace("\x1b", "?").replace("\x07", "?")
        message = exited(FFPROBE, f"file:{logged}{os.sep}{CLIP}: Invalid\n")
        self.assertEqual(
            clean_reason(clips, message), f"ffprobe exited 1: {CLIP}: Invalid"
        )

    def test_a_folder_holding_characters_ffprobe_passes_on_is_cut(self) -> None:
        # Backspace to carriage return, DEL and C1 reach stderr as they are.
        clips = Path(os.path.abspath("/area/Tape\x7f\x85\x08 Box/clips"))
        message = exited(FFPROBE, f"file:{clips / CLIP}: Invalid\n")
        self.assertEqual(
            clean_reason(clips, message), f"ffprobe exited 1: {CLIP}: Invalid"
        )


@unittest.skipUnless(HAS_FFPROBE, "needs ffprobe on PATH")
class LiveProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def _probe_error(self, clips: Path) -> str:
        """What the real ffprobe raises, through cs_proc, for a junk clip in `clips`."""
        clips.mkdir(parents=True)
        (clips / CLIP).write_bytes(b"not a video")
        with self.assertRaises(ProcessError) as caught:
            cs_probe.probe(clips / CLIP)
        return str(caught.exception)

    def test_a_folder_holding_escape_and_bell_is_cut_from_real_output(self) -> None:
        clips = self.tmp / "Tape\x1b\x07 Box" / "clips"
        message = self._probe_error(clips)
        self.assertIn("Tape?? Box", message)  # ffprobe's own spelling of the folder
        hidden = cs_names.hide_folders(message, [clips, clips.parent])
        self.assertNotIn("Box", hidden)
        self.assertIn(f"\n{CLIP}: Invalid data found", hidden)

    def test_a_folder_too_deep_for_the_tail_is_cut_from_real_output(self) -> None:
        deep = self.tmp / "Vq Tapes" / ("zk " * 80) / ("zk " * 80) / ("zk " * 40)
        reason = clean_reason(deep / "clips", self._probe_error(deep / "clips"))
        self.assertGreater(len(str(deep)), cs_proc.STDERR_TAIL_CHARS)
        self.assertEqual(leaks(reason, [deep]), [], reason)
        self.assertIn(f"{CLIP}: Invalid data found", reason)


if __name__ == "__main__":
    unittest.main()
