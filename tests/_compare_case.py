"""What the compare run suites share: compare_clip with ffmpeg, ffprobe and the clock faked.

The fake ffmpeg is a runner that records each argv and writes a small file at every
output path the argv names, into the part file compare made for it (it fails the test if
there is none); it can leave a chosen output empty, and fail a chosen filter's timing pass
or its render, the render after writing its outputs, as a real ffmpeg leaves partial
files. It answers a --baseline's measuring pass with BASELINE_LOG, and ffprobe's count of
a side-by-side video: twice the clip's width and the excerpt's frames unless told
otherwise. The fake prober answers the clip's facts.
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
import cs_compare_cli  # noqa: E402 - same bootstrap
from cs_compare import CompareSettings  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
W, H = 720, 480
FACTS = ProbeFacts(duration=20.0, fps=FPS, width=W, height=H, has_audio=True)
# 59 frames in all: the frames the excerpt decodes to.
IDET = "Multi frame detection: TFF: 40 BFF: 2 Progressive: 10 Undetermined: 7\n"
FRAMES = 59
TWO = (Variant("soft", "hqdn3d=4"), Variant("shake", "deshake"))
SETTINGS = CompareSettings(start=1.0, seconds=2.0, stills=2, variants=TWO)
REAL_COMPARE_CLIP = cs_compare_cli.compare_clip
#: The measuring pass's log over a baseline that halves the width and doubles the rate.
BASELINE_LOG = (
    f"Output #0, null:\n  Stream #0:0: Video: wrapped_avframe, {W // 2}x{H} ,\n"
    "Multi frame detection: TFF: 0 BFF: 0 Progressive: 118 Undetermined: 0\n"
)


class FakeFfmpeg:
    """The runner: records each call, writes each output, fails chosen filters."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.idet = IDET
        self.fail_timing: set[str] = set()
        self.fail_render: set[str] = set()
        self.fail_stills = False
        self.fail_idet = False
        self.also_write: Path | None = None
        self.on_timing: list[Path] = []
        self.on_stills: list[Path] = []
        self.omit: set[str] = set()
        self.narrow: set[str] = set()
        self.short: set[str] = set()
        self.halve: set[str] = set()
        self.fail_size = False
        self.fail_baseline = False
        self.stack = (2 * W, FRAMES)

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        argv = list(argv)
        self.calls.append(argv)
        assert timeout == cs_compare.run_timeout(SETTINGS.seconds)
        if argv[0] == "ffprobe":
            return self._probe(argv)
        if "idet" in argv:
            if self.fail_idet:
                raise ProcessError("ffmpeg exited 1: no idet")
            return subprocess.CompletedProcess(argv, 0, "", self.idet)
        if "-vf" in argv and argv[argv.index("-vf") + 1].endswith(",idet"):
            if self.fail_baseline:
                raise ProcessError("ffmpeg exited 1: No option name near 'x'")
            return subprocess.CompletedProcess(argv, 0, "", BASELINE_LOG)
        if "null" in argv and "-frames:v" in argv:
            return self._size(argv)
        if "null" in argv:
            return self._timing(argv)
        self._write_outputs(argv)
        graph = argv[argv.index("-filter_complex") + 1]
        if "hstack" not in graph:
            for path in self.on_stills:
                path.write_bytes(b"changed")
        if self.fail_stills and "hstack" not in graph:
            raise ProcessError("ffmpeg exited 1: stills broke")
        if any(f"[f]{f},split=" in graph for f in self.fail_render):
            raise ProcessError("ffmpeg exited 1: Input 1 height\nmismatch")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def _timing(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """A timing pass: fail a chosen filter, or touch a chosen file (an input change)."""
        filt = argv[argv.index("-vf") + 1]
        for path in self.on_timing:
            path.write_bytes(b"changed")
        if filt in self.fail_timing:
            raise ProcessError(f"ffmpeg exited 1: No such filter '{filt}'")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def _write_outputs(self, argv: list[str]) -> None:
        """Write every output after the input into the part compare made, as -y does."""
        outputs = [a for a in argv[argv.index("-i") + 2 :] if a.startswith("file:")]
        for out in outputs:
            path = Path(out.removeprefix("file:"))
            assert path.is_file() and path.stat().st_size == 0, path
            if not any(name in path.name for name in self.omit):
                path.write_bytes(b"frame")
        if self.also_write is not None:
            self.also_write.write_bytes(b"another program's")

    def _size(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """The size probe after a failed render: the filtered picture's size, logged."""
        if self.fail_size:
            raise ProcessError("ffmpeg exited 1: no size")
        filt = argv[argv.index("-vf") + 1]
        height = H // 2 if filt in self.halve else H
        log = (
            f"Output #0, null:\n  Stream #0:0: Video: wrapped_avframe, {W}x{height} ,\n"
        )
        return subprocess.CompletedProcess(argv, 0, "", log)

    def _probe(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """The ffprobe count of a side-by-side video: its size and its frames."""
        name = Path(argv[-1]).name.removesuffix(".part.mp4")
        width = W + W // 2 if name in self.narrow else self.stack[0]
        frames = FRAMES // 3 if name in self.short else self.stack[1]
        out = f"width={width}\nheight={H}\nnb_read_packets={frames}\n"
        return subprocess.CompletedProcess(argv, 0, out, "")


class FakeProber:
    """cs_probe.probe: the clip's facts, for the clip only."""

    def __call__(self, path: Path) -> ProbeFacts:
        assert path.suffix == ".mp4" and ".part" not in path.name, path
        return FACTS


class CompareCase(_fakes.FakeToolsCase):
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
        self.ffmpeg = FakeFfmpeg()
        self.prober = FakeProber()
        self.reported: list[cs_compare.VariantResult] = []

    def _compare(
        self, settings: CompareSettings = SETTINGS, work: Path | None = None
    ) -> tuple[Path, tuple[cs_compare.VariantResult, ...]]:
        """One compare_clip run under the fakes, each result also reported."""
        return REAL_COMPARE_CLIP(
            self.clip, work, settings, tool_version="9.9.9",
            runner=self.ffmpeg, prober=self.prober,
            clock=functools.partial(next, itertools.count(0.0, 0.5)),
            report=self.reported.append,
        )  # fmt: skip

    def _doc(self, folder: Path) -> dict[str, object]:
        """compare.json, parsed."""
        doc: dict[str, object] = json.loads(
            (folder / "compare.json").read_text(encoding="utf-8")
        )
        return doc


def folder_files(folder: Path) -> list[str]:
    """Every file under `folder`, relative, sorted."""
    return sorted(
        p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
    )
