"""Hardening tests for cs_compile (temp staging, SIGTERM cleanup, symlinks & atomic writes)."""

from __future__ import annotations

import json
import os
import signal
import sys
import tempfile
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compile_media  # noqa: E402 - same bootstrap
from cs_compile import CompileSettings  # noqa: E402 - same bootstrap
from cs_compile_media import StreamInfo  # noqa: E402 - same bootstrap
from cs_errors import UsageError  # noqa: E402 - same bootstrap


def _stream(*, duration: float = 2.0) -> StreamInfo:
    return StreamInfo(
        duration=duration,
        video_codec="h264",
        video_profile="High",
        width=720,
        height=480,
        sar="1:1",
        pix_fmt="yuv420p",
        fps_str="30000/1001",
        fps=30000 / 1001,
        color_space="smpte170m",
        has_audio=True,
        audio_codec="aac",
        audio_sample_rate=48000,
        audio_channels=2,
    )


class CompileHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "cat"
        self.out = Path(self._tmp.name) / "out"
        clip = self.root / "by_year/1994/c1.mp4"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"mp4")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/c1.mp4",
                            "vote": {"day": "1994-12-25", "time": "10:00"},
                            "ok": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_h4_stages_tempdir_on_output_volume_with_unique_part_file(self) -> None:
        observed_dirs: list[Path] = []
        observed_parts: list[Path] = []

        def fake_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
            del payload, timeout
            out_arg = Path(str(argv[-1]).removeprefix("file:"))
            out_arg.write_bytes(b"ok")
            if out_arg.name.endswith(".part.mp4"):
                observed_parts.append(out_arg)
                for entry in out_arg.parent.iterdir():
                    if entry.is_dir() and entry.name.startswith(".camsplit-compile-"):
                        observed_dirs.append(entry)

        outcome = cs_compile.compile_categorized(
            self.root,
            CompileSettings(
                groups=("day",), overlay="none", chapters=False, normalize="copy"
            ),
            out_dir=self.out,
            tool_version="0.6.0",
            prober=lambda _p: _stream(),
            pipe_runner=fake_pipe,
        )
        self.assertTrue(outcome.units[0].ok)
        self.assertEqual(len(observed_dirs), 1)
        self.assertEqual(observed_dirs[0].parent, self.out.resolve() / "by_day")
        self.assertFalse(observed_dirs[0].exists())
        self.assertEqual(len(observed_parts), 1)
        self.assertTrue(observed_parts[0].name.startswith(".1994-12-25."))
        self.assertFalse(observed_parts[0].exists())

    def test_h4_sigterm_triggers_cleanup_and_restores_handler(self) -> None:
        prior = signal.getsignal(signal.SIGTERM)
        part_seen: list[Path] = []

        def fake_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
            del payload, timeout
            out_arg = Path(str(argv[-1]).removeprefix("file:"))
            out_arg.write_bytes(b"partial")
            part_seen.append(out_arg)
            handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(handler))
            assert callable(handler)
            handler(signal.SIGTERM, None)

        with self.assertRaises(KeyboardInterrupt):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(
                    groups=("day",), overlay="none", chapters=False, normalize="copy"
                ),
                out_dir=self.out,
                tool_version="0.6.0",
                prober=lambda _p: _stream(),
                pipe_runner=fake_pipe,
            )
        self.assertEqual(signal.getsignal(signal.SIGTERM), prior)
        self.assertEqual(len(part_seen), 1)
        self.assertFalse(part_seen[0].exists())
        self.assertEqual(
            [p for p in (self.out / "by_day").iterdir()],
            [],
        )

    def test_h4_sigterm_context_skips_installation_on_worker_thread(self) -> None:
        ran = False

        def worker() -> None:
            nonlocal ran
            with cs_compile._sigterm_as_interrupt():
                ran = True

        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=5.0)
        self.assertTrue(ran)

    def test_m5_refuses_symlinks_for_out_dir_subdir_output_and_record(self) -> None:
        real_dir = Path(self._tmp.name) / "real_out"
        real_dir.mkdir()
        link_out = Path(self._tmp.name) / "link_out"
        os.symlink(real_dir, link_out)
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(
                    groups=("day",), overlay="none", chapters=False, normalize="copy"
                ),
                out_dir=link_out,
                tool_version="0.6.0",
                prober=lambda _p: _stream(),
            )

        # Symlinked by_day/ inside out_dir.
        self.out.mkdir()
        os.symlink(real_dir, self.out / "by_day")
        outcome = cs_compile.compile_categorized(
            self.root,
            CompileSettings(
                groups=("day",), overlay="none", chapters=False, normalize="copy"
            ),
            out_dir=self.out,
            tool_version="0.6.0",
            prober=lambda _p: _stream(),
        )
        self.assertFalse(outcome.units[0].ok)
        self.assertIn("symlink", outcome.units[0].reason or "")

        # Symlinked compile.json inside out_dir.
        (self.out / "by_day").unlink()
        target_json = real_dir / "other.json"
        target_json.write_text("{}", encoding="utf-8", newline="\n")
        (self.out / "compile.json").unlink(missing_ok=True)
        os.symlink(target_json, self.out / "compile.json")
        with self.assertRaises(UsageError):
            cs_compile._write_json_atomic(self.out / "compile.json", {"ok": True})

    def test_h4_run_ffmpeg_pipe_enforces_compile_memory_limit(self) -> None:
        with mock.patch.object(
            cs_compile_media.cs_proc.bounded_run,
            "run_bounded_bytes",
            return_value=mock.Mock(returncode=0, stdout=b"", stderr=b""),
        ) as bounded:
            cs_compile_media.run_ffmpeg_pipe(["ffmpeg", "-version"], b"abc", 12.0)
        bounded.assert_called_once_with(
            ["ffmpeg", "-version"],
            timeout=12.0,
            stdin_bytes=b"abc",
            memory_limit=cs_compile_media.COMPILE_MEMORY_LIMIT,
        )


if __name__ == "__main__":
    unittest.main()
