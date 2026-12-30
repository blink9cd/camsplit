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
        with self.assertRaises(InputError):
            cs_compile_media.target_profile_from(
                _stream(width=0, height=-1, fps_str="0/1", color_space="")
            )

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
                    "color_transfer": "smpte170m",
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
            ("color_transfer", "bt709"),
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

    def test_m5_probe_reads_color_transfer_skips_attached_pic_and_emits_vui_flags(
        self,
    ) -> None:
        self.assertIn("color_transfer", cs_compile_media._STREAM_ENTRIES)
        self.assertNotIn("color_trc", cs_compile_media._STREAM_ENTRIES)
        doc = {
            "format": {"duration": "3.0"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "mjpeg",
                    "width": 320,
                    "height": 240,
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 720,
                    "height": 480,
                    "r_frame_rate": "30000/1001",
                    "color_space": "smpte170m",
                    "color_primaries": "smpte170m",
                    "color_transfer": "smpte170m",
                    "disposition": {"attached_pic": 0},
                },
            ],
        }
        info = cs_compile_media._stream_from_doc(doc)
        self.assertEqual(info.width, 720)
        self.assertEqual(info.color_trc, "smpte170m")

        sd_flags = cs_compile_media._color_flags("smpte170m")
        self.assertIn("-color_range", sd_flags)
        self.assertIn("tv", sd_flags)
        self.assertIn("-x264-params", sd_flags)
        self.assertIn(
            "colorprim=smpte170m:transfer=smpte170m:colormatrix=smpte170m", sd_flags
        )

    def test_h6_normalize_audio_loudness_afade_apad_pts_and_v0_map(self) -> None:
        profile = TargetProfile(640, 480, "30000/1001", "smpte170m")
        argv = cs_compile_media.normalize_clip_argv(
            "ffmpeg",
            Path("clip.mp4"),
            profile,
            Path("out.mp4"),
            has_audio=True,
            corner_overlay=False,
            crf=18,
            preset="medium",
            audio_bitrate="192k",
            duration=5.0,
        )
        fc = argv[argv.index("-filter_complex") + 1]
        self.assertIn("[0:v:0]setpts=PTS-STARTPTS,", fc)
        self.assertIn("asetpts=PTS-STARTPTS", fc)
        self.assertIn(
            "dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled", fc
        )
        self.assertIn("afade=t=in:d=0.04", fc)
        self.assertIn("afade=t=out:st=4.960:d=0.04", fc)
        self.assertIn("apad", fc)
        self.assertIn("-t", argv)
        self.assertEqual(argv[argv.index("-t") + 1], "5.000000")
        self.assertIn("-video_track_timescale", argv)
        self.assertEqual(argv[argv.index("-video_track_timescale") + 1], "30000")

    def test_l3_card_exact_frames_and_modal_target_profile(self) -> None:
        profile = TargetProfile(640, 480, "30000/1001", "smpte170m")
        argv = cs_compile_media.card_encode_argv(
            "ffmpeg",
            profile,
            Path("card.mp4"),
            crf=18,
            preset="medium",
            audio_bitrate="192k",
        )
        self.assertIn("-frames:v", argv)
        self.assertEqual(argv[argv.index("-frames:v") + 1], "60")
        self.assertIn("-video_track_timescale", argv)
        self.assertEqual(argv[argv.index("-video_track_timescale") + 1], "30000")

        # Modal selection: 2x 720x480 beats 1x 1920x1080.
        sd = _stream(width=720, height=480)
        hd = _stream(width=1920, height=1080, color_space="bt709")
        modal = cs_compile_media.target_profile_from([hd, sd, sd])
        self.assertEqual((modal.width, modal.height), (720, 480))
        # Tie-break: 1x 720x480 vs 1x 1920x1080 picks largest pixel area (1920x1080).
        tied = cs_compile_media.target_profile_from([sd, hd])
        self.assertEqual((tied.width, tied.height), (1920, 1080))
        # Rotated 90/270-degree clip swaps width and height.
        portrait = cs_compile_media.target_profile_from(
            StreamInfo(
                duration=2.0,
                video_codec="h264",
                video_profile="High",
                width=720,
                height=480,
                sar="1:1",
                pix_fmt="yuv420p",
                fps_str="30/1",
                fps=30.0,
                color_space="smpte170m",
                has_audio=True,
                audio_codec="aac",
                audio_sample_rate=48000,
                audio_channels=2,
                rotation=90,
            )
        )
        self.assertEqual((portrait.width, portrait.height), (480, 720))
        with self.assertRaises(InputError):
            cs_compile_media.target_profile_from([])

    def test_m3_mux_poster_and_chapters_argv(self) -> None:
        both = cs_compile_media.mux_chapters_argv(
            "ffmpeg",
            Path("concat.mp4"),
            Path("out.mp4"),
            poster=Path("poster.jpg"),
            with_chapters=True,
        )
        self.assertIn("attached_pic", both)
        self.assertIn("mjpeg", both)
        self.assertEqual(both[both.index("-map_chapters") + 1], "2")

        poster_only = cs_compile_media.mux_chapters_argv(
            "ffmpeg",
            Path("concat.mp4"),
            Path("out.mp4"),
            poster=Path("poster.jpg"),
            with_chapters=False,
        )
        self.assertIn("attached_pic", poster_only)
        self.assertNotIn("-map_chapters", poster_only)


if __name__ == "__main__":
    unittest.main()
