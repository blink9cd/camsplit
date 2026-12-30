"""Edge-case and validation tests for cs_compile_load and cs_compile."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compile_load  # noqa: E402 - same bootstrap
from cs_compile import CompileSettings  # noqa: E402 - same bootstrap
from cs_compile_media import StreamInfo  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError, UsageError  # noqa: E402 - same bootstrap


def _stream(
    *, duration: float = 2.0, has_audio: bool = True, width: int = 720
) -> StreamInfo:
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
        has_audio=has_audio,
        audio_codec="aac" if has_audio else None,
        audio_sample_rate=48000 if has_audio else None,
        audio_channels=2 if has_audio else None,
    )


class LoadEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "cat"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_date_filter_validators(self) -> None:
        self.assertEqual(cs_compile_load.validate_year("1994"), "1994")
        self.assertEqual(cs_compile_load.validate_month("1994-12"), "1994-12")
        self.assertEqual(cs_compile_load.validate_day("1994-12-25"), "1994-12-25")
        with self.assertRaises(ValueError):
            cs_compile_load.validate_year("94")
        with self.assertRaises(ValueError):
            cs_compile_load.validate_month("1994-13")
        with self.assertRaises(ValueError):
            cs_compile_load.validate_day("1994-02-30")

    def test_rejects_symlink_root_missing_dir_and_bad_json(self) -> None:
        with self.assertRaises(InputError):
            cs_compile_load.load_categorized_clips(self.root)

        real = Path(self._tmp.name) / "real"
        real.mkdir()
        link = Path(self._tmp.name) / "link"
        os.symlink(real, link)
        with self.assertRaises(UsageError):
            cs_compile_load.load_categorized_clips(link)

        (real / "categorize.json").write_text(
            "{bad-json", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError):
            cs_compile_load.load_categorized_clips(real)

        (real / "categorize.json").write_text(
            json.dumps({"clips": "nope"}), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError):
            cs_compile_load.load_categorized_clips(real)

    def test_safe_child_rejects_dot_and_absolute(self) -> None:
        self.root.mkdir()
        with self.assertRaises(UsageError):
            cs_compile_load._safe_child(self.root, ".")
        with self.assertRaises(UsageError):
            cs_compile_load._safe_child(self.root, str(self.root / "x.mp4"))

    def test_rename_map_edge_cases_and_missing_clip(self) -> None:
        self.root.mkdir()
        notes = self.root / "notes"
        notes.mkdir()
        (notes / "rename_map.json").write_text("{bad", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_compile_load._load_rename_map(self.root)

        (notes / "rename_map.json").write_text(
            json.dumps(["not-a-dict"]), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError):
            cs_compile_load._load_rename_map(self.root)

        (notes / "rename_map.json").write_text(
            json.dumps({"good.mp4": "by_year/1994/good.mp4", "bad": 123}),
            encoding="utf-8",
            newline="\n",
        )
        self.assertEqual(
            cs_compile_load._load_rename_map(self.root),
            {"good.mp4": "by_year/1994/good.mp4"},
        )
        with self.assertRaises(InputError):
            cs_compile_load._resolve_clip_path(
                self.root, "by_year/1994/missing.mp4", {"missing.mp4": "nope.mp4"}
            )
        with self.assertRaises(InputError):
            cs_compile_load._resolve_clip_path(
                self.root, "by_year/1994/missing.mp4", {}
            )

    def test_skips_non_dict_failed_and_missing_dest_rows_and_reads_summary(
        self,
    ) -> None:
        clip_path = self.root / "by_year/1994/1994-12-25/a.mp4"
        clip_path.parent.mkdir(parents=True)
        clip_path.write_bytes(b"mp4")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        "not-a-dict",
                        {"destination": "fail.mp4", "ok": False},
                        {
                            "source": "nodest.mp4",
                            "vote": {"day": "1994-12-25"},
                            "ok": True,
                        },
                        {
                            "destination": "by_year/1994/1994-12-25/a.mp4",
                            "vote": {"day": "1994-12-25", "time": "08:00"},
                            "scene": {"status": "ok", "detail": "   "},
                            "summary": "  Custom   Summary ",
                            "ok": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        clips, skipped = cs_compile_load.load_categorized_clips(self.root)
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0].summary, "Custom Summary")
        self.assertEqual(
            [(s.label, s.reason) for s in skipped],
            [
                ("fail.mp4", "categorize failed"),
                ("nodest.mp4", "missing destination"),
            ],
        )

    def test_verify_output_and_incompatible_copy_errors(self) -> None:
        with self.assertRaises(ProcessError):
            cs_compile._verify_output(
                Path("p.mp4"),
                expect_audio=True,
                prober=lambda _p: _stream(duration=0.0),
            )
        with self.assertRaises(ProcessError):
            cs_compile._verify_output(
                Path("p.mp4"),
                expect_audio=True,
                prober=lambda _p: _stream(has_audio=False),
            )

        c1 = self.root / "by_year/1994/1994-12-25/c1.mp4"
        c2 = self.root / "by_year/1994/1994-12-25/c2.mp4"
        c1.parent.mkdir(parents=True, exist_ok=True)
        c1.write_bytes(b"1")
        c2.write_bytes(b"2")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/1994-12-25/c1.mp4",
                            "vote": {"day": "1994-12-25"},
                            "ok": True,
                        },
                        {
                            "destination": "by_year/1994/1994-12-25/c2.mp4",
                            "vote": {"day": "1994-12-25"},
                            "ok": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        probed = iter([_stream(width=720), _stream(width=640)])
        with self.assertRaisesRegex(UsageError, "incompatible streams"):
            cs_compile.compile_categorized(
                self.root,
                CompileSettings(groups=("day",), overlay="none", normalize="copy"),
                out_dir=Path(self._tmp.name) / "out",
                tool_version="0.6.0",
                runner=mock.Mock(),
                prober=lambda _p: next(probed),
            )

    def test_filter_clips_rejects_mismatched_month(self) -> None:
        clip_path = self.root / "by_year/1994/1994-12-25/a.mp4"
        clip_path.parent.mkdir(parents=True)
        clip_path.write_bytes(b"mp4")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/1994-12-25/a.mp4",
                            "vote": {"day": "1994-12-25"},
                            "scene": {"status": "ok", "detail": "   "},
                            "ok": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        clips, _ = cs_compile_load.load_categorized_clips(self.root)
        self.assertEqual(clips[0].summary, "a")
        self.assertEqual(cs_compile_load.filter_clips(clips, months=("1994-11",)), [])

    def test_h1_requires_ok_true_skips_flagged_validates_date_and_rejects_bool_start(
        self,
    ) -> None:
        clip_path = self.root / "by_year/1994/1994-12-25/a.mp4"
        clip_path.parent.mkdir(parents=True)
        clip_path.write_bytes(b"mp4")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/1994-12-25/a.mp4",
                            "vote": {"day": "1994-12-25"},
                        },
                        {
                            "destination": "undated/reset.mp4",
                            "vote": {"day": "1980-01-01"},
                            "flags": ["reset-clock"],
                            "ok": True,
                        },
                        {
                            "destination": "undated/badflags.mp4",
                            "vote": {"day": "1994-12-25"},
                            "flags": "not-a-list",
                            "ok": True,
                        },
                        {
                            "destination": "by_year/1994/1994-12-25/a.mp4",
                            "vote": {"day": "1994-12-25"},
                            "flags": [],
                            "start": True,
                            "ok": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        clips, skipped = cs_compile_load.load_categorized_clips(self.root)
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0].start, 0.0)
        self.assertEqual(
            [(s.label, s.reason) for s in skipped],
            [
                ("by_year/1994/1994-12-25/a.mp4", "categorize failed"),
                ("undated/reset.mp4", "flagged (reset-clock)"),
                ("undated/badflags.mp4", "invalid flags"),
            ],
        )

        # Malformed date must raise InputError rather than uncaught ValueError.
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/1994-12-25/a.mp4",
                            "vote": {"day": "not-a-date"},
                            "ok": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(InputError):
            cs_compile_load.load_categorized_clips(self.root)

    def test_h2_reads_scene_and_title_from_sidecar_beside_clip_and_in_notes(
        self,
    ) -> None:
        c1 = self.root / "by_year/1994/clip1.mp4"
        c2 = self.root / "by_year/1994/clip2.mp4"
        c3 = self.root / "by_year/1994/clip3.mp4"
        c1.parent.mkdir(parents=True)
        for p in (c1, c2, c3):
            p.write_bytes(b"mp4")

        # Sidecar beside clip1 with real Scene caption (status == "made", detail == "").
        c1.with_suffix(".txt").write_text(
            "Clip:        clip1.mp4  (from t1 at 00:00:00.000 to 00:00:05.000)\n"
            "Camera date: 1994-12-25\n"
            "Flags:       none\n"
            "Title text:  none read\n"
            "Scene:       [machine-generated, local Ollama qwen2.5vl:3b] "
            "Kids opening presents by the tree\n"
            "Transcript:  not made (off)\n",
            encoding="utf-8",
            newline="\n",
        )
        # Sidecar under notes/ for clip2 with Title text only (Scene not made).
        notes_txt = self.root / "notes/by_year/1994/clip2.txt"
        notes_txt.parent.mkdir(parents=True)
        notes_txt.write_text(
            "Clip:        clip2.mp4  (from t1 at 00:00:05.000 to 00:00:10.000)\n"
            "Camera date: 1994-12-25\n"
            "Flags:       none\n"
            "Title text:  [machine-read] WINTER VACATION / 1994\n"
            "Scene:       not made (disabled)\n"
            "Transcript:  not made (off)\n",
            encoding="utf-8",
            newline="\n",
        )
        # Symlinked sidecar for clip3 must be ignored safely, falling back to stem.
        outside_txt = Path(self._tmp.name) / "outside.txt"
        outside_txt.write_text("bad", encoding="utf-8", newline="\n")
        os.symlink(outside_txt, c3.with_suffix(".txt"))

        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "destination": "by_year/1994/clip1.mp4",
                            "vote": {"day": "1994-12-25", "time": "09:00"},
                            "scene": {"status": "made", "detail": ""},
                            "ok": True,
                        },
                        {
                            "destination": "by_year/1994/clip2.mp4",
                            "vote": {"day": "1994-12-25", "time": "10:00"},
                            "scene": {"status": "skipped", "detail": "off"},
                            "ok": True,
                        },
                        {
                            "destination": "by_year/1994/clip3.mp4",
                            "vote": {"day": "1994-12-25", "time": "11:00"},
                            "scene": {"status": "made", "detail": ""},
                            "ok": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        clips, _ = cs_compile_load.load_categorized_clips(self.root)
        self.assertEqual(clips[0].summary, "Kids opening presents by the tree")
        self.assertEqual(clips[1].summary, "WINTER VACATION 1994")
        self.assertEqual(clips[2].summary, "clip3")

    def test_h2_sidecar_parser_handles_malformed_and_empty_sidecars(self) -> None:
        self.assertEqual(cs_compile_load._parse_sidecar_summary("not six lines\n"), "")
        malformed_prefix = (
            "Clip:        c.mp4\n"
            "Camera date: 1994-12-25\n"
            "Flags:       none\n"
            "Title text:  [machine-read]    \n"
            "Scene:       [machine-generated, local Ollama missing-bracket\n"
            "Transcript:  not made (off)\n"
        )
        self.assertEqual(cs_compile_load._parse_sidecar_summary(malformed_prefix), "")

        # Valid 6-line sidecar with no scene and no title falls through to empty.
        c = self.root / "by_year/1994/empty_sidecar.mp4"
        c.parent.mkdir(parents=True)
        c.write_bytes(b"mp4")
        c.with_suffix(".txt").write_text(
            "Clip:        empty_sidecar.mp4\n"
            "Camera date: 1994-12-25\n"
            "Flags:       none\n"
            "Title text:  none read\n"
            "Scene:       not made (off)\n"
            "Transcript:  not made (off)\n",
            encoding="utf-8",
            newline="\n",
        )
        self.assertEqual(
            cs_compile_load._sidecar_summary(
                self.root, "by_year/1994/empty_sidecar.mp4"
            ),
            "",
        )

    def test_safe_child_rejects_control_chars_and_bounded_json_reads(self) -> None:
        self.root.mkdir()
        for bad in ("a\nb.mp4", "a\rb.mp4", "a\x00b.mp4"):
            with self.assertRaises(UsageError):
                cs_compile_load._safe_child(self.root, bad)

        cat = self.root / "categorize.json"
        cat.write_text('{"clips": []}', encoding="utf-8", newline="\n")
        orig_cap = cs_compile_load._MAX_CATEGORIZE_BYTES
        try:
            cs_compile_load._MAX_CATEGORIZE_BYTES = 4
            with self.assertRaises(InputError):
                cs_compile_load.load_categorized_clips(self.root)
        finally:
            cs_compile_load._MAX_CATEGORIZE_BYTES = orig_cap


if __name__ == "__main__":
    unittest.main()
