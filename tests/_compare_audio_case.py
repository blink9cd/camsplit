"""What the audio run suites share: compare_audio_clip with ffmpeg, ffprobe, the clock faked.

The fake ffmpeg is a runner that records each argv. It answers the stream probe with
`streams` (one 48 kHz stereo stream), each length probe with the length set for that
file's name (DURATION unless told otherwise), and each level pass with LEVELS_LOG. A
render writes a small file into the part compare made for it (it fails the test if there
is none, or if it is not empty), unless that name is to be left empty. It can fail a
chosen filter's timing pass, its render (after writing, as a real ffmpeg leaves partial
files), or its level pass, write a chosen name's file a set number of bytes from its
`-fs` value, give a level pass no readable level, write a chosen file
during a timing pass, and have another program take a name during a render. The fake
prober answers the clip's facts.
"""

from __future__ import annotations

import functools
import itertools
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare  # noqa: E402 - same bootstrap
import cs_compare_audio_cli  # noqa: E402 - same bootstrap
from _compare_case import FakeProber  # noqa: E402 - same bootstrap
from cs_compare import CompareSettings  # noqa: E402 - same bootstrap
from cs_compare_audio import AudioResult  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

RATE, CHANNELS = 44100, 2
STREAMS = f"1,{RATE},{CHANNELS}\n"
DURATION = "2.000000"
LEVELS_LOG = (
    "[Parsed_volumedetect_0 @ 0x1] n_samples: 0\n"
    "[Parsed_volumedetect_0 @ 0x2] mean_volume: -30.5 dB\n"
    "[Parsed_volumedetect_0 @ 0x2] max_volume: -20.0 dB\n"
)
TWO = (Variant("hp", "highpass=f=80"), Variant("hiss", "afftdn=nr=12"))
SETTINGS = CompareSettings(start=1.0, seconds=2.0, stills=3, variants=TWO)
REAL_COMPARE_AUDIO_CLIP = cs_compare_audio_cli.compare_audio_clip


def stem_of(path: str) -> str:
    """The variant name a part or final WAV path is for: `hp.part.wav` gives `hp`."""
    return Path(path.removeprefix("file:")).name.split(".")[0]


class FakeAudioFfmpeg:
    """The runner: records each call, answers each probe, writes each render's file."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.streams = STREAMS
        self.durations: dict[str, str] = {}
        self.fail_timing: set[str] = set()
        self.fail_render: set[str] = set()
        self.fail_levels: set[str] = set()
        self.unread_levels: set[str] = set()
        self.empty: set[str] = set()
        self.from_cap: dict[str, int] = {}
        self.on_timing: list[Path] = []
        self.also_write: Path | None = None

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        argv = list(argv)
        self.calls.append(argv)
        assert timeout == cs_compare.run_timeout(SETTINGS.seconds)
        if argv[0] == "ffprobe":
            return self._probe(argv)
        if "volumedetect" in argv:
            return self._levels(argv)
        if "null" in argv:
            return self._timing(argv)
        return self._render(argv)

    def _probe(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """The stream probe of the clip, or a length probe of a rendered file."""
        if "stream=index,sample_rate,channels" in argv:
            return subprocess.CompletedProcess(argv, 0, self.streams, "")
        out = self.durations.get(stem_of(argv[-1]), DURATION)
        return subprocess.CompletedProcess(argv, 0, f"{out}\n", "")

    def _levels(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """A level pass over a published file: fail it, read nothing, or log levels."""
        name = stem_of(argv[argv.index("-i") + 1])
        if name in self.fail_levels:
            raise ProcessError("ffmpeg exited 1: no levels")
        log = "no level here\n" if name in self.unread_levels else LEVELS_LOG
        return subprocess.CompletedProcess(argv, 0, "", log)

    def _timing(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """A timing pass: fail a chosen filter, or touch a chosen file."""
        chain = argv[argv.index("-af") + 1]
        for path in self.on_timing:
            path.write_bytes(b"changed")
        if chain in self.fail_timing:
            raise ProcessError(f"ffmpeg exited 1: No such filter '{chain}'")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def _render(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Write the part compare made, as -y does; fail a chosen one after writing."""
        path = Path(argv[-1].removeprefix("file:"))
        assert path.is_file() and path.stat().st_size == 0, path
        name = stem_of(argv[-1])
        if name in self.from_cap:
            cap = int(argv[argv.index("-fs") + 1])
            path.write_bytes(b"\0" * (cap + self.from_cap[name]))
        elif name not in self.empty:
            path.write_bytes(b"RIFF")
        if self.also_write is not None:
            self.also_write.write_bytes(b"another program's")
        if name in self.fail_render:
            raise ProcessError("ffmpeg exited 1: Invalid argument")
        return subprocess.CompletedProcess(argv, 0, "", "")


class AudioCase(_fakes.FakeToolsCase):
    """A clip under area/inputs, ffmpeg and ffprobe faked both on PATH and as seams."""

    def setUp(self) -> None:
        super().setUp()
        for tool in ("ffmpeg", "ffprobe"):
            self._fake(tool, "raise SystemExit(1)\n")
        self.inputs = self.tmp / "area" / "inputs"
        self.inputs.mkdir(parents=True)
        self.clip = self.inputs / "Tape One.mp4"
        self.clip.write_bytes(b"clip")
        self.work = self.tmp.resolve() / "area" / "work"
        self.folder = self.work / "tape_one" / "compare"
        self.ffmpeg = FakeAudioFfmpeg()
        self.reported: list[AudioResult] = []

    def _clock(self) -> functools.partial[float]:
        """A clock that moves half a second each time it is read."""
        return functools.partial(next, itertools.count(0.0, 0.5))

    def _run(
        self, settings: CompareSettings = SETTINGS, work: Path | None = None
    ) -> tuple[Path, tuple[AudioResult, ...]]:
        """One compare_audio_clip run under the fakes, each result also reported."""
        return REAL_COMPARE_AUDIO_CLIP(
            self.clip, work, settings, tool_version="9.9.9",
            runner=self.ffmpeg, prober=FakeProber(), clock=self._clock(),
            report=self.reported.append,
        )  # fmt: skip

    def _doc(self, folder: Path) -> dict[str, object]:
        """compare.json, parsed."""
        doc: dict[str, object] = json.loads(
            (folder / "compare.json").read_text(encoding="utf-8")
        )
        return doc
