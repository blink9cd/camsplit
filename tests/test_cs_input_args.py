"""Every read of a tape or clip carries cs_probe's demuxer whitelist ahead of its input.

ffmpeg and ffprobe, given no `-f`, read a file as whatever format its content says, so a
file holding an `ffconcat` script would read the files it lists. Each reader here builds
its argv through cs_probe.input_args, so the whitelist sits before the file it opens.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_audio  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean  # noqa: E402 - same bootstrap
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_compare  # noqa: E402 - same bootstrap
import cs_compare_audio  # noqa: E402 - same bootstrap
import cs_compare_baseline  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_frames  # noqa: E402 - same bootstrap
import cs_locate  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_report  # noqa: E402 - same bootstrap
import cs_titles  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from cs_compare import Excerpt  # noqa: E402 - same bootstrap
from cs_compare_audio import AudioExcerpt  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_plan import PlanClip  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

WHITELIST = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,dv"
TAPE, CLIP = Path("tape.mkv"), Path("clip.mp4")
FACTS = ProbeFacts(duration=10.0, fps=25.0, width=64, height=48, has_audio=True)
EXCERPT = Excerpt(start=1.0, seconds=2.0, fps=25.0, width=64, height=48, frames=50)
AUDIO = AudioExcerpt(start=1.0, seconds=2.0, sample_rate=48000, channels=2)
PROBE_JSON = (
    '{"streams": [{"codec_type": "video", "width": 64, "height": 48, '
    '"r_frame_rate": "25/1"}], "format": {"duration": "10"}}'
)


class _Stop(Exception):
    """Raised by a fake program once it has seen its argv, so nothing runs further."""


def _probe_argv(read: Callable[..., object], path: Path) -> list[str]:
    """The argv `read` (a probe taking a path and a runner) hands its runner."""
    seen: list[list[str]] = []

    def _run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        seen.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, PROBE_JSON, "")

    read(path, runner=_run)
    return seen[0]


def _first_run_argv(call: Callable[[], object]) -> list[str]:
    """The first argv `call()` hands cs_proc.run or run_bounded, which stops it there."""
    with (
        mock.patch.object(cs_proc, "run", side_effect=_Stop) as ran,
        mock.patch.object(cs_proc, "run_bounded", side_effect=_Stop) as ran_bounded,
        mock.patch.object(cs_proc, "require_tool", side_effect=lambda name: name),
        contextlib.suppress(_Stop),
    ):
        call()
    hit = ran_bounded if ran_bounded.called else ran
    return list(hit.call_args.args[0])


class InputArgsTests(unittest.TestCase):
    def test_the_whitelist_names_each_container_camsplit_accepts(self) -> None:
        self.assertEqual(cs_probe.FORMAT_WHITELIST, WHITELIST)

    def test_a_clip_named_mp4_is_whitelisted_and_forced_to_mp4(self) -> None:
        self.assertEqual(
            cs_probe.input_args(Path("c.MP4")),
            ["-format_whitelist", WHITELIST, "-f", "mp4"],
        )

    def test_any_other_name_is_whitelisted_only(self) -> None:
        self.assertEqual(cs_probe.input_args(TAPE), ["-format_whitelist", WHITELIST])

    def test_a_named_demuxer_is_forced_whatever_the_name(self) -> None:
        self.assertEqual(
            cs_probe.input_args(TAPE, demuxer="mp4"),
            ["-format_whitelist", WHITELIST, "-f", "mp4"],
        )


class ReaderTests(unittest.TestCase):
    """Each reader's argv: the whitelist pair, then the file it reads, in that order."""

    def assertWhitelisted(self, argv: list[str], path: Path) -> None:
        """The whitelist pair stands before the input naming `path`."""
        at = argv.index("-format_whitelist")
        self.assertEqual(argv[at + 1], WHITELIST)
        self.assertLess(at, argv.index(f"file:{path}"))
        if "-i" in argv:
            self.assertLess(at, argv.index("-i"))

    def test_probe(self) -> None:
        self.assertWhitelisted(_probe_argv(cs_probe.probe, TAPE), TAPE)

    def test_probe_with_a_forced_demuxer_keeps_both(self) -> None:
        argv = _probe_argv(cs_clean_run.probe_clip, CLIP)
        self.assertWhitelisted(argv, CLIP)
        self.assertEqual(argv[-3:], ["-f", "mp4", f"file:{CLIP}"])

    def test_compare_probe(self) -> None:
        self.assertWhitelisted(_probe_argv(cs_compare_parts.probe_clip, TAPE), TAPE)

    def test_frames(self) -> None:
        argv = cs_frames.frame_argv(
            "ffmpeg",
            TAPE,
            fps=1.0,
            width=8,
            height=6,
            pix_fmt="gray",
            scale_flags="neighbor",
        )
        self.assertWhitelisted(argv, TAPE)

    def test_audio(self) -> None:
        with (
            mock.patch.object(cs_audio.cs_proc, "require_tool", return_value="ff"),
            mock.patch.object(
                cs_audio.cs_proc, "stream_raw", return_value=iter(())
            ) as raw,
        ):
            cs_audio.stream_audio(TAPE, 10.0, True)
        self.assertWhitelisted(list(raw.call_args.args[0]), TAPE)

    def test_locate(self) -> None:
        argv = _first_run_argv(
            lambda: cs_locate.locate_stamp(TAPE, FACTS, Path("scratch"))
        )
        self.assertWhitelisted(argv, TAPE)

    def test_report_thumbnail(self) -> None:
        argv = cs_report._thumb_argv("ffmpeg", TAPE, 1.0, Path("t.jpg"))
        self.assertWhitelisted(argv, TAPE)

    def test_cut(self) -> None:
        clip = PlanClip(1, 1.0, 2.0, (), None)
        argv = cs_cut.clip_argv(
            "ffmpeg", TAPE, clip, Path("o.mp4"), cs_cut.EncodeSettings()
        )
        self.assertWhitelisted(argv, TAPE)

    def test_compare_passes(self) -> None:
        for argv in (
            cs_compare.idet_argv("ffmpeg", TAPE, EXCERPT),
            cs_compare_baseline.baseline_argv("ffmpeg", TAPE, EXCERPT, "null"),
        ):
            self.assertWhitelisted(argv, TAPE)

    def test_compare_audio_reads_of_the_clip(self) -> None:
        variant = Variant("v", "anull")
        for argv in (
            cs_compare_audio.audio_probe_argv("ffprobe", TAPE),
            cs_compare_audio.original_audio_argv("ffmpeg", TAPE, AUDIO, Path("p.wav")),
            cs_compare_audio.audio_timing_argv("ffmpeg", TAPE, AUDIO, variant),
            cs_compare_audio.audio_render_argv(
                "ffmpeg", TAPE, AUDIO, variant, Path("p.wav")
            ),
        ):
            self.assertWhitelisted(argv, TAPE)

    def test_clean_keeps_its_forced_mp4_beside_the_whitelist(self) -> None:
        settings = cs_clean.CleanSettings()
        for argv in (
            cs_clean.idet_argv("ffmpeg", CLIP),
            cs_clean.encode_argv("ffmpeg", CLIP, "null", settings, Path("o.part.mp4")),
        ):
            self.assertWhitelisted(argv, CLIP)
            at = argv.index("-i")
            self.assertEqual(argv[at - 2 : at], ["-f", "mp4"])

    def test_titles(self) -> None:
        argv = cs_titles.grab_argv("ffmpeg", CLIP, 1.0, Path("f.png"))
        self.assertWhitelisted(argv, CLIP)

    def test_transcribe(self) -> None:
        argv = cs_transcribe.extract_argv("ffmpeg", CLIP, Path("a.wav"))
        self.assertWhitelisted(argv, CLIP)


if __name__ == "__main__":
    unittest.main()
