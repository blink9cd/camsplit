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
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap


def _stream(*, duration: float = 2.0, width: int = 720) -> StreamInfo:
    return StreamInfo(
        duration=duration,
        video_codec="h264",
        video_profile="High",
        width=width,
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
        self.assertEqual(
            observed_dirs[0].parent, self.out.resolve() / "by_day" / "1994"
        )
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
            [p for p in (self.out / "by_day" / "1994").iterdir()],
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

        # Symlinked by_day/ inside out_dir raises UsageError directly.
        self.out.mkdir()
        os.symlink(real_dir, self.out / "by_day")
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(
                    groups=("day",), overlay="none", chapters=False, normalize="copy"
                ),
                out_dir=self.out,
                tool_version="0.6.0",
                runner=mock.Mock(),
                prober=lambda _p: _stream(),
            )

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

    def test_compile_contract_empty_units_overwrite_and_area(self) -> None:
        # Empty units -> UsageError.
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(groups=("day",), years=("1999",)),
                out_dir=self.out,
                tool_version="0.6.1",
                prober=lambda _p: _stream(),
            )
        # Explicit --out-dir inside categorized_dir -> UsageError.
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(groups=("day",)),
                out_dir=self.root / "nested",
                tool_version="0.6.1",
                prober=lambda _p: _stream(),
            )
        # Existing compile.json -> UsageError (refuse overwrite).
        self.out.mkdir(exist_ok=True)
        (self.out / "compile.json").write_text("{}", encoding="utf-8", newline="\n")
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(groups=("day",)),
                out_dir=self.out,
                tool_version="0.6.1",
                prober=lambda _p: _stream(),
            )

    def test_audio_cleaned_skips_double_norm_and_mux_omits_chapters(self) -> None:
        argv_clean = cs_compile_media.normalize_clip_argv(
            "ffmpeg",
            Path("c.mp4"),
            cs_compile_media.TargetProfile(720, 480, "30000/1001", "smpte170m"),
            Path("out.mp4"),
            has_audio=True,
            corner_overlay=False,
            crf=18,
            preset="medium",
            audio_bitrate="192k",
            audio_cleaned=True,
        )
        fc = argv_clean[argv_clean.index("-filter_complex") + 1]
        self.assertNotIn("dynaudnorm", fc)
        self.assertNotIn("alimiter", fc)
        self.assertIn("-nostdin", argv_clean)

        mux = cs_compile_media.mux_chapters_argv(
            "ffmpeg", Path("in.mp4"), Path("out.mp4"), poster=None, with_chapters=False
        )
        self.assertNotIn("-map_chapters", mux)

    def test_compile_media_and_load_reject_bad_dims_and_drive_paths(self) -> None:
        with self.assertRaises(UsageError):
            cs_compile.cs_compile_load._safe_child(self.root, "C:evil.mp4")
        with self.assertRaises(InputError):
            cs_compile_media._stream_from_doc(
                {
                    "format": {"duration": "5.0"},
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 0,
                            "height": 480,
                            "r_frame_rate": "30/1",
                        }
                    ],
                }
            )
        self.assertEqual(
            cs_compile_media._parse_rotation({"side_data_list": [{"rotation": "inf"}]}),
            0,
        )

    def test_compile_write_json_atomic_and_unit_edges(self) -> None:
        import subprocess
        import cs_compile_load
        import cs_publish

        def _ok_run(
            _argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, "", "")

        existing = self.root / "existing.json"
        existing.write_bytes(b"{}")
        with self.assertRaises(UsageError):
            cs_compile._write_json_atomic(existing, {"ok": True})

        clip_a = self.root / "a.mp4"
        clip_b = self.root / "b.mp4"
        clip_a.write_bytes(b"a")
        clip_b.write_bytes(b"b")
        c1 = cs_compile_load.CompileClip(
            path=clip_a,
            relpath="by_day/1997-06-14/a.mp4",
            day="1997-06-14",
            time="10:00",
            tape="t1",
            start=0.0,
            summary="A",
            audio_cleaned=False,
        )
        c2 = cs_compile_load.CompileClip(
            path=clip_b,
            relpath="by_day/1997-06-14/b.mp4",
            day="1997-06-14",
            time="10:05",
            tape="t1",
            start=5.0,
            summary="B",
            audio_cleaned=False,
        )
        unit_incompat = cs_compile_load.CompileUnit(
            kind="day",
            key="1997-06-14",
            output=self.out / "1997-06-14.mp4",
            clips=(c1, c2),
        )
        self.out.mkdir(exist_ok=True)
        cache = cs_compile.SegmentCache(self.out)
        with self.assertRaises(UsageError):
            cs_compile._compile_unit(
                unit_incompat,
                self.out,
                CompileSettings(normalize="copy", overlay="none"),
                cache,
                ffmpeg="ffmpeg",
                runner=_ok_run,
                pipe_runner=lambda _a, _b, _t: None,
                prober=lambda p: (
                    _stream(width=720) if p == clip_a else _stream(width=1920)
                ),
            )
        unit_one = cs_compile_load.CompileUnit(
            kind="day",
            key="1997-06-14",
            output=self.out / "1997-06-14.mp4",
            clips=(c1,),
        )
        with (
            mock.patch.object(
                cs_publish, "publish_file", side_effect=FileExistsError("exists")
            ),
            mock.patch.object(
                cs_compile.cs_compile_poster, "extract_poster_frame", return_value=None
            ),
            self.assertRaises(UsageError),
        ):
            cs_compile._compile_unit(
                unit_one,
                self.out,
                CompileSettings(normalize="copy", overlay="none", chapters=False),
                cache,
                ffmpeg="ffmpeg",
                runner=_ok_run,
                pipe_runner=lambda _a, _b, _t: None,
                prober=lambda _p: _stream(),
            )

    def test_compile_cli_type_rejects_bad_int(self) -> None:
        import argparse
        import cs_compile_cli

        with self.assertRaises(argparse.ArgumentTypeError):
            cs_compile_cli._cli_type(int)("not-an-int")

    def test_compile_load_symlink_and_audio_cleaned_edges(self) -> None:
        import cs_compile_load

        if sys.platform == "darwin":
            cs_compile_load.refuse_symlink_parents(
                Path("/var/nonexistent-camsplit-test-dir")
            )

        clean_dir = self.root / "cleaned"
        clean_dir.mkdir()
        (clean_dir / "clean.json").write_bytes(
            json.dumps({"settings": {"audio": {"codec": "aac"}}}).encode("utf-8")
        )
        self.assertTrue(
            cs_compile_load._is_audio_cleaned(str(clean_dir / "clip.mp4"), {})
        )
        bad_clean = self.root / "bad_clean"
        bad_clean.mkdir()
        (bad_clean / "clean.json").write_bytes(b"{not-json")
        self.assertFalse(
            cs_compile_load._is_audio_cleaned(str(bad_clean / "clip.mp4"), {})
        )

    def test_categorize_inputs_handles_permission_errors(self) -> None:
        import cs_categorize_inputs

        run_dir = self.root / "tape" / "run-01"
        run_dir.mkdir(parents=True)
        with (
            mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")),
            self.assertRaises(InputError),
        ):
            cs_categorize_inputs.clip_files(run_dir)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            self.assertEqual(
                cs_categorize_inputs._latest_signals(run_dir), run_dir / "signals.json"
            )


if __name__ == "__main__":
    unittest.main()
