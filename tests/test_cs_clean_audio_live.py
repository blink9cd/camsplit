"""The live clean run with --audio: synthetic clips whose every audio stream is filtered.

Skipped without ffmpeg and ffprobe. The clips folder holds two synthetic clips made with
lavfi, a moving test pattern with AAC sound: one with a single tone, one with two tones
at different pitches in two audio streams. One `clean --audio` run must clean both, keep
each clip's count of audio streams, encode every one of them as AAC whose decoded sound
differs from its source's and from a plain AAC encode of that stream at the same bitrate
(so each stream went through the chain, not only the first, and not merely re-encoded),
keep each stream's length, and record the AAC settings in clean.json. The default run's
packet-for-packet audio copy stays proven by the live suite beside this one.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap

W, H = 160, 120
ONE_TONE, TWO_TONES = "tape_clip01.mp4", "tape_clip02.mp4"
#: How many audio streams each synthetic clip carries.
STREAMS = {ONE_TONE: 1, TWO_TONES: 2}
#: How far a cleaned stream's duration may stray from its source's, seconds.
DURATION_SLACK_S = 0.1
#: A bound on each helper ffmpeg or ffprobe call, seconds.
LIVE_TIMEOUT_S = 120.0
HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _ffmpeg(*args: str) -> None:
    """Run ffmpeg quietly with `args`, never overwriting."""
    cs_proc.run(["ffmpeg", "-v", "error", "-nostdin", "-n", *args], LIVE_TIMEOUT_S)


def _decoded_md5(clip: Path, index: int) -> str:
    """The MD5 of audio stream `index` of `clip`, decoded, so a re-encode can match it."""
    argv = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", cs_proc.ffmpeg_file(clip),
        "-map", f"0:a:{index}", "-f", "md5", "-",
    ]  # fmt: skip
    return cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.strip()


def _plain_aac(clip: Path, index: int, folder: Path) -> Path:
    """Audio stream `index` of `clip` encoded as clean encodes it, but with no filter."""
    out = folder / f"{clip.stem}-a{index}-plain.mp4"
    _ffmpeg("-i", cs_proc.ffmpeg_file(clip), "-map", f"0:a:{index}", "-c:a", "aac",
            "-b:a", cs_clean.AUDIO_BITRATE, cs_proc.ffmpeg_file(out))  # fmt: skip
    return out


def _audio_streams(clip: Path) -> list[dict[str, str]]:
    """Each audio stream of `clip`, as ffprobe reports its codec name and duration."""
    argv = [
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=codec_name,duration", "-of", "json",
        cs_proc.ffmpeg_file(clip),
    ]  # fmt: skip
    doc = json.loads(cs_proc.run(argv, LIVE_TIMEOUT_S).stdout)
    streams: list[dict[str, str]] = doc["streams"]
    return streams


def _write_clips(clips: Path) -> None:
    """The one-tone clip and the two-tone clip, each two seconds of test pattern."""
    pattern = f"testsrc2=size={W}x{H}:rate=30:duration=2"
    video = ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    _ffmpeg("-f", "lavfi", "-i", pattern,
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            *video, cs_proc.ffmpeg_file(clips / ONE_TONE))  # fmt: skip
    _ffmpeg("-f", "lavfi", "-i", pattern,
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=2",
            "-map", "0:v", "-map", "1:a", "-map", "2:a",
            *video, cs_proc.ffmpeg_file(clips / TWO_TONES))  # fmt: skip


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live clean")
class CleanAudioLiveTests(unittest.TestCase):
    tmp: ClassVar[Path]
    clips: ClassVar[Path]
    folder: ClassVar[Path]
    code: ClassVar[int]
    out: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.clips = cls.tmp / "work" / "tape" / "run-01" / "clips"
        cls.clips.mkdir(parents=True)
        _write_clips(cls.clips)
        cls.code, cls.out, _ = _cli_case.run_main(
            ["clean", "--clips-dir", str(cls.clips), "--audio"]
        )
        cls.folder = cls.clips.parent / "clean"

    def test_the_run_exits_0_and_writes_both_clips(self) -> None:
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()),
            ["clean.json", ONE_TONE, TWO_TONES],
        )

    def test_each_cleaned_clip_keeps_its_count_of_audio_streams(self) -> None:
        for name, count in STREAMS.items():
            with self.subTest(clip=name):
                self.assertEqual(len(_audio_streams(self.clips / name)), count)
                self.assertEqual(len(_audio_streams(self.folder / name)), count)

    def test_every_cleaned_stream_is_aac_and_its_sound_was_filtered(self) -> None:
        for name, count in STREAMS.items():
            cleaned = _audio_streams(self.folder / name)
            for index in range(count):
                with self.subTest(clip=name, stream=index):
                    self.assertEqual(cleaned[index]["codec_name"], "aac")
                    filtered = _decoded_md5(self.folder / name, index)
                    self.assertNotEqual(
                        filtered, _decoded_md5(self.clips / name, index)
                    )
                    plain = _plain_aac(self.clips / name, index, self.tmp)
                    self.assertNotEqual(filtered, _decoded_md5(plain, 0))

    def test_a_plain_aac_encode_decodes_the_same_each_time(self) -> None:
        # The plain-encode comparison above means something only if the encoder is
        # deterministic: two encodes of one stream must decode to the same samples.
        clip = self.clips / TWO_TONES
        first = self.tmp / "first"
        second = self.tmp / "second"
        first.mkdir()
        second.mkdir()
        self.assertEqual(
            _decoded_md5(_plain_aac(clip, 1, first), 0),
            _decoded_md5(_plain_aac(clip, 1, second), 0),
        )

    def test_every_cleaned_stream_keeps_its_length(self) -> None:
        for name, count in STREAMS.items():
            source = _audio_streams(self.clips / name)
            cleaned = _audio_streams(self.folder / name)
            for index in range(count):
                with self.subTest(clip=name, stream=index):
                    self.assertAlmostEqual(
                        float(cleaned[index]["duration"]),
                        float(source[index]["duration"]),
                        delta=DURATION_SLACK_S,
                    )

    def test_the_record_names_the_aac_encode_and_its_chain(self) -> None:
        doc = json.loads((self.folder / "clean.json").read_text(encoding="utf-8"))
        self.assertEqual(
            doc["settings"]["audio"],
            {
                "codec": "aac",
                "filter": cs_clean.AUDIO_CHAIN,
                "bitrate": cs_clean.AUDIO_BITRATE,
            },
        )


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live clean")
class SaturatedAudioLiveTests(unittest.TestCase):
    """Heavily saturated audio finishes cleanly within a tight wall-clock bound."""

    def test_saturated_audio_cleans_within_bound(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        clips = tmp / "work" / "tape" / "run-01" / "clips"
        clips.mkdir(parents=True)
        clip = clips / "saturated.mp4"
        # Full-scale clipped tone (~70% saturated): unbounded adeclip stalls here.
        _ffmpeg(
            "-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=30:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-af", "volume=18dB,aformat=sample_fmts=s16",
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", cs_proc.ffmpeg_file(clip),
        )  # fmt: skip
        started = time.monotonic()
        code, out, err = _cli_case.run_main(
            ["clean", "--clips-dir", str(clips), "--audio"]
        )
        elapsed = time.monotonic() - started
        self.assertEqual(code, 0, f"{out}\n{err}")
        self.assertLess(elapsed, 15.0, f"saturated audio took {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
