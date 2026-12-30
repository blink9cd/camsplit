"""Live ffmpeg end-to-end smoke test for cs_compile."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compile_media  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_compile import CompileSettings  # noqa: E402 - same bootstrap


def _make_clip(
    path: Path,
    *,
    color: str,
    freq: int,
    duration_s: float = 1.5,
    with_audio: bool = True,
) -> None:
    """Create a tiny valid H.264(/AAC) MP4 clip using ffmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s=160x120:r=30000/1001:d={duration_s}",
    ]
    if with_audio:
        cmd += [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:sample_rate=48000:duration={duration_s}",
        ]
    cmd += [
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
    ]
    if with_audio:
        cmd += ["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "96k"]
    cmd.append(str(path))
    cs_proc.run(cmd, 30.0)


def _probe_chapters(path: Path) -> list[dict[str, Any]]:
    """Read embedded chapters from `path` with ffprobe."""
    done = cs_proc.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_chapters",
            "-of",
            "json",
            f"file:{path}",
        ],
        30.0,
    )
    doc = json.loads(done.stdout)
    return list(doc.get("chapters", []))


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for live compile smoke tests",
)
class CompileLiveTests(unittest.TestCase):
    def test_compiles_two_dates_into_day_and_year_with_cards_audio_and_chapters(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "categorized"
            out = Path(tmp) / "compilations"
            c1 = cat / "by_year/1994/1994-12-25/tape1_clip01.mp4"
            c2 = cat / "by_year/1994/1994-12-26/tape1_clip02.mp4"
            _make_clip(c1, color="blue", freq=440, duration_s=1.5)
            _make_clip(c2, color="green", freq=660, duration_s=1.5)
            (cat / "categorize.json").write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "clips": [
                            {
                                "tape": "tape1",
                                "index": 1,
                                "start": 0.0,
                                "end": 1.5,
                                "destination": "by_year/1994/1994-12-25/tape1_clip01.mp4",
                                "vote": {"day": "1994-12-25", "time": "10:00"},
                                "scene": {
                                    "status": "ok",
                                    "detail": "Christmas morning",
                                },
                                "ok": True,
                            },
                            {
                                "tape": "tape1",
                                "index": 2,
                                "start": 1.5,
                                "end": 3.0,
                                "destination": "by_year/1994/1994-12-26/tape1_clip02.mp4",
                                "vote": {"day": "1994-12-26", "time": "12:00"},
                                "scene": {"status": "ok", "detail": "Boxing Day walk"},
                                "ok": True,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
            settings = CompileSettings(
                groups=("day", "year"),
                overlay="date-card",
                chapters=True,
                normalize="auto",
                crf=28,
                preset="ultrafast",
                audio_bitrate="96k",
            )
            outcome = cs_compile.compile_categorized(
                cat, settings, out_dir=out, tool_version="0.6.0"
            )
            self.assertTrue(all(u.ok for u in outcome.units), outcome.units)
            day1 = out / "by_day/1994/1994-12-25.mp4"
            day2 = out / "by_day/1994/1994-12-26.mp4"
            year = out / "by_year/1994.mp4"
            for mp4 in (day1, day2, year):
                self.assertTrue(mp4.is_file(), f"missing {mp4}")

            # Day 1 has 2.0s date card + 1.5s clip ~= 3.5s, stereo audio, VUI color, and poster.
            d1_info = cs_compile_media.probe_stream(day1)
            self.assertGreater(d1_info.duration, 3.0)
            self.assertLess(d1_info.duration, 4.5)
            self.assertTrue(d1_info.has_audio)
            self.assertEqual(d1_info.color_space, "smpte170m")
            self.assertEqual(d1_info.color_primaries, "smpte170m")
            self.assertEqual(d1_info.color_trc, "smpte170m")
            # Verify attached_pic mjpeg poster stream is present.
            raw_probe = json.loads(
                cs_proc.run(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_streams",
                        "-of",
                        "json",
                        f"file:{day1}",
                    ],
                    30.0,
                ).stdout
            )
            pics = [
                s
                for s in raw_probe["streams"]
                if s.get("disposition", {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(pics), 1)
            self.assertEqual(pics[0].get("codec_name"), "mjpeg")
            d1_chapters = _probe_chapters(day1)
            self.assertEqual(len(d1_chapters), 1)
            self.assertEqual(
                d1_chapters[0]["tags"]["title"], "10:00 - Christmas morning"
            )

            # Year has 2 date cards (4.0s) + 2 clips (3.0s) ~= 7.0s and 2 chapters.
            yr_info = cs_compile_media.probe_stream(year)
            self.assertGreater(yr_info.duration, 6.2)
            self.assertLess(yr_info.duration, 8.2)
            self.assertTrue(yr_info.has_audio)
            yr_chapters = _probe_chapters(year)
            self.assertEqual(len(yr_chapters), 2)
            self.assertEqual(
                [ch["tags"]["title"] for ch in yr_chapters],
                [
                    "1994-12-25 10:00 - Christmas morning",
                    "1994-12-26 12:00 - Boxing Day walk",
                ],
            )
            self.assertTrue((out / "compile.json").is_file())
            self.assertEqual(list(out.rglob("*.part.mp4")), [])

    def test_corner_date_overlay_and_silent_clip_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "categorized"
            c1 = cat / "by_year/1995/1995-07-04/silent.mp4"
            _make_clip(c1, color="red", freq=440, duration_s=1.2, with_audio=False)
            (cat / "categorize.json").write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "clips": [
                            {
                                "tape": "tape2",
                                "index": 1,
                                "start": 0.0,
                                "end": 1.2,
                                "destination": "by_year/1995/1995-07-04/silent.mp4",
                                "vote": {"day": "1995-07-04", "time": "21:00"},
                                "summary": "Fireworks",
                                "ok": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
            settings = CompileSettings(
                groups=("month",),
                overlay="corner-date",
                chapters=False,
                normalize="reencode",
                crf=28,
                preset="ultrafast",
                audio_bitrate="96k",
            )
            # Also exercises default out_dir=<categorized-dir>/compilations.
            outcome = cs_compile.compile_categorized(
                cat, settings, tool_version="0.6.0"
            )
            self.assertTrue(all(u.ok for u in outcome.units), outcome.units)
            month_mp4 = cat / "compilations/by_month/1995/1995-07.mp4"
            self.assertTrue(month_mp4.is_file())
            info = cs_compile_media.probe_stream(month_mp4)
            self.assertGreater(info.duration, 0.9)
            self.assertTrue(info.has_audio)
            self.assertEqual(_probe_chapters(month_mp4), [])

    def test_anamorphic_ntsc_sar_compiles_to_square_pixel_dar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "categorized"
            out = Path(tmp) / "compilations"
            c1 = cat / "by_year/1996/ntsc.mp4"
            c1.parent.mkdir(parents=True, exist_ok=True)
            cs_proc.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=720x480:r=30000/1001:d=1.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=48000:duration=1.0",
                    "-vf",
                    "setsar=8/9",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-crf",
                    "28",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ac",
                    "2",
                    "-ar",
                    "48000",
                    "-b:a",
                    "96k",
                    str(c1),
                ],
                30.0,
            )
            (cat / "categorize.json").write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "clips": [
                            {
                                "tape": "t1",
                                "index": 1,
                                "start": 0.0,
                                "end": 1.0,
                                "destination": "by_year/1996/ntsc.mp4",
                                "vote": {"day": "1996-06-15", "time": "12:00"},
                                "ok": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
            outcome = cs_compile.compile_categorized(
                cat,
                CompileSettings(
                    groups=("day",),
                    overlay="date-card",
                    chapters=True,
                    normalize="reencode",
                    crf=28,
                    preset="ultrafast",
                    audio_bitrate="96k",
                ),
                out_dir=out,
                tool_version="0.6.0",
            )
            self.assertTrue(outcome.units[0].ok, outcome.units)
            info = cs_compile_media.probe_stream(out / "by_day/1996/1996-06-15.mp4")
            self.assertEqual((info.width, info.height, info.sar), (640, 480, "1:1"))


if __name__ == "__main__":
    unittest.main()
