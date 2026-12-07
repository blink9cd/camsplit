"""What the clean run suites share: a clips folder, and ffmpeg and ffprobe faked as seams.

The fake ffmpeg records each argv. An idet pass answers a chosen summary per clip; an
encode writes a few bytes into the part file clean made (failing the test if there is
none), and can fail for a chosen clip, after writing as a real ffmpeg leaves a partial
file, or change a chosen file mid-encode; for a chosen clip it instead raises an OSError
carrying no file name, as a program that cannot be started does. The fake prober answers each source clip's
facts, and each part's as the encode left it: the source's, unless told to make it
narrow, silent, or short; a chosen clip's probe can fail.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_run  # noqa: E402 - same bootstrap
from cs_clean import CleanSettings  # noqa: E402 - same bootstrap
from cs_clean_record import CleanRun, ClipResult  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
W, H = 720, 480
FACTS = ProbeFacts(
    duration=12.0, fps=FPS, width=W, height=H, has_audio=True, audio_durations=(12.0,)
)
INTERLACED = "Multi frame detection: TFF: 2 BFF: 300 Progressive: 10 Undetermined: 7\n"
PROGRESSIVE = "Multi frame detection: TFF: 1 BFF: 2 Progressive: 300 Undetermined: 7\n"
#: The two clips every case's folder holds, in name order.
FIRST, SECOND = "tape_clip01.mp4", "tape_clip02.mp4"
REAL_CLEAN_CLIPS = cs_clean_run.clean_clips


def _source_name(path: Path) -> str:
    """The source clip a part file was made for, or the clip's own name."""
    return path.name.replace(".part.mp4", ".mp4")


class FakeFfmpeg:
    """The runner: answers idet per clip, writes each encode's part, fails chosen clips."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.idet = {FIRST: INTERLACED, SECOND: PROGRESSIVE}
        self.fail_idet: set[str] = set()
        self.fail_encode: set[str] = set()
        self.raise_os_error: set[str] = set()
        self.omit: set[str] = set()
        self.on_encode: list[Path] = []
        self.also_write: Path | None = None

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        argv = list(argv)
        self.calls.append(argv)
        self.timeouts.append(timeout)
        assert timeout > 0
        name = Path(argv[argv.index("-i") + 1].removeprefix("file:")).name
        if "idet" in argv:
            if name in self.fail_idet:
                raise ProcessError("ffmpeg exited 1: [in @ 0x1] Invalid data found")
            return subprocess.CompletedProcess(argv, 0, "", self.idet.get(name, ""))
        if name in self.raise_os_error:
            raise PermissionError("Permission denied")
        part = Path(argv[-1].removeprefix("file:"))
        assert part.is_file() and part.stat().st_size == 0, part
        if name not in self.omit:
            part.write_bytes(b"clean")
        for path in self.on_encode:
            path.write_bytes(b"changed")
        if self.also_write is not None:
            self.also_write.write_bytes(b"another program's")
        if name in self.fail_encode:
            raise ProcessError("ffmpeg exited 1: Error while filtering\nmore")
        return subprocess.CompletedProcess(argv, 0, "", "")


class FakeProber:
    """cs_probe.probe: each source clip's facts, and each part's as the encode left it."""

    def __init__(self) -> None:
        self.facts = FACTS
        self.fail: set[str] = set()
        self.narrow: set[str] = set()
        self.silent: set[str] = set()
        self.short: set[str] = set()
        self.short_audio: set[str] = set()

    def __call__(self, path: Path) -> ProbeFacts:
        name = _source_name(path)
        if name in self.fail:
            raise InputError(f"cannot read {path.name}: no video stream")
        if ".part" not in path.name:
            return self.facts
        cleaned = self.facts
        if name in self.narrow:
            cleaned = dataclasses.replace(cleaned, width=W // 2)
        if name in self.silent:
            cleaned = dataclasses.replace(cleaned, has_audio=False)
        if name in self.short:
            cleaned = dataclasses.replace(cleaned, duration=cleaned.duration - 1.0)
        if name in self.short_audio:
            cleaned = dataclasses.replace(
                cleaned, audio_durations=(cleaned.duration - 2.0,)
            )
        return cleaned


class EmptyAwareProber(FakeProber):
    """A prober that, like ffprobe, cannot read a part ffmpeg left empty."""

    def __call__(self, path: Path) -> ProbeFacts:
        if ".part" in path.name and path.stat().st_size == 0:
            raise InputError(f"cannot read {path.name}: Invalid data found")
        return super().__call__(path)


class CleanCase(_fakes.FakeToolsCase):
    """A run folder holding a clips folder of two clips, ffmpeg and ffprobe faked."""

    def setUp(self) -> None:
        super().setUp()
        for tool in ("ffmpeg", "ffprobe"):
            self._fake(tool, "raise SystemExit(1)\n")
        self.run_dir = self.tmp.resolve() / "work" / "tape" / "run-01"
        self.clips = self.run_dir / "clips"
        self.clips.mkdir(parents=True)
        self.first, self.second = self.clips / FIRST, self.clips / SECOND
        for clip in (self.first, self.second):
            clip.write_bytes(b"clip " + clip.name.encode())
        self.ffmpeg = FakeFfmpeg()
        self.prober: FakeProber = EmptyAwareProber()
        self.reported: list[ClipResult] = []

    def _clean(
        self, settings: CleanSettings | None = None, clips: Path | None = None
    ) -> tuple[Path, CleanRun]:
        """One clean_clips run under the fakes, each result also reported."""
        return REAL_CLEAN_CLIPS(
            self.clips if clips is None else clips,
            CleanSettings() if settings is None else settings,
            tool_version="9.9.9", runner=self.ffmpeg, prober=self.prober,
            report=self.reported.append,
        )  # fmt: skip

    def _encodes(self) -> list[list[str]]:
        """Every encode call the fake ffmpeg saw, in order."""
        return [c for c in self.ffmpeg.calls if "idet" not in c]


def record(folder: Path) -> dict[str, object]:
    """clean.json in `folder`, parsed."""
    doc: dict[str, object] = json.loads(
        (folder / "clean.json").read_text(encoding="utf-8")
    )
    return doc


def folder_files(folder: Path) -> list[str]:
    """Every file under `folder`, relative, sorted."""
    return sorted(
        p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
    )
