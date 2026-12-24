"""The live audio compare run: a synthetic clip, compared through camsplit.main by ffmpeg.

Skipped without ffmpeg and ffprobe. One run serves every assertion: a synthetic tape's
picture, given a stereo 48 kHz track of a tone, hiss, and a 60 Hz hum, is compared with
`--audio` over a 2 s excerpt under every built-in audio variant. A second test asks the
real ffmpeg for each filter the audio allowlist names, so a name it does not build fails
here rather than in a run. A third builds a clip whose audio timestamps are squashed, so
it decodes far more sound than its excerpt claims: the run must refuse it (exit 2) and
keep no file, and the original's write must reach its `-fs` cap, which the size check
refuses. A fourth squashes a clip at a byte rate so high that `-fs` cuts the original
within the length tolerance of its excerpt, so only the size check can refuse it. A fifth
runs `compare --audio` end to end on synthetic camcorder pairings: AC-3 in MPEG-TS, MP2 in
MPEG-TS and MPEG-PS, and PCM in DV.
"""

from __future__ import annotations

import json
import math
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
import cs_proc  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_compare_audio import (  # noqa: E402 - same bootstrap
    DURATION_TOLERANCE_S,
    AudioExcerpt,
    check_original_size,
    original_audio_argv,
    wav_cap,
)
from cs_compare_variants import (  # noqa: E402 - same bootstrap
    ALLOWED_AUDIO_FILTERS,
    AUDIO_RULES,
)
from cs_errors import UsageError  # noqa: E402 - same bootstrap
from cs_recipe import parse_recipe  # noqa: E402 - same bootstrap

W, H = 160, 120
RATE, CHANNELS = 48000, 2
RECIPE = '[{"kind": "rec", "seconds": 3, "epoch": "1997-06-14T15:41:07"}]'
#: Each channel: a 440 Hz tone, hiss from a seeded noise, and a 60 Hz mains hum.
_CHANNEL = "0.3*sin(2*PI*440*t)+0.1*sin(2*PI*60*t)+0.05*(2*random({seed})-1)"
TRACK = f"aevalsrc={_CHANNEL.format(seed=1)}|{_CHANNEL.format(seed=2)}:s={RATE}:d=3"
#: A bound on each helper ffmpeg or ffprobe call, seconds.
LIVE_TIMEOUT_S = 120.0
HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
#: How far the squashed clip's audio timestamps are divided, and the one variant run.
SQUASH = 30
ONE_VARIANT = '[{"name": "hp", "filter": "highpass=f=80"}]'
#: The probe's top rate and a many-channel layout: about 12 MB of WAV a second, so -fs
#: cuts a 2 s excerpt's original within 0.1 s of its length. Seconds of a tone, squashed
#: by HOT_SQUASH, so FLAC keeps the clip near a megabyte.
HOT_RATE, HOT_CHANNELS, HOT_SECONDS, HOT_SQUASH = 768000, 8, 4, 10


def _ffmpeg(*args: str) -> str:
    """Run ffmpeg with `args`; return what it printed to stdout."""
    argv = ["ffmpeg", "-hide_banner", "-nostdin", *args]
    return cs_proc.run(argv, LIVE_TIMEOUT_S).stdout


def _noisy_clip(tmp: Path) -> Path:
    """A synthetic tape's picture under `tmp`'s area/inputs, with TRACK as its sound."""
    inputs = tmp / "area" / "inputs"
    inputs.mkdir(parents=True)
    tape = cs_synth_write.write_tape(
        inputs / "tape.mp4", parse_recipe(RECIPE), width=W, height=H
    )
    noisy = inputs / "noisy.mp4"
    _ffmpeg("-v", "error", "-n", "-i", cs_proc.ffmpeg_file(tape),
            "-f", "lavfi", "-i", TRACK, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-shortest",
            cs_proc.ffmpeg_file(noisy))  # fmt: skip
    return noisy


def _stream(wav: Path) -> tuple[int, int, float]:
    """The first audio stream's rate, channels, and length, as ffprobe reads them."""
    argv = [
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=sample_rate,channels,duration", "-of", "csv=p=0",
        cs_proc.ffmpeg_file(wav),
    ]  # fmt: skip
    rate, channels, duration = cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.split(",")
    return int(rate), int(channels), float(duration)


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class AudioLiveTests(unittest.TestCase):
    code: ClassVar[int]
    out: ClassVar[str]
    folder: ClassVar[Path]
    unchanged: ClassVar[bool]

    @classmethod
    def setUpClass(cls) -> None:
        tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        noisy = _noisy_clip(tmp)
        before = cs_area.fingerprint(noisy)
        cls.code, cls.out, _ = _cli_case.run_main(
            ["compare", "--input", str(noisy), "--audio", "--start", "0.5",
             "--seconds", "2"]
        )  # fmt: skip
        cls.unchanged = cs_area.fingerprint(noisy) == before
        cls.folder = tmp.resolve() / "area" / "work" / "noisy" / "compare"

    def test_every_built_in_variant_passes(self) -> None:
        names = [v.name for v in AUDIO_RULES.defaults]
        lines = self.out.splitlines()
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual([line.split()[:2] for line in lines[:-1]],
                         [["OK", name] for name in names])  # fmt: skip
        self.assertEqual(lines[-1], f"-> {self.folder}")

    def test_every_file_is_the_clips_rate_and_channels_and_length(self) -> None:
        wavs = sorted((self.folder / "audio").iterdir())
        self.assertEqual(len(wavs), len(AUDIO_RULES.defaults) + 1)
        *_, original = _stream(self.folder / "audio" / "original.wav")
        self.assertGreater(original, 1.9)
        for wav in wavs:
            with self.subTest(wav=wav.name):
                rate, channels, seconds = _stream(wav)
                self.assertEqual((rate, channels), (RATE, CHANNELS))
                self.assertLessEqual(abs(seconds - original), DURATION_TOLERANCE_S)

    def test_the_clip_is_unchanged(self) -> None:
        self.assertTrue(self.unchanged)

    def test_the_record_is_an_audio_run_with_every_level_read(self) -> None:
        doc = json.loads((self.folder / "compare.json").read_text(encoding="utf-8"))
        self.assertEqual((doc["mode"], doc["sample_rate"]), ("audio", RATE))
        self.assertIsNotNone(doc["original"]["mean_db"])
        for variant in doc["variants"]:
            with self.subTest(name=variant["name"]):
                self.assertEqual(variant["status"], "OK")
                self.assertIsNotNone(variant["peak_db"])


def _squashed_clip(
    tmp: Path, name: str, shape: tuple[int, int, int], squash: int
) -> Path:
    """A clip `name` under `tmp`'s area/inputs whose audio decodes past what it claims.

    `shape` is the FLAC track's rate, channels, and seconds of tone; its timestamps and
    durations are divided by `squash`, so its packets claim that much less sound than
    they hold: an input-side `-t` cuts by timestamp, so an excerpt decodes to up to
    `squash` times its length.
    """
    rate, channels, seconds = shape
    inputs = tmp / "area" / "inputs"
    inputs.mkdir(parents=True)
    track = tmp / "track.flac"
    _ffmpeg("-v", "error", "-n", "-f", "lavfi", "-i", f"sine=f=440:r={rate}:d={seconds}",
            "-ac", str(channels), "-c:a", "flac", cs_proc.ffmpeg_file(track))  # fmt: skip
    clip = inputs / name
    _ffmpeg("-v", "error", "-n", "-f", "lavfi", "-i", f"color=c=gray:s={W}x{H}:r=10:d=3",
            "-i", cs_proc.ffmpeg_file(track), "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "mpeg4", "-c:a", "copy",
            "-bsf:a", f"setts=ts=TS/{squash}:duration=DURATION/{squash}",
            cs_proc.ffmpeg_file(clip))  # fmt: skip
    return clip


def _refused_and_kept_nothing(
    case: unittest.TestCase, tmp: Path, clip: Path, start: str
) -> str:
    """Run `compare --audio` on `clip` over 2 s from `start`; its stderr.

    The run must exit 2 and keep no file and no compare folder.
    """
    code, out, err = _cli_case.run_main(
        ["compare", "--input", str(clip), "--audio", "--start", start,
         "--seconds", "2", "--variants", ONE_VARIANT]
    )  # fmt: skip
    case.assertEqual((code, out), (2, ""), err)
    work = tmp / "area" / "work"
    case.assertFalse((work / clip.stem / "compare").exists())
    case.assertEqual([p for p in work.rglob("*") if p.is_file()], [])
    return err


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class SquashedLiveTests(unittest.TestCase):
    """A clip whose audio timestamps are squashed is refused, and keeps no file."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.clip = _squashed_clip(
            self.tmp, "squashed.mkv", (RATE, CHANNELS, 60), SQUASH
        )
        self.excerpt = AudioExcerpt(0.5, 2.0, RATE, CHANNELS)

    def test_the_run_exits_2_and_keeps_nothing(self) -> None:
        err = _refused_and_kept_nothing(self, self.tmp, self.clip, "0.5")
        self.assertIn("audio timestamps do not match its decoded length", err)

    def test_the_originals_write_reaches_its_cap_and_is_refused(self) -> None:
        # ffmpeg stops between packets, so a part may pass -fs by up to one packet;
        # what holds is that the part reached its cap, which the size check refuses.
        part = self.tmp / "original.part.wav"
        argv = original_audio_argv("ffmpeg", self.clip, self.excerpt, part)
        cs_proc.run(argv, LIVE_TIMEOUT_S)
        cap = wav_cap(self.excerpt)
        self.assertGreaterEqual(part.stat().st_size, cap)
        with self.assertRaisesRegex(UsageError, "reached its size cap"):
            check_original_size(part.stat().st_size, cap, self.excerpt)


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class HotSquashedLiveTests(unittest.TestCase):
    """At about 12 MB/s a -fs cut sits inside the length tolerance; the size refuses it."""

    def test_the_run_exits_2_with_the_size_refusal_and_keeps_nothing(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        clip = _squashed_clip(
            tmp, "hot.mkv", (HOT_RATE, HOT_CHANNELS, HOT_SECONDS), HOT_SQUASH
        )
        err = _refused_and_kept_nothing(self, tmp, clip, "0")
        self.assertIn("the original audio reached its size cap", err)


@unittest.skipUnless(HAS_TOOLS, "ffmpeg is needed to ask it for its filters")
class AllowlistLiveTests(unittest.TestCase):
    def test_every_allowed_audio_filter_is_built_into_ffmpeg(self) -> None:
        # The list is pinned in test_cs_compare_variants_audio; here it must only be
        # non-empty, so the loop below checks something.
        self.assertTrue(ALLOWED_AUDIO_FILTERS)
        for name in sorted(ALLOWED_AUDIO_FILTERS):
            with self.subTest(name=name):
                # ffmpeg exits 0 for a filter it does not know, and says so.
                text = _ffmpeg("-h", f"filter={name}")
                self.assertNotIn("Unknown filter", text)
                self.assertTrue(text.startswith(f"Filter {name}\n"), text[:80])


#: Camcorder container/audio pairings: (label, filename, ffmpeg input & codec args).
_CAMCORDER_PAIRINGS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "AVCHD (AC-3 in MPEG-TS)",
        "avchd.mts",
        (
            "-f",
            "lavfi",
            "-i",
            f"testsrc=d=3:s={W}x{H}:r=25",
            "-f",
            "lavfi",
            "-i",
            TRACK,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "mpeg2video",
            "-c:a",
            "ac3",
            "-shortest",
        ),
    ),
    (
        "HDV (MP2 in MPEG-TS)",
        "hdv.ts",
        (
            "-f",
            "lavfi",
            "-i",
            f"testsrc=d=3:s={W}x{H}:r=25",
            "-f",
            "lavfi",
            "-i",
            TRACK,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "mpeg2video",
            "-c:a",
            "mp2",
            "-shortest",
        ),
    ),
    (
        "HDV (MP2 in MPEG-PS)",
        "hdv.mpg",
        (
            "-f",
            "lavfi",
            "-i",
            f"testsrc=d=3:s={W}x{H}:r=25",
            "-f",
            "lavfi",
            "-i",
            TRACK,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "mpeg2video",
            "-c:a",
            "mp2",
            "-shortest",
        ),
    ),
    (
        "DV (PCM in DV)",
        "tape.dv",
        (
            "-f",
            "lavfi",
            "-i",
            "testsrc=d=3:s=720x576:r=25",
            "-f",
            "lavfi",
            "-i",
            TRACK,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-shortest",
            "-target",
            "pal-dv",
        ),
    ),
)


def _camcorder_clip(tmp: Path, slug: str, filename: str, args: tuple[str, ...]) -> Path:
    """Write a synthetic camcorder clip under `tmp`/`slug`/area/inputs/`filename`."""
    inputs = tmp / slug / "area" / "inputs"
    inputs.mkdir(parents=True)
    clip = inputs / filename
    _ffmpeg("-v", "error", "-n", *args, cs_proc.ffmpeg_file(clip))
    return clip


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live compare")
class CamcorderFormatsLiveTests(unittest.TestCase):
    """End-to-end audio compare on AC-3/MPEG-TS, MP2/MPEG-TS, MP2/MPEG-PS, and DV PCM."""

    def test_camcorder_audio_pairings_compare_end_to_end(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for idx, (pairing, filename, args) in enumerate(_CAMCORDER_PAIRINGS):
            with self.subTest(pairing=pairing):
                clip = _camcorder_clip(tmp, f"p{idx}", filename, args)
                before = cs_area.fingerprint(clip)
                code, out, err = _cli_case.run_main(
                    ["compare", "--input", str(clip), "--audio", "--start", "0.5",
                     "--seconds", "2", "--variants", ONE_VARIANT]
                )  # fmt: skip
                self.assertEqual(code, 0, f"{pairing}: {out}\n{err}")
                self.assertEqual(cs_area.fingerprint(clip), before, pairing)
                folder = tmp / f"p{idx}" / "area" / "work" / clip.stem / "compare"
                doc = json.loads((folder / "compare.json").read_text(encoding="utf-8"))
                self.assertEqual(
                    (doc["mode"], doc["streams"], doc["sample_rate"], doc["channels"]),
                    ("audio", 1, RATE, CHANNELS),
                    pairing,
                )
                for key in ("mean_db", "peak_db"):
                    self.assertTrue(
                        isinstance(doc["original"][key], (int, float))
                        and math.isfinite(doc["original"][key]),
                        f"{pairing}: original.{key}={doc['original'][key]!r}",
                    )
                variant = doc["variants"][0]
                self.assertEqual(variant["status"], "OK", f"{pairing}: {variant}")
                for key in ("mean_db", "peak_db"):
                    self.assertTrue(
                        isinstance(variant[key], (int, float))
                        and math.isfinite(variant[key]),
                        f"{pairing}: variant.{key}={variant[key]!r}",
                    )
                *_, original_s = _stream(folder / "audio" / "original.wav")
                self.assertGreater(original_s, 1.9, pairing)
                for wav_name in ("original.wav", "hp.wav"):
                    rate, channels, seconds = _stream(folder / "audio" / wav_name)
                    self.assertEqual((rate, channels), (RATE, CHANNELS), pairing)
                    self.assertLessEqual(
                        abs(seconds - original_s), DURATION_TOLERANCE_S, pairing
                    )


if __name__ == "__main__":
    unittest.main()
