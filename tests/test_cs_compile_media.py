"""Tests for cs_compile_media: probing, compatibility, profiles, and ffmpeg argv/pipes."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile_media  # noqa: E402 - import follows the sys.path bootstrap above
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
        audio_codec="aac" if has_audio else None,
        audio_sample_rate=48000 if has_audio else None,
        audio_channels=2 if has_audio else None,
    )


class MediaHelperTests(unittest.TestCase):
    def test_parse_fps_handles_invalid_rates(self) -> None:
        self.assertEqual(cs_compile_media._parse_fps("30"), 0.0)
        self.assertEqual(cs_compile_media._parse_fps("a/b"), 0.0)
        self.assertEqual(cs_compile_media._parse_fps("0/1"), 0.0)
        self.assertEqual(cs_compile_media._parse_fps("30/0"), 0.0)
        self.assertAlmostEqual(cs_compile_media._parse_fps("30/1"), 30.0)

    def test_clean_sar_color_and_opt_int_edge_cases(self) -> None:
        self.assertEqual(cs_compile_media._clean_sar(None), "1:1")
        self.assertEqual(cs_compile_media._clean_sar("N/A"), "1:1")
        self.assertEqual(cs_compile_media._clean_sar("8:9"), "8:9")
        self.assertEqual(cs_compile_media._parse_sar("bad"), (1, 1))
        self.assertEqual(cs_compile_media._parse_sar("a:b"), (1, 1))
        self.assertEqual(cs_compile_media._parse_sar("0:9"), (1, 1))
        self.assertEqual(cs_compile_media._parse_sar("8:9"), (8, 9))
        self.assertEqual(cs_compile_media._clean_color("unknown"), "")
        self.assertEqual(cs_compile_media._clean_color("bt709"), "bt709")
        self.assertIsNone(cs_compile_media._opt_int(None))
        self.assertIsNone(cs_compile_media._opt_int(True))
        self.assertIsNone(cs_compile_media._opt_int("bad"))
        self.assertEqual(cs_compile_media._opt_int("48000"), 48000)
        self.assertIsNone(cs_compile_media._opt_str("N/A"))
        self.assertEqual(cs_compile_media._opt_str("stereo"), "stereo")
        self.assertEqual(
            cs_compile_media._parse_rotation(
                {
                    "tags": {"rotate": "not-int"},
                    "side_data_list": [
                        "ignored",
                        {"other": 1},
                        {"rotation": True},
                        {"rotation": "bad"},
                    ],
                }
            ),
            0,
        )

    def test_probe_stream_errors_and_explicit_ffprobe(self) -> None:
        def fake_run(payload: str) -> cs_compile_media.cs_proc.Runner:
            def _run(
                argv: Sequence[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                return subprocess.CompletedProcess(list(argv), 0, payload, "")

            return _run

        with self.assertRaises(InputError):
            cs_compile_media.probe_stream(
                Path("a.mp4"), runner=fake_run("not-json"), ffprobe="ffprobe"
            )
        with self.assertRaises(InputError):
            cs_compile_media.probe_stream(
                Path("a.mp4"),
                runner=fake_run(
                    json.dumps({"format": {"duration": "1"}, "streams": []})
                ),
            )
        with self.assertRaises(InputError):
            cs_compile_media.probe_stream(
                Path("a.mp4"),
                runner=fake_run(
                    json.dumps(
                        {
                            "format": {"duration": "-2.0"},
                            "streams": [
                                {"codec_type": "video", "width": 160, "height": 120}
                            ],
                        }
                    )
                ),
            )

    def test_target_profile_and_color_flags_and_argv_variants(self) -> None:
        fallback = cs_compile_media.target_profile_from(
            _stream(width=0, height=-1, fps_str="0/1", color_space="")
        )
        self.assertEqual(fallback, TargetProfile(720, 480, "30000/1001", "smpte170m"))

        hd = cs_compile_media.target_profile_from(
            _stream(width=1920, height=1080, fps_str="30/1", color_space="bt709")
        )
        self.assertEqual(hd.color_space, "bt709")

        argv_corner_silent = cs_compile_media.normalize_clip_argv(
            "ffmpeg",
            Path("c.mp4"),
            hd,
            Path("out.mp4"),
            has_audio=False,
            corner_overlay=True,
            crf=20,
            preset="fast",
            audio_bitrate="128k",
        )
        self.assertIn("pipe:0", argv_corner_silent)
        self.assertIn("-shortest", argv_corner_silent)
        self.assertIn("bt709", argv_corner_silent)

    def test_run_ffmpeg_pipe_handles_broken_pipe_from_early_exit(self) -> None:
        # Child exits nonzero immediately without reading stdin; BrokenPipeError is caught
        # and child.check() surfaces the real ProcessError.
        argv = [sys.executable, "-c", "import sys; sys.exit(2)"]
        with self.assertRaises(ProcessError):
            cs_compile_media.run_ffmpeg_pipe(argv, b"x" * (2 * 1024 * 1024), 10.0)

    def test_h3_anamorphic_sar_profile_and_normalize_filter(self) -> None:
        ntsc_43 = cs_compile_media.target_profile_from(
            StreamInfo(
                duration=4.0,
                video_codec="h264",
                video_profile="High",
                width=720,
                height=480,
                sar="8:9",
                pix_fmt="yuv420p",
                fps_str="30000/1001",
                fps=30000 / 1001,
                color_space="smpte170m",
                has_audio=True,
                audio_codec="aac",
                audio_sample_rate=48000,
                audio_channels=2,
            )
        )
        self.assertEqual((ntsc_43.width, ntsc_43.height), (640, 480))

        ntsc_169 = cs_compile_media.target_profile_from(
            StreamInfo(
                duration=4.0,
                video_codec="h264",
                video_profile="High",
                width=720,
                height=480,
                sar="32:27",
                pix_fmt="yuv420p",
                fps_str="30000/1001",
                fps=30000 / 1001,
                color_space="smpte170m",
                has_audio=True,
                audio_codec="aac",
                audio_sample_rate=48000,
                audio_channels=2,
            )
        )
        self.assertEqual((ntsc_169.width, ntsc_169.height), (854, 480))

        argv = cs_compile_media.normalize_clip_argv(
            "ffmpeg",
            Path("ana.mp4"),
            ntsc_43,
            Path("out.mp4"),
            has_audio=True,
            corner_overlay=False,
            crf=18,
            preset="medium",
            audio_bitrate="192k",
        )
        fc = argv[argv.index("-filter_complex") + 1]
        self.assertIn("scale=trunc(iw*sar/2)*2:ih,setsar=1,", fc)

    def test_h3_compat_key_checks_rotation_field_timebase_color_and_audio_fmt(
        self,
    ) -> None:
        base_doc = {
            "format": {"duration": "2.0"},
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
                    "avg_frame_rate": "30000/1001",
                    "time_base": "1/30000",
                    "field_order": "progressive",
                    "color_space": "smpte170m",
                    "color_primaries": "smpte170m",
                    "color_trc": "smpte170m",
                    "tags": {"rotate": "0"},
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "48000",
                    "channels": 2,
                    "sample_fmt": "fltp",
                    "channel_layout": "stereo",
                },
            ],
        }
        base = cs_compile_media._stream_from_doc(base_doc)
        self.assertEqual(base.rotation, 0)
        self.assertEqual(base.field_order, "progressive")
        self.assertEqual(base.time_base, "1/30000")
        self.assertEqual(base.avg_frame_rate, "30000/1001")
        self.assertEqual(base.color_primaries, "smpte170m")
        self.assertEqual(base.color_trc, "smpte170m")
        self.assertEqual(base.audio_sample_fmt, "fltp")
        self.assertEqual(base.audio_channel_layout, "stereo")

        # Rotating via side_data_list displaymatrix must break compatibility.
        rot_doc = json.loads(json.dumps(base_doc))
        rot_doc["streams"][0].pop("tags")
        rot_doc["streams"][0]["side_data_list"] = [{"rotation": -90}]
        rot = cs_compile_media._stream_from_doc(rot_doc)
        self.assertEqual(rot.rotation, 270)
        self.assertFalse(cs_compile_media.streams_compatible([base, rot]))

        for key, val in (
            ("field_order", "tt"),
            ("time_base", "1/90000"),
            ("avg_frame_rate", "25/1"),
            ("color_primaries", "bt709"),
            ("color_trc", "bt709"),
        ):
            mod = json.loads(json.dumps(base_doc))
            mod["streams"][0][key] = val
            self.assertFalse(
                cs_compile_media.streams_compatible(
                    [base, cs_compile_media._stream_from_doc(mod)]
                ),
                key,
            )

        for key, val in (("sample_fmt", "s16"), ("channel_layout", "mono")):
            mod = json.loads(json.dumps(base_doc))
            mod["streams"][1][key] = val
            self.assertFalse(
                cs_compile_media.streams_compatible(
                    [base, cs_compile_media._stream_from_doc(mod)]
                ),
                key,
            )

    def test_h4_png_card_concat_control_chars_and_mux_metadata(self) -> None:
        profile = TargetProfile(1920, 1080, "60/1", "bt709")
        payload = cs_compile_media.card_frame_payload("1994-12-25", profile)
        # Single PNG frame stays O(1) in RAM (~20-100 KiB), never 120 raw rgb24 frames (~746 MiB).
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertLess(len(payload), 256 * 1024)

        card_argv = cs_compile_media.card_encode_argv(
            "ffmpeg",
            profile,
            Path("c.mp4"),
            crf=18,
            preset="medium",
            audio_bitrate="192k",
        )
        self.assertIn("png_pipe", card_argv)
        self.assertIn("-t", card_argv)
        self.assertIn(
            "loop=loop=-1:size=1:start=0",
            card_argv[card_argv.index("-filter_complex") + 1],
        )

        for bad in (Path("a\nb.mp4"), Path("a\rb.mp4"), Path("a\x00b.mp4")):
            with self.assertRaises(UsageError):
                cs_compile_media.concat_list_bytes([bad])

        mux_argv = cs_compile_media.mux_chapters_argv(
            "ffmpeg", Path("in.mp4"), Path("out.mp4")
        )
        idx = mux_argv.index("-map_metadata")
        self.assertEqual(mux_argv[idx + 1], "0")
        c_idx = mux_argv.index("-map_chapters")
        self.assertEqual(mux_argv[c_idx + 1], "1")

    def test_target_profile_rejects_oversized_dimensions_and_sar(self) -> None:
        with self.assertRaises(InputError):
            cs_compile_media.target_profile_from(_stream(width=7681, height=480))
        with self.assertRaises(InputError):
            cs_compile_media.target_profile_from(_stream(width=720, height=7681))
        huge_sar = StreamInfo(
            duration=4.0,
            video_codec="h264",
            video_profile="High",
            width=720,
            height=480,
            sar="100:1",
            pix_fmt="yuv420p",
            fps_str="30000/1001",
            fps=30000 / 1001,
            color_space="smpte170m",
            has_audio=True,
            audio_codec="aac",
            audio_sample_rate=48000,
            audio_channels=2,
        )
        with self.assertRaises(InputError):
            cs_compile_media.target_profile_from(huge_sar)


if __name__ == "__main__":
    unittest.main()
