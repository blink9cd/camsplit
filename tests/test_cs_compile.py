"""Unit tests for cs_compile and cs_compile_media (loading, grouping, normalization, record)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compile_media  # noqa: E402 - same bootstrap
from cs_compile import CompileSettings  # noqa: E402 - same bootstrap
from cs_compile_media import StreamInfo, TargetProfile  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError, UsageError  # noqa: E402 - same bootstrap


def _stream(
    *,
    duration: float = 4.0,
    width: int = 720,
    height: int = 480,
    fps_str: str = "30000/1001",
    color_space: str = "smpte170m",
    has_audio: bool = True,
    audio_codec: str | None = "aac",
    audio_sample_rate: int | None = 48000,
    audio_channels: int | None = 2,
) -> StreamInfo:
    return StreamInfo(
        duration=duration,
        video_codec="h264",
        video_profile="High",
        width=width,
        height=height,
        sar="1:1",
        pix_fmt="yuv420p",
        fps_str=fps_str,
        fps=cs_compile_media._parse_fps(fps_str),
        color_space=color_space,
        has_audio=has_audio,
        audio_codec=audio_codec if has_audio else None,
        audio_sample_rate=audio_sample_rate if has_audio else None,
        audio_channels=audio_channels if has_audio else None,
    )


def _write_categorize(
    root: Path,
    clips: list[dict[str, object]],
    *,
    rename_map: object | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "categorize.json").write_text(
        json.dumps({"schema": 2, "clips": clips}), encoding="utf-8", newline="\n"
    )
    if rename_map is not None:
        notes = root / "notes"
        notes.mkdir(parents=True, exist_ok=True)
        (notes / "rename_map.json").write_text(
            json.dumps(rename_map), encoding="utf-8", newline="\n"
        )
    return root


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mp4-stub")
    return path


class GroupParsingTests(unittest.TestCase):
    def test_expands_group_specs(self) -> None:
        self.assertEqual(cs_compile.parse_group_spec("day+year"), ("day", "year"))
        self.assertEqual(cs_compile.parse_group_spec("all"), ("day", "month", "year"))
        self.assertEqual(cs_compile.parse_group_spec("month"), ("month",))
        self.assertEqual(cs_compile.parse_group_spec("year,day"), ("day", "year"))

    def test_invalid_group_spec_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cs_compile.parse_group_spec("")
        with self.assertRaises(ValueError):
            cs_compile.parse_group_spec("decade")


class LoadAndSortTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "cat"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sorts_chronologically_never_by_index_and_skips_undated(self) -> None:
        _touch(self.root / "by_year/1994/1994-12-25/t2_clip01.mp4")
        _touch(self.root / "by_year/1994/1994-12-25/t1_clip05.mp4")
        _touch(self.root / "by_year/1994/1994-12-24/t1_clip09.mp4")
        _touch(self.root / "undated/t1_clip02.mp4")
        _write_categorize(
            self.root,
            [
                {
                    "tape": "t2",
                    "index": 1,
                    "start": 10.0,
                    "end": 20.0,
                    "destination": "by_year/1994/1994-12-25/t2_clip01.mp4",
                    "vote": {"day": "1994-12-25", "time": "14:00"},
                    "scene": {"status": "ok", "detail": "Afternoon sledding"},
                    "ok": True,
                },
                {
                    "tape": "t1",
                    "index": 5,
                    "start": 5.0,
                    "end": 15.0,
                    "destination": "by_year/1994/1994-12-25/t1_clip05.mp4",
                    "vote": {"day": "1994-12-25", "time": None},
                    "ok": True,
                },
                {
                    "tape": "t1",
                    "index": 9,
                    "start": 0.0,
                    "end": 8.0,
                    "destination": "by_year/1994/1994-12-24/t1_clip09.mp4",
                    "vote": {"day": "1994-12-24", "time": "19:30"},
                    "ok": True,
                },
                {
                    "tape": "t1",
                    "index": 2,
                    "start": 1.0,
                    "end": 4.0,
                    "destination": "undated/t1_clip02.mp4",
                    "vote": {"day": None, "time": None},
                    "ok": True,
                },
            ],
        )
        clips, skipped = cs_compile.load_categorized_clips(self.root)
        self.assertEqual(
            [(c.day, c.time, c.tape, c.start) for c in clips],
            [
                ("1994-12-24", "19:30", "t1", 0.0),
                ("1994-12-25", None, "t1", 5.0),
                ("1994-12-25", "14:00", "t2", 10.0),
            ],
        )
        self.assertEqual(clips[2].summary, "Afternoon sledding")
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0].reason, "undated")

    def test_resolves_paths_through_rename_map_fallback(self) -> None:
        renamed = _touch(self.root / "by_year/1994/1994-12-25/christmas_morning.mp4")
        _write_categorize(
            self.root,
            [
                {
                    "tape": "t1",
                    "index": 1,
                    "start": 0.0,
                    "end": 10.0,
                    "destination": "by_year/1994/1994-12-25/t1_clip01.mp4",
                    "vote": {"day": "1994-12-25", "time": "09:00"},
                    "ok": True,
                }
            ],
            rename_map={
                "by_year/1994/1994-12-25/t1_clip01.mp4": (
                    "by_year/1994/1994-12-25/christmas_morning.mp4"
                )
            },
        )
        clips, skipped = cs_compile.load_categorized_clips(self.root)
        self.assertEqual(len(skipped), 0)
        self.assertEqual(clips[0].path, renamed.resolve())

    def test_rejects_path_traversal_and_symlinks(self) -> None:
        outside = _touch(Path(self._tmp.name) / "outside.mp4")
        _write_categorize(
            self.root,
            [
                {
                    "tape": "t1",
                    "index": 1,
                    "start": 0.0,
                    "end": 5.0,
                    "destination": "../outside.mp4",
                    "vote": {"day": "1994-12-25", "time": "09:00"},
                    "ok": True,
                }
            ],
        )
        with self.assertRaises(UsageError):
            cs_compile.load_categorized_clips(self.root)

        link_path = self.root / "by_year/1994/1994-12-25/link.mp4"
        link_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(outside, link_path)
        _write_categorize(
            self.root,
            [
                {
                    "tape": "t1",
                    "index": 1,
                    "start": 0.0,
                    "end": 5.0,
                    "destination": "by_year/1994/1994-12-25/link.mp4",
                    "vote": {"day": "1994-12-25", "time": "09:00"},
                    "ok": True,
                }
            ],
        )
        with self.assertRaises(UsageError):
            cs_compile.load_categorized_clips(self.root)

    def test_missing_categorize_json_raises_input_error(self) -> None:
        self.root.mkdir(parents=True)
        with self.assertRaises(InputError):
            cs_compile.load_categorized_clips(self.root)


class StreamCompatibilityTests(unittest.TestCase):
    def test_detects_compatible_and_incompatible_streams(self) -> None:
        base = _stream()
        self.assertTrue(cs_compile_media.streams_compatible([base]))
        self.assertTrue(cs_compile_media.streams_compatible([base, _stream()]))
        self.assertFalse(
            cs_compile_media.streams_compatible([base, _stream(color_space="bt709")])
        )
        self.assertFalse(
            cs_compile_media.streams_compatible([base, _stream(has_audio=False)])
        )

    def test_derives_even_target_profile(self) -> None:
        profile = cs_compile_media.target_profile_from(
            _stream(width=719, height=479, color_space="bt709")
        )
        self.assertEqual(profile.width, 720)
        self.assertEqual(profile.height, 480)
        self.assertEqual(profile.color_space, "bt709")

    def test_probe_stream_parses_ffprobe_json(self) -> None:
        payload = json.dumps(
            {
                "format": {"duration": "3.5"},
                "streams": [
                    {
                        "codec_type": "video",
                        "codec_name": "h264",
                        "profile": "High",
                        "width": 720,
                        "height": 480,
                        "sample_aspect_ratio": "1:1",
                        "pix_fmt": "yuv420p",
                        "r_frame_rate": "30000/1001",
                        "color_space": "smpte170m",
                    },
                    {
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "sample_rate": "48000",
                        "channels": 2,
                    },
                ],
            }
        )

        def fake_run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del timeout
            return subprocess.CompletedProcess(list(argv), 0, payload, "")

        info = cs_compile_media.probe_stream(Path("clip.mp4"), runner=fake_run)
        self.assertEqual(info.width, 720)
        self.assertEqual(info.color_space, "smpte170m")
        self.assertTrue(info.has_audio)
        self.assertEqual(info.audio_sample_rate, 48000)


class CompileOrchestrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "cat"
        self.out = Path(self._tmp.name) / "out"
        _touch(self.root / "by_year/1994/1994-12-25/c1.mp4")
        _touch(self.root / "by_year/1994/1994-12-26/c2.mp4")
        _write_categorize(
            self.root,
            [
                {
                    "tape": "t1",
                    "index": 1,
                    "start": 0.0,
                    "end": 4.0,
                    "destination": "by_year/1994/1994-12-25/c1.mp4",
                    "vote": {"day": "1994-12-25", "time": "10:00"},
                    "ok": True,
                },
                {
                    "tape": "t1",
                    "index": 2,
                    "start": 4.0,
                    "end": 8.0,
                    "destination": "by_year/1994/1994-12-26/c2.mp4",
                    "vote": {"day": "1994-12-26", "time": "11:00"},
                    "ok": True,
                },
            ],
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_copy_mode_refuses_overlay(self) -> None:
        settings = CompileSettings(normalize="copy", overlay="date-card")
        with self.assertRaises(UsageError):
            cs_compile.compile_categorized(
                self.root, settings, out_dir=self.out, tool_version="0.6.0"
            )

    def test_continue_on_error_records_failure_and_writes_compile_json(self) -> None:
        calls = 0

        def fake_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
            nonlocal calls
            del payload, timeout
            calls += 1
            out_arg = str(argv[-1]).removeprefix("file:")
            if "1994-12-26" in out_arg:
                raise ProcessError("simulated encode failure")
            Path(out_arg).write_bytes(b"ok")

        settings = CompileSettings(
            groups=("day",),
            overlay="none",
            chapters=False,
            normalize="copy",
        )
        outcome = cs_compile.compile_categorized(
            self.root,
            settings,
            out_dir=self.out,
            tool_version="0.6.0",
            prober=lambda _p: _stream(),
            pipe_runner=fake_pipe,
        )
        self.assertEqual(len(outcome.units), 2)
        self.assertEqual(sum(u.ok for u in outcome.units), 1)
        self.assertEqual(sum(not u.ok for u in outcome.units), 1)
        record = json.loads((self.out / "compile.json").read_text(encoding="utf-8"))
        self.assertEqual(record["passed"], 1)
        self.assertEqual(record["failed"], 1)
        self.assertEqual(record["units"][0]["output"], "by_day/1994/1994-12-25.mp4")
        self.assertTrue((self.out / "by_day/1994/1994-12-25.mp4").is_file())
        self.assertFalse((self.out / "by_day/1994/1994-12-26.mp4").exists())
        self.assertEqual(list(self.out.rglob("*.part.mp4")), [])

    def test_auto_copy_uses_copy_only_when_overlay_none_and_compatible(self) -> None:
        def fake_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
            del payload, timeout
            out_arg = str(argv[-1]).removeprefix("file:")
            Path(out_arg).write_bytes(b"ok")

        settings = CompileSettings(
            groups=("year",),
            overlay="none",
            chapters=False,
            normalize="auto",
        )
        outcome = cs_compile.compile_categorized(
            self.root,
            settings,
            out_dir=self.out,
            tool_version="0.6.0",
            prober=lambda _p: _stream(),
            pipe_runner=fake_pipe,
        )
        self.assertTrue(outcome.units[0].ok)
        self.assertEqual(outcome.units[0].mode_used, "copy")
        self.assertEqual(
            outcome.units[0].output,
            self.out.resolve() / "by_year/1994.mp4",
        )

    def test_filters_by_day_month_and_year(self) -> None:
        clips, _ = cs_compile.load_categorized_clips(self.root)
        only_25 = cs_compile.filter_clips(clips, days=("1994-12-25",))
        self.assertEqual([c.day for c in only_25], ["1994-12-25"])
        only_month = cs_compile.filter_clips(clips, months=("1994-12",))
        self.assertEqual(len(only_month), 2)
        only_other_year = cs_compile.filter_clips(clips, years=("1995",))
        self.assertEqual(only_other_year, [])

    def test_target_profile_defaults_for_missing_color_and_bad_fps(self) -> None:
        profile = cs_compile_media.target_profile_from(
            _stream(fps_str="0/1", color_space="")
        )
        self.assertEqual(profile, TargetProfile(720, 480, "30000/1001", "smpte170m"))
        self.assertIsNotNone(mock)

    def test_m6_run_scoped_cache_reuses_normalized_clips_and_cards_across_day_and_year(
        self,
    ) -> None:
        clip_encodes = 0
        card_encodes = 0

        def fake_run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            nonlocal clip_encodes
            del timeout
            out_arg = Path(str(argv[-1]).removeprefix("file:"))
            if "-frames:v" not in argv:
                clip_encodes += 1
                out_arg.write_bytes(b"norm-clip")
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        def fake_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
            nonlocal card_encodes
            del payload, timeout
            if "png_pipe" in argv:
                card_encodes += 1
            out_arg = Path(str(argv[-1]).removeprefix("file:"))
            out_arg.write_bytes(b"ok")

        outcome = cs_compile.compile_categorized(
            self.root,
            CompileSettings(
                groups=("day", "year"),
                overlay="date-card",
                chapters=True,
                normalize="reencode",
            ),
            out_dir=self.out,
            tool_version="0.6.0",
            runner=fake_run,
            pipe_runner=fake_pipe,
            prober=lambda _p: _stream(),
        )
        self.assertTrue(all(u.ok for u in outcome.units), outcome.units)
        # 2 clips across 2 days + 1 year = 3 units, but each clip and card encodes ONCE.
        self.assertEqual(clip_encodes, 2)
        self.assertEqual(card_encodes, 2)
        # Cache tempdir is cleaned up on exit.
        self.assertEqual(list(self.out.glob(".camsplit-compile-cache-*")), [])

    def test_l3_chapter_titles_include_time_and_omit_redundant_day_in_by_day(
        self,
    ) -> None:
        timed = cs_compile.CompileClip(
            path=Path("c1.mp4"),
            relpath="c1.mp4",
            day="1994-12-25",
            time="10:00",
            tape="t1",
            start=0.0,
            summary="Opening presents",
        )
        untimed = cs_compile.CompileClip(
            path=Path("c2.mp4"),
            relpath="c2.mp4",
            day="1994-12-25",
            time=None,
            tape="t1",
            start=10.0,
            summary="Dinner",
        )
        self.assertEqual(
            cs_compile._chapter_title(timed, kind="day"), "10:00 - Opening presents"
        )
        self.assertEqual(cs_compile._chapter_title(untimed, kind="day"), "Dinner")
        self.assertEqual(
            cs_compile._chapter_title(timed, kind="year"),
            "1994-12-25 10:00 - Opening presents",
        )
        self.assertEqual(
            cs_compile._chapter_title(untimed, kind="month"), "1994-12-25 - Dinner"
        )


if __name__ == "__main__":
    unittest.main()
