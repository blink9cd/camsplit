"""Regression tests for Wave 2A camsplit core hardening (CAM-01..CAM-05, CAM-07..09, CAM-12)."""

from __future__ import annotations

import errno
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_audio  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize_inputs  # noqa: E402 - same bootstrap
import cs_clean  # noqa: E402 - same bootstrap
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_clock  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_evaluate  # noqa: E402 - same bootstrap
import cs_frames  # noqa: E402 - same bootstrap
import cs_keep  # noqa: E402 - same bootstrap
import cs_locate  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_recipe  # noqa: E402 - same bootstrap
import cs_report  # noqa: E402 - same bootstrap
import cs_resume  # noqa: E402 - same bootstrap
import cs_review  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
import cs_truth  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError, UsageError  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    Boundary,
    ProbeFacts,
    StampBox,
)


def _ok_proc(argv: Sequence[str], stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(list(argv), 0, stdout, "")


def _probe_json(duration: str = "10.0") -> str:
    return json.dumps(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "r_frame_rate": "30/1",
                    "width": 640,
                    "height": 480,
                }
            ],
            "format": {"duration": duration},
        }
    )


def _sample_plan(tape: Path, clips: int = 2) -> cs_plan.Plan:
    facts = ProbeFacts(10.0 * max(clips, 1), 30.0, 640, 480, False)
    tid = cs_plan.tape_id(tape, facts)
    plan_clips = tuple(
        cs_plan.PlanClip(i, (i - 1) * 10.0, i * 10.0, (), None)
        for i in range(1, clips + 1)
    )
    return cs_plan.Plan(
        tape=tid,
        slug="tape",
        stamp_box=None,
        settings={},
        boundaries=(Boundary(10.0, 10.0, "cut", "high", "test"),) if clips > 1 else (),
        rejected=(),
        clips=plan_clips,
        tool_version="0.4.0",
    )


class Cam01DurationFailClosedTests(unittest.TestCase):
    """CAM-01: Reject non-finite/negative duration and fail closed on NaN checks."""

    def test_probe_rejects_nan_inf_and_negative_duration(self) -> None:
        for raw in ("NaN", "Infinity", "-Infinity", "-0.5"):

            def fake_runner(
                argv: Sequence[str], _timeout: float, d: str = raw
            ) -> subprocess.CompletedProcess[str]:
                return _ok_proc(argv, _probe_json(d))

            with self.subTest(raw=raw):
                with self.assertRaises(InputError):
                    cs_probe.probe(Path("tape.mp4"), runner=fake_runner)

    def test_confirm_clip_fails_closed_on_nan_duration(self) -> None:
        clip = cs_plan.PlanClip(1, 0.0, 10.0, (), None)
        bad_facts = ProbeFacts(math.nan, 30.0, 640, 480, False)
        with self.assertRaises(ProcessError):
            cs_cut.confirm_clip(
                Path("clip.mp4"),
                clip,
                30.0,
                has_audio=False,
                prober=lambda _p: bad_facts,
            )

    def test_check_cleaned_fails_closed_on_nan_video_and_audio(self) -> None:
        src = ProbeFacts(10.0, 30.0, 640, 480, True, (10.0,))
        bad_video = ProbeFacts(math.nan, 30.0, 640, 480, True, (10.0,))
        with self.assertRaises(ProcessError):
            cs_clean.check_cleaned(src, bad_video, audio=False)
        bad_audio = ProbeFacts(10.0, 30.0, 640, 480, True, (math.nan,))
        with self.assertRaises(ProcessError):
            cs_clean.check_cleaned(src, bad_audio, audio=True)


class Cam02KeepOpenHardeningTests(unittest.TestCase):
    """CAM-02: cs_keep uses O_NONBLOCK/O_NOCTTY and fstat/identity verification."""

    def test_open_flags_include_nonblock_and_noctty_when_supported(self) -> None:
        for name in ("O_NONBLOCK", "O_NOCTTY"):
            flag = getattr(os, name, 0)
            if flag:
                self.assertTrue(cs_keep._OPEN_FLAGS & flag)

    def test_copy_one_rejects_non_regular_fstat_and_inode_swap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "a.txt"
            src.write_text("hello", encoding="utf-8", newline="\n")
            dst = root / "out" / "a.txt"
            item = cs_keep.KeptFile(src, Path("a.txt"), dst)

            fake_fifo = mock.Mock(st_mode=stat.S_IFIFO | 0o600, st_dev=1, st_ino=2)
            with (
                mock.patch.object(cs_keep.os, "fstat", return_value=fake_fifo),
                self.assertRaises(OSError),
            ):
                cs_keep._copy_one(item)
            self.assertFalse(dst.exists())

            linfo = os.lstat(src)
            swapped = mock.Mock(
                st_mode=linfo.st_mode, st_dev=linfo.st_dev, st_ino=linfo.st_ino + 999
            )
            with (
                mock.patch.object(cs_keep, "_NO_FOLLOW", 0),
                mock.patch.object(cs_keep.os, "fstat", return_value=swapped),
                self.assertRaises(OSError),
            ):
                cs_keep._copy_one(item)
            self.assertFalse(dst.exists())


class Cam03BoundedRegularReadsTests(unittest.TestCase):
    """CAM-03: load_signals, load_truth, and read_splits route via read_regular_bytes."""

    def test_loaders_reject_oversize_and_non_regular_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dummy = root / "data.file"
            dummy.write_text("x", encoding="utf-8", newline="\n")
            oversize = ValueError("data.file exceeds cap")
            with mock.patch.object(cs_plan, "read_regular_bytes", side_effect=oversize):
                with self.assertRaisesRegex(InputError, "exceeds cap"):
                    cs_signals.load_signals(dummy)
                with self.assertRaisesRegex(InputError, "exceeds cap"):
                    cs_truth.load_truth(dummy)
                with self.assertRaisesRegex(InputError, "exceeds cap"):
                    cs_categorize_inputs.read_splits(dummy)


class Cam04ResumeMatchedPairTests(unittest.TestCase):
    """CAM-04: _has_cut_outputs requires a matched (splits*.csv, clips*) pair."""

    def test_partial_recut_and_mismatched_splits_are_not_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tape = root / "tape.mp4"
            tape.write_bytes(b"fake-tape-data")
            work = root / "work"
            run = work / "tape" / "run-01"
            run.mkdir(parents=True)
            plan = _sample_plan(tape, clips=2)
            cs_plan.save_plan(run / "plan.json", plan)
            (run / "report.html").write_text(
                "<html></html>", encoding="utf-8", newline="\n"
            )

            # Partial clips-2 + splits.csv pointing at clips (which is missing clip02).
            clips1 = run / "clips"
            clips1.mkdir()
            (clips1 / "tape_clip01.mp4").write_bytes(b"c1")
            clips2 = run / "clips-2"
            clips2.mkdir()
            (clips2 / "tape_clip01.mp4").write_bytes(b"c1")
            (run / "splits.csv").write_text(
                "clip,file,start,end,duration,flags,first_stamp\n"
                "1,clips/tape_clip01.mp4,0.000,10.000,10.000,,\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertIsNone(
                cs_resume.completed_run(tape, work, "tape", need_cut=True)
            )

            # Completing clips + splits.csv with all planned clips makes it complete.
            (clips1 / "tape_clip02.mp4").write_bytes(b"c2")
            (run / "splits.csv").write_text(
                "clip,file,start,end,duration,flags,first_stamp\n"
                "1,clips/tape_clip01.mp4,0.000,10.000,10.000,,\n"
                "2,clips/tape_clip02.mp4,10.000,20.000,10.000,,\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(
                cs_resume.completed_run(tape, work, "tape", need_cut=True), run
            )


class Cam05BoundedMediaCallsTests(unittest.TestCase):
    """CAM-05: probe, locate, cut, and report default to cs_proc.run_bounded."""

    def test_four_media_sites_use_run_bounded(self) -> None:
        calls: list[int] = []

        def fake_bounded(
            argv: Sequence[str], timeout: float, *, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            calls.append(memory_limit)
            if "ffprobe" in argv[0]:
                return _ok_proc(argv, _probe_json("10.0"))
            return _ok_proc(argv, "")

        with (
            mock.patch.object(cs_proc, "require_tool", side_effect=lambda n: n),
            mock.patch.object(cs_proc, "run_bounded", side_effect=fake_bounded),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp)
            in_dir = root / "in"
            in_dir.mkdir()
            tape = in_dir / "tape.mp4"
            tape.write_bytes(b"tape")
            cs_probe.probe(tape)
            self.assertEqual(len(calls), 1)
            self.assertGreater(calls[-1], 0)

            facts = ProbeFacts(10.0, 30.0, 640, 480, False)
            cs_locate.locate_stamp(tape, facts, root / "scratch")
            self.assertGreater(len(calls), 1)

            run_dir = root / "work" / "run-01"
            run_dir.mkdir(parents=True)
            plan = _sample_plan(tape, clips=1)
            cs_report.write_report(run_dir, plan, tape)
            before_cut = len(calls)
            self.assertGreater(before_cut, 2)

            # Verify cut_tape's default runner invokes cs_proc.run_bounded.
            plan_path = run_dir / "plan.json"
            cs_plan.save_plan(plan_path, plan)

            def _fake_cut_bounded(
                argv: Sequence[str], timeout: float, *, memory_limit: int
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                calls.append(memory_limit)
                Path(argv[-1].removeprefix("file:")).write_bytes(b"clip")
                return _ok_proc(argv, "")

            with mock.patch.object(
                cs_proc, "run_bounded", side_effect=_fake_cut_bounded
            ):
                cs_cut.cut_tape(
                    tape, plan_path, cs_cut.EncodeSettings(), prober=lambda _p: facts
                )
            self.assertEqual(len(calls), before_cut + 1)


class Cam07RecipeRecursionTests(unittest.TestCase):
    """CAM-07: parse_recipe catches RecursionError as UsageError."""

    def test_deeply_nested_json_raises_usage_error(self) -> None:
        with (
            mock.patch.object(
                cs_recipe.json,
                "loads",
                side_effect=RecursionError("max recursion depth"),
            ),
            self.assertRaises(UsageError),
        ):
            cs_recipe.parse_recipe("[]")


class Cam08TimeoutCapTests(unittest.TestCase):
    """CAM-08: Duration-scaled subprocess timeouts are capped at a finite maximum."""

    def test_all_six_timeout_sites_cap_huge_duration(self) -> None:
        huge = 1e9
        cap = cs_proc.MAX_DURATION_TIMEOUT_S
        self.assertLessEqual(cs_cut.encode_timeout(huge), cap)
        self.assertLessEqual(cs_transcribe.whisper_timeout(huge), cap)

        seen: list[float] = []

        def fake_iter_planes(
            _path: Path, **kwargs: object
        ) -> list[tuple[float, np.ndarray]]:
            timeout = kwargs["timeout"]
            assert isinstance(timeout, float)
            seen.append(timeout)
            return []

        with mock.patch.object(cs_frames, "iter_planes", side_effect=fake_iter_planes):
            list(cs_frames.stream_features(Path("t.mp4"), huge))
            cs_evaluate._gray_frames(Path("t.mp4"), huge)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(t <= cap for t in seen))

        audio_timeouts: list[float] = []

        def fake_stream_raw(
            _argv: Sequence[str], _frame_bytes: int, timeout: float
        ) -> list[bytes]:
            audio_timeouts.append(timeout)
            return []

        with (
            mock.patch.object(cs_proc, "require_tool", return_value="ffmpeg"),
            mock.patch.object(cs_proc, "stream_raw", side_effect=fake_stream_raw),
        ):
            cs_audio.stream_audio(Path("t.mp4"), huge, has_audio=True)
        self.assertEqual(audio_timeouts, [cap])

        clock_timeouts: list[float] = []

        def fake_clock_planes(
            _path: Path, **kwargs: object
        ) -> list[tuple[float, np.ndarray]]:
            timeout = kwargs["timeout"]
            assert isinstance(timeout, float)
            clock_timeouts.append(timeout)
            return []

        seen_t: list[float] = []

        def _rec_bounded(
            argv: Sequence[str], timeout: float, **_kw: object
        ) -> subprocess.CompletedProcess[str]:
            seen_t.append(timeout)
            return _ok_proc(argv, "")

        def _rec_crops(
            _t: Sequence[float],
            _g: Sequence[np.ndarray],
            _l: float,
            ocr: cs_clock.Ocr,
        ) -> tuple[tuple[object, ...], str]:
            ocr([np.zeros((4, 4), dtype=np.uint8)])
            return (), ""

        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            with (
                mock.patch.object(cs_proc, "run_bounded", side_effect=_rec_bounded),
                mock.patch.object(cs_proc, "require_tool", return_value="tesseract"),
                mock.patch.object(
                    cs_frames, "iter_planes", side_effect=fake_clock_planes
                ),
                mock.patch.object(cs_clock, "read_crops", side_effect=_rec_crops),
            ):
                cs_transcribe.transcribe(
                    Path("c.mp4"),
                    duration=huge,
                    ffmpeg="ffmpeg",
                    whisper="whisper-cli",
                    model=scratch / "m.bin",
                    vad_model=scratch / "v.bin",
                    language="en",
                    scratch=scratch,
                )
                cs_clock.read_clock(
                    Path("t.mp4"),
                    ProbeFacts(huge, 30.0, 640, 480, False),
                    StampBox(0, 0, 10, 10, 200),
                    scratch,
                )
        self.assertEqual(clock_timeouts, [cap])
        self.assertEqual(seen_t, [cap, cap, cap])


class Cam09OsErrorBytesTests(unittest.TestCase):
    """CAM-09: os_error_reason hides folder paths on POSIX bytes filenames."""

    def test_bytes_filename_strips_folder(self) -> None:
        exc = OSError(errno.ENOENT, "No such file", b"/secret/user/dir/clip.mp4")
        reason = cs_clean_run.os_error_reason(exc)
        self.assertNotIn("secret", reason)
        self.assertIn("clip.mp4", reason)


class Cam12CoreHardeningBundleTests(unittest.TestCase):
    """CAM-12 (core): synth lexists, bounded scratch cache read, and review backup size limit."""

    def test_synth_check_target_refuses_dangling_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.mp4"
            with mock.patch.object(
                os.path, "lexists", side_effect=lambda p: Path(p) == out
            ):
                with self.assertRaises(UsageError):
                    cs_synth_write._check_target(out, 640, 480)

    def test_scratch_record_caches_uses_bounded_regular_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            cache = work / "cache"
            cache.mkdir()
            (work / cs_scratch.CACHES_FILE).write_text(
                "cache\n", encoding="utf-8", newline="\n"
            )
            with (
                mock.patch.object(
                    cs_plan,
                    "read_regular_bytes",
                    side_effect=ValueError("too big"),
                ),
                self.assertRaises(UsageError),
            ):
                cs_scratch.record_caches(work, [cache])

    def test_review_remap_wraps_oversize_backup_as_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run-01"
            thumbs = run / "thumbs"
            thumbs.mkdir(parents=True)
            tape = Path(tmp) / "tape.mp4"
            tape.write_bytes(b"tape")
            plan = _sample_plan(tape, clips=2)
            (thumbs / "b01_before.jpg").write_bytes(b"jpg")
            real_read = cs_review.read_regular_bytes
            calls = 0

            def fake_read(p: Path, *, max_bytes: int) -> bytes:
                nonlocal calls
                calls += 1
                if calls == 3:
                    raise ValueError("oversize backup")
                return real_read(p, max_bytes=max_bytes)

            with (
                mock.patch.object(
                    cs_review, "read_regular_bytes", side_effect=fake_read
                ),
                self.assertRaises(UsageError),
            ):
                cs_review.remap_thumbnails_atomic(run, plan, plan)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
