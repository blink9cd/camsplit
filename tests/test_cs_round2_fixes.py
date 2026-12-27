"""Regression tests for override scoping, recategorize rollback, compile media, and date checks."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_PROJECT = _HERE.parent
for _p in (str(_PROJECT / "src"), str(_PROJECT), str(_HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _categorize_fixtures as fx  # noqa: E402 - bootstrap above
import cs_categorize  # noqa: E402 - bootstrap above
import cs_categorize_overrides  # noqa: E402 - bootstrap above
import cs_categorize_record  # noqa: E402 - bootstrap above
import cs_categorize_resume  # noqa: E402 - bootstrap above
import cs_categorize_tools  # noqa: E402 - bootstrap above
import cs_categorize_types  # noqa: E402 - bootstrap above
import cs_compile_load  # noqa: E402 - bootstrap above
import cs_compile_media  # noqa: E402 - bootstrap above
import cs_ollama_server  # noqa: E402 - bootstrap above
import cs_recategorize  # noqa: E402 - bootstrap above
from cs_categorize_overrides import DateOverride  # noqa: E402 - bootstrap above
from cs_errors import InputError  # noqa: E402 - bootstrap above


def _make_categorize_run(
    run_dir: Path,
    *,
    clips: list[tuple[str, str, str]],
) -> None:
    """Create a minimal categorized run with `.mp4`, `.txt`, and `categorize.json`."""
    run_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    for idx, (src_name, rel, day) in enumerate(clips, start=1):
        mp4 = run_dir / rel
        mp4.parent.mkdir(parents=True, exist_ok=True)
        mp4.write_bytes(b"mp4-bytes")
        txt = mp4.with_suffix(".txt")
        txt.write_text(
            f"clip:   {src_name}\n"
            f"date:   {day}\n"
            f"file:   {rel}\n"
            "title:  [none]\n"
            "scene:  [made] backyard\n"
            "speech: [no-speech]\n",
            encoding="utf-8",
            newline="\n",
        )
        rows.append(
            {
                "ok": True,
                "source": str(run_dir / "src" / src_name),
                "tape": "tape1",
                "index": idx,
                "start": float(idx * 10),
                "end": float(idx * 10 + 5),
                "duration": 5.0,
                "destination": rel,
                "vote": {
                    "day": day,
                    "time": "12:00",
                    "share": 1.0,
                    "voters": 1,
                    "winners": 1,
                },
                "flags": [],
                "title": {"status": "none", "detail": ""},
                "scene": {"status": "made", "detail": ""},
                "transcript": {"status": "no-speech", "detail": ""},
            }
        )
    doc: dict[str, object] = {
        "schema": 1,
        "tool_version": "0.1",
        "this_year": 2026,
        "settings": {
            "clean_names": False,
            "separate_notes": False,
            "min_confidence": 0.6,
        },
        "inputs": [],
        "clips": rows,
    }
    (run_dir / "categorize.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


class Round2M1L3OverridesTest(fx.CategorizeCase):
    """Persist inherited overrides and scope auto-loaded overrides to current clips."""

    def test_load_prior_overrides_scopes_to_clip_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat_dir = Path(tmp) / "categorized"
            n1 = cat_dir / "run-01" / "notes"
            n2 = cat_dir / "run-02" / "notes"
            n1.mkdir(parents=True)
            n2.mkdir(parents=True)
            (n1 / "overrides.json").write_text(
                json.dumps({"tapeA_001.mp4": {"day": "1995-07-04"}}),
                encoding="utf-8",
                newline="\n",
            )
            (n2 / "overrides.json").write_text(
                json.dumps({"tapeB_001.mp4": {"day": "1998-01-01"}}),
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(
                cs_categorize_resume.load_prior_overrides(cat_dir),
                {"tapeB_001.mp4": DateOverride(date(1998, 1, 1), None, False)},
            )
            scoped = cs_categorize_resume.load_prior_overrides(
                cat_dir, clip_names={"tapeA_001.mp4"}
            )
            self.assertEqual(
                scoped,
                {"tapeA_001.mp4": DateOverride(date(1995, 7, 4), None, False)},
            )
            self.assertEqual(
                cs_categorize_resume.load_prior_overrides(cat_dir, clip_names=set()),
                {},
            )

    def test_write_overrides_atomic_and_chained_recategorize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ov_path = root / "notes" / "overrides.json"
            cs_categorize_overrides.write_overrides_atomic(
                ov_path,
                {
                    "a.mp4": DateOverride(date(1995, 7, 4), "09:30", False),
                    "b.mp4": DateOverride(None, None, True),
                },
            )
            loaded = cs_categorize_overrides.load_overrides(ov_path)
            self.assertEqual(loaded["a.mp4"], DateOverride(date(1995, 7, 4), "09:30"))
            self.assertEqual(loaded["b.mp4"], DateOverride(None, None, True))

            with mock.patch("os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    cs_categorize_overrides.write_overrides_atomic(
                        root / "notes" / "fail.json",
                        {"a.mp4": DateOverride(date(1995, 7, 4))},
                    )

    def test_categorize_persists_active_overrides_to_new_run(self) -> None:
        settings = cs_categorize_record.Settings(
            whisper_model=self.model,
            vad_model=self.vad,
            language="en",
            caption_model="qwen2.5vl:3b",
            ollama_models=self.models / "ollama",
            clean_names=False,
            separate_notes=False,
        )
        seams = cs_categorize.Seams(
            read_titles=lambda *_a, **_kw: cs_categorize_types.TitleRead((), "none"),
            transcribe=lambda *_a, **_kw: cs_categorize_types.Transcript(
                "", "no-speech"
            ),
            describe=lambda *_a, **_kw: cs_categorize_types.Scene(
                "yard", "made", "", "qwen2.5vl:3b"
            ),
            open_scene=lambda _s: contextlib.nullcontext(
                cs_categorize_tools.SceneJob(
                    port=11434, model="qwen2.5vl:3b", skip=None
                )
            ),
        )
        first = cs_categorize.categorize(
            cs_categorize.Request((self.tape.clips,), settings=settings),
            tool_version="0.1",
            this_year=2026,
            seams=seams,
        )
        # Override clip 1 in run-01, then plant an unrelated tape override in run-02.
        cs_recategorize.recategorize(
            first.run_dir,
            overrides={"family_clip01.mp4": DateOverride(date(1996, 6, 15))},
        )
        other_notes = first.run_dir.parent / "run-02" / "notes"
        other_notes.mkdir(parents=True)
        (other_notes / "overrides.json").write_text(
            json.dumps({"other_001.mp4": {"day": "2001-01-01"}}),
            encoding="utf-8",
            newline="\n",
        )
        resumed = cs_categorize.categorize(
            cs_categorize.Request((self.tape.clips,), settings=settings, resume=True),
            tool_version="0.1",
            this_year=2026,
            seams=seams,
        )
        ov_file = resumed.run_dir / "notes" / "overrides.json"
        self.assertTrue(ov_file.is_file())
        persisted = cs_categorize_overrides.load_overrides(ov_file)
        self.assertEqual(
            persisted,
            {"family_clip01.mp4": DateOverride(date(1996, 6, 15))},
        )
        # Chained recategorize on the resumed run merges instead of hiding clip 1!
        cs_recategorize.recategorize(
            resumed.run_dir,
            overrides={"family_clip02.mp4": DateOverride(date(1997, 8, 20))},
        )
        merged = cs_categorize_overrides.load_overrides(ov_file)
        self.assertIn("family_clip01.mp4", merged)
        self.assertIn("family_clip02.mp4", merged)


class Round2M3RecategorizeHardeningTest(unittest.TestCase):
    """Pre-validate overrides.json, mkstemp staging, and full Phase 3 + JSON rollback."""

    def test_corrupt_overrides_fails_before_any_disk_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            _make_categorize_run(
                run_dir,
                clips=[("tape1_001.mp4", "by_year/1995/tape1_001.mp4", "1995-05-01")],
            )
            (run_dir / "notes").mkdir()
            (run_dir / "notes" / "overrides.json").write_text(
                "{corrupt", encoding="utf-8", newline="\n"
            )
            with self.assertRaises(InputError):
                cs_recategorize.recategorize(
                    run_dir,
                    overrides={"tape1_001.mp4": DateOverride(date(1999, 1, 1))},
                )
            self.assertTrue((run_dir / "by_year/1995/tape1_001.mp4").is_file())
            self.assertFalse((run_dir / "by_year/1999/tape1_001.mp4").exists())
            self.assertEqual(list((run_dir / "notes").glob("categorize.bak*")), [])

    def test_rollback_restores_mp4_when_categorize_json_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            _make_categorize_run(
                run_dir,
                clips=[("tape1_001.mp4", "by_year/1995/tape1_001.mp4", "1995-05-01")],
            )
            real_write = cs_recategorize._write_atomic

            def fail_on_categorize_json(target: Path, payload: bytes) -> None:
                if target.name == "categorize.json":
                    raise OSError("disk full")
                real_write(target, payload)

            with mock.patch.object(
                cs_recategorize, "_write_atomic", side_effect=fail_on_categorize_json
            ):
                with self.assertRaises(OSError):
                    cs_recategorize.recategorize(
                        run_dir,
                        overrides={"tape1_001.mp4": DateOverride(date(1999, 1, 1))},
                    )
            self.assertTrue((run_dir / "by_year/1995/tape1_001.mp4").is_file())
            self.assertTrue((run_dir / "by_year/1995/tape1_001.txt").is_file())
            self.assertFalse((run_dir / "by_year/1999/tape1_001.mp4").exists())

    def test_phase1_stage_failure_unlinks_pending_temp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            _make_categorize_run(
                run_dir,
                clips=[("tape1_001.mp4", "by_year/1995/tape1_001.mp4", "1995-05-01")],
            )
            real_replace = cs_recategorize.os.replace

            def fail_stage(src: object, dst: object) -> None:
                if str(dst).endswith(".tmp"):
                    raise OSError("rename blocked")
                real_replace(src, dst)  # type: ignore[arg-type]

            with mock.patch("os.replace", side_effect=fail_stage):
                with self.assertRaises(OSError):
                    cs_recategorize.recategorize(
                        run_dir,
                        overrides={"tape1_001.mp4": DateOverride(date(1999, 1, 1))},
                    )
            self.assertEqual(list((run_dir / "by_year/1995").glob("*.tmp")), [])


class Round2M4CompileMediaTest(unittest.TestCase):
    """Skip attached_pic, prefer displaymatrix rotation, swap target dims on 90/270."""

    def test_attached_pic_skipped_and_entry_requested(self) -> None:
        self.assertIn(
            "stream_disposition=attached_pic", cs_compile_media._STREAM_ENTRIES
        )
        doc = {
            "format": {"duration": "10.0"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "mjpeg",
                    "width": 300,
                    "height": 300,
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1920,
                    "height": 1080,
                    "r_frame_rate": "30/1",
                    "disposition": {"attached_pic": 0},
                },
            ],
        }
        info = cs_compile_media._stream_from_doc(doc)
        self.assertEqual(
            (info.video_codec, info.width, info.height), ("h264", 1920, 1080)
        )

    def test_displaymatrix_preferred_and_target_profile_swaps_90_270(self) -> None:
        video = {
            "tags": {"rotate": "90"},
            "side_data_list": [{"rotation": -90}],
        }
        self.assertEqual(cs_compile_media._parse_rotation(video), 270)
        for rot, expected in (
            (0, (1920, 1080)),
            (90, (1080, 1920)),
            (180, (1920, 1080)),
            (270, (1080, 1920)),
        ):
            info = cs_compile_media.StreamInfo(
                duration=5.0,
                video_codec="h264",
                video_profile="High",
                width=1920,
                height=1080,
                sar="1:1",
                pix_fmt="yuv420p",
                fps_str="30/1",
                fps=30.0,
                color_space="bt709",
                has_audio=False,
                audio_codec=None,
                audio_sample_rate=None,
                audio_channels=None,
                rotation=rot,
            )
            prof = cs_compile_media.target_profile_from(info)
            self.assertEqual((prof.width, prof.height), expected)


class Round2L1L2L8CoreTest(unittest.TestCase):
    """Strict ISO date, symlinked intermediate dirs in sidecar, and Server reuse."""

    def test_l1_rejects_compact_and_week_iso_dates(self) -> None:
        for bad in ("20200101", "2020-W01-1", "2020-1-1"):
            with self.assertRaises(ValueError):
                cs_compile_load.validate_day(bad)
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            _make_categorize_run(
                run_dir,
                clips=[("a.mp4", "by_year/2020/a.mp4", "20200101")],
            )
            with self.assertRaises(InputError):
                cs_compile_load.load_categorized_clips(run_dir)

    def test_l2_sidecar_summary_ignores_symlinked_intermediate_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run-01"
            outside = Path(tmp) / "outside"
            (outside / "by_year" / "1995").mkdir(parents=True)
            (outside / "by_year" / "1995" / "a.txt").write_text(
                "clip:   a.mp4\ndate:   1995-01-01\nfile:   by_year/1995/a.mp4\n"
                "title:  [none]\nscene:  [made] secret scene\nspeech: [no-speech]\n",
                encoding="utf-8",
                newline="\n",
            )
            root.mkdir()
            (root / "notes").symlink_to(outside)
            self.assertEqual(
                cs_compile_load._sidecar_summary(root, "by_year/1995/a.mp4"), ""
            )

    def test_l8_ollama_start_reuses_server_instance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            log_dir = root / "logs"
            log_dir.mkdir()
            fake_proc = mock.MagicMock()
            created: list[cs_ollama_server.Server] = []
            orig_server = cs_ollama_server.Server

            def track_server(
                *args: object, **kwargs: object
            ) -> cs_ollama_server.Server:
                srv = orig_server(*args, **kwargs)  # type: ignore[arg-type]
                created.append(srv)
                return srv

            stopped: list[cs_ollama_server.Server] = []
            with (
                mock.patch("cs_proc.find_tool", return_value="/usr/bin/ollama"),
                mock.patch.object(cs_ollama_server, "free_port", return_value=11435),
                mock.patch.object(cs_ollama_server, "_spawn", return_value=fake_proc),
                mock.patch.object(cs_ollama_server, "Server", side_effect=track_server),
                mock.patch.object(
                    cs_ollama_server, "wait_ready", side_effect=RuntimeError("boom")
                ),
                mock.patch.object(
                    cs_ollama_server,
                    "stop_keeping",
                    side_effect=lambda s, _e: stopped.append(s),
                ),
            ):
                with self.assertRaises(RuntimeError):
                    cs_ollama_server.start(models, log_dir=log_dir)
            self.assertEqual(len(created), 1)
            self.assertIs(stopped[0], created[0])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
