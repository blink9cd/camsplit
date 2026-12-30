"""Regression tests for Round 2 Pro Part A findings (Low 1-5, Minor 6-7, Minor 9)."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_PROJECT = _TESTS_DIR.parent
for _p in (str(_PROJECT / "src"), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cs_clean_run  # noqa: E402 - bootstrap above
import cs_commands  # noqa: E402 - bootstrap above
import cs_compile  # noqa: E402 - bootstrap above
import cs_compile_media  # noqa: E402 - bootstrap above
import cs_probe  # noqa: E402 - bootstrap above
import cs_recategorize  # noqa: E402 - bootstrap above
import cs_recategorize_plan  # noqa: E402 - bootstrap above
from cs_categorize_overrides import DateOverride  # noqa: E402 - bootstrap above
from cs_errors import InputError, UsageError  # noqa: E402 - bootstrap above
from test_cs_recategorize import _make_run  # noqa: E402 - bootstrap above


def _stream(
    *,
    width: int = 720,
    height: int = 480,
    sar: str = "1:1",
    codec: str = "h264",
) -> cs_compile_media.StreamInfo:
    """Build a minimal valid StreamInfo for compile unit tests."""
    return cs_compile_media.StreamInfo(
        duration=5.0,
        video_codec=codec,
        video_profile="Main",
        width=width,
        height=height,
        sar=sar,
        pix_fmt="yuv420p",
        fps_str="30000/1001",
        fps=29.97,
        color_space="smpte170m",
        has_audio=True,
        audio_codec="aac",
        audio_sample_rate=48000,
        audio_channels=2,
    )


class Round2ProPartATests(unittest.TestCase):
    """Covers Low 1-5, Minor 6-7, and Minor 9."""

    def test_low1_refuses_overwriting_unrelated_destination_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = _make_run(Path(tmp))
            # Clip 3 moves to by_year/1995/1995-07-04 ...; pre-create an unrelated .txt there.
            preview = cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c03": DateOverride(date(1995, 7, 4), None)},
                dry_run=True,
            )
            dest_rel = preview.changes[0].new_relpath
            txt_rel = cs_recategorize_plan.sidecar_relpath(
                dest_rel, separate_notes=True
            )
            txt_path = run_dir.joinpath(*txt_rel.parts)
            txt_path.parent.mkdir(parents=True, exist_ok=True)
            txt_path.write_text("unrelated user note\n", encoding="utf-8", newline="\n")
            with self.assertRaises(UsageError):
                cs_recategorize.recategorize(
                    run_dir,
                    overrides={"T3-1 c03": DateOverride(date(1995, 7, 4), None)},
                )

    def test_low2_copy_mode_preflights_compatibility_before_creating_out_dir(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = _make_run(
                root,
                clips_spec=[
                    {
                        "index": 1,
                        "start": 0.0,
                        "end": 10.0,
                        "day": "1986-11-09",
                        "time": "14:20",
                        "flags": [],
                        "scene": "A",
                        "title": (),
                        "transcript": "",
                    },
                    {
                        "index": 2,
                        "start": 10.0,
                        "end": 20.0,
                        "day": "1986-11-09",
                        "time": "15:00",
                        "flags": [],
                        "scene": "B",
                        "title": (),
                        "transcript": "",
                    },
                ],
            )
            out_dir = root / "compiled_out"
            infos = [_stream(width=720, height=480), _stream(width=640, height=480)]
            idx = 0

            def _prober(_path: Path) -> cs_compile_media.StreamInfo:
                nonlocal idx
                info = infos[idx % len(infos)]
                idx += 1
                return info

            settings = cs_compile.CompileSettings(
                groups=("day",), overlay="none", normalize="copy"
            )
            with self.assertRaises(UsageError):
                cs_compile.compile_categorized(
                    run_dir,
                    settings,
                    out_dir=out_dir,
                    tool_version="0.6.1",
                    runner=lambda _a, _t: None,  # type: ignore[arg-type, return-value]
                    pipe_runner=lambda _a, _b, _t: None,
                    prober=_prober,
                )
            self.assertFalse(out_dir.exists())

    def test_low3_load_run_enforces_strict_types_in_categorize_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = _make_run(Path(tmp))
            cat_path = run_dir / "categorize.json"
            base = json.loads(cat_path.read_text(encoding="utf-8"))

            bad_mutations: list[dict[str, object]] = [
                {**base, "settings": {**base["settings"], "clean_names": "yes"}},
                {**base, "settings": {**base["settings"], "min_confidence": True}},
                {**base, "settings": {**base["settings"], "this_year": "1999"}},
                {**base, "settings": {**base["settings"], "reset_years": ["1986"]}},
                {
                    **base,
                    "clips": [
                        {**base["clips"][0], "index": True},
                    ],
                },
                {
                    **base,
                    "clips": [
                        {**base["clips"][0], "start": 20.0, "end": 10.0},
                    ],
                },
                {
                    **base,
                    "clips": [
                        {**base["clips"][0], "flags": "no-stamp"},
                    ],
                },
                {
                    **base,
                    "clips": [
                        {**base["clips"][0], "vote": "bad"},
                    ],
                },
            ]
            for idx, bad_doc in enumerate(bad_mutations):
                with self.subTest(case=idx):
                    cat_path.write_text(
                        json.dumps(bad_doc), encoding="utf-8", newline="\n"
                    )
                    with self.assertRaises(InputError):
                        cs_recategorize_plan.load_run(run_dir)

    def test_low4_single_profile_rejects_sar_scaled_below_2px(self) -> None:
        tiny = _stream(width=2, height=480, sar="1:10")
        with self.assertRaises(InputError):
            cs_compile_media._single_profile_from(tiny)

    def test_low5_find_clips_wraps_iterdir_oserror_as_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clips_dir = Path(tmp)
            with (
                mock.patch.object(Path, "iterdir", side_effect=OSError("perm denied")),
                self.assertRaises(InputError),
            ):
                cs_clean_run.find_clips(clips_dir)

    def test_minor6_run_evaluate_sanitizes_stdout_with_printable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = root / "run-01" / "plan.json"
            plan_path.parent.mkdir(parents=True)
            args = argparse.Namespace(
                input=root / "tape.mp4",
                plan=plan_path,
                hand_dir=None,
                truth=root / "truth.json",
                tolerance=1.5,
                min_recall=0.5,
            )
            fake_eval = SimpleNamespace(recall=1.0)
            buf = io.StringIO()
            with (
                mock.patch.object(cs_commands, "_require", return_value=None),
                mock.patch("cs_area.check_output_allowed", return_value=None),
                mock.patch("cs_evaluate.evaluate", return_value=fake_eval),
                mock.patch("cs_evaluate.result_doc", return_value={}),
                mock.patch(
                    "cs_evaluate.publish_result",
                    return_value=Path("/tmp/out\x1b[31m.json"),
                ),
                mock.patch(
                    "cs_evaluate.summary_lines",
                    return_value=["ok\x1b[31m\nline"],
                ),
                redirect_stdout(buf),
            ):
                code = cs_commands.run_evaluate(args, tool_version="0.6.1")
            self.assertEqual(code, 0)
            out = buf.getvalue()
            self.assertNotIn("\x1b", out)

    def test_minor7_probe_facts_rejects_non_positive_dimensions(self) -> None:
        for w, h in ((0, 480), (720, 0), (-1, 480)):
            doc = {
                "format": {"duration": "10.0"},
                "streams": [
                    {
                        "codec_type": "video",
                        "width": w,
                        "height": h,
                        "r_frame_rate": "30/1",
                    }
                ],
            }
            with self.assertRaises(InputError):
                cs_probe._facts_from(doc)

    def test_minor9_in_place_persists_overrides_before_committing_categorize_json(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = _make_run(Path(tmp))
            written_names: list[str] = []
            orig_write = cs_recategorize._write_atomic

            def _spy_write(path: Path, data: bytes) -> None:
                written_names.append(path.name)
                orig_write(path, data)

            with mock.patch.object(
                cs_recategorize, "_write_atomic", side_effect=_spy_write
            ):
                cs_recategorize.recategorize(
                    run_dir,
                    overrides={"T3-1 c03": DateOverride(date(1995, 7, 4), None)},
                )
            self.assertIn("overrides.json", written_names)
            self.assertIn("categorize.json", written_names)
            self.assertLess(
                written_names.index("overrides.json"),
                written_names.index("categorize.json"),
            )


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
