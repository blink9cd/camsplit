"""Regression tests for camsplit GUI and CLI parity (core modules)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_categorize_record  # noqa: E402 - import follows sys.path bootstrap above
import cs_categorize_resume  # noqa: E402 - same
import cs_ollama_server  # noqa: E402 - same
import cs_plan  # noqa: E402 - same
import cs_proc  # noqa: E402 - same
import cs_report  # noqa: E402 - same
import cs_review  # noqa: E402 - same
import cs_review_edits  # noqa: E402 - same
import cs_transcribe  # noqa: E402 - same
from cs_errors import InputError  # noqa: E402 - same
from cs_plan import Plan, PlanClip, TapeId  # noqa: E402 - same
from cs_types import Boundary, Dropped, Rejected  # noqa: E402 - same


def _sample_plan() -> Plan:
    """A 30 s plan with one boundary, one rejected candidate, and one dropped span."""
    return Plan(
        tape=TapeId("tape.mp4", 2048, 30.0, "a" * 64),
        slug="tape",
        stamp_box=None,
        settings={"short_clip": 2.0, "edge_cap": 1.5},
        boundaries=(Boundary(10.0, 11.0, "gap", "high", "blue screen"),),
        rejected=(Rejected(20.0, "weak cut"),),
        clips=(
            PlanClip(1, 0.0, 10.0, (), "1999-01-01", 0.0, 0.0),
            PlanClip(2, 11.0, 30.0, (), None, 0.0, 0.0),
        ),
        tool_version="0.4.0",
        dropped=(Dropped(10.2, 10.6, "short span"),),
    )


class FindToolTests(unittest.TestCase):
    """Standard install folder probing supplements PATH for GUI launches."""

    def test_find_tool_checks_standard_dirs_when_which_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extra = Path(tmp) / "brew-bin"
            extra.mkdir()
            tool = extra / "ffmpeg"
            tool.write_bytes(b"#!/bin/sh\n")
            tool.chmod(0o755)
            with (
                mock.patch.object(cs_proc.shutil, "which", return_value=None),
                mock.patch.object(cs_proc.os, "access", return_value=True),
            ):
                found = cs_proc.find_tool("ffmpeg", standard_dirs=(extra,))
            self.assertEqual(found, str(tool))

    def test_find_tool_ignores_directories_and_returns_none_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extra = Path(tmp) / "bin"
            (extra / "ffmpeg").mkdir(parents=True)
            with mock.patch.object(cs_proc.shutil, "which", return_value=None):
                self.assertIsNone(cs_proc.find_tool("ffmpeg", standard_dirs=(extra,)))
                self.assertIsNone(cs_proc.find_tool(""))
                with (
                    mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()),
                    mock.patch.object(cs_proc, "OLLAMA_APP_DIRS", (extra,)),
                ):
                    self.assertIsNone(cs_proc.find_tool("ollama"))
                with mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", (extra,)):
                    self.assertIsNone(cs_proc.find_tool("ffmpeg"))


class GuiFriendlyCopyTests(unittest.TestCase):
    """User-visible notes guide both GUI Settings and CLI flag users."""

    def test_report_dropped_hint_names_settings_and_cli_flag(self) -> None:
        page = cs_report.render_html(_sample_plan(), {})
        self.assertIn("--min-clip 0", page)
        self.assertIn("Min clip", page)
        self.assertIn("Settings", page)

    def test_transcribe_and_ollama_messages_name_settings_and_cli_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_w = root / "whisper.bin"
            vad = root / "vad.bin"
            vad.write_bytes(b"v")
            reason = cs_transcribe.missing_model(missing_w, vad)
            assert reason is not None
            self.assertIn("--whisper-model", reason)
            self.assertIn("--vad-model", reason)
            self.assertIn("categorize --help", reason)
            self.assertIn("Setup models", reason)
            self.assertIn("--ollama-models", cs_ollama_server.NO_MODELS_FOLDER)
            self.assertIn("categorize --help", cs_ollama_server.NO_MODELS_FOLDER)
            self.assertIn("--caption-model", cs_ollama_server.NO_MODEL)
            self.assertIn("categorize --help", cs_ollama_server.NO_MODEL)
            self.assertIn("Setup models", cs_ollama_server.NO_MODEL)


class ResumeSkippedTests(unittest.TestCase):
    """Resume skips reusing prior skipped transcripts/captions once models are ready."""

    def _write_prior(
        self, cat_dir: Path, source: Path, settings: cs_categorize_record.Settings
    ) -> None:
        run_dir = cat_dir / "run-01"
        dest = run_dir / "by_year" / "1999" / source.name
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"mp4")
        dest.with_suffix(".txt").write_text("info\n", encoding="utf-8", newline="\n")
        stat_info = source.stat()
        doc = {
            "settings": cs_categorize_resume.resume_settings(settings),
            "inputs": [
                {
                    "files": [
                        {
                            "path": str(source),
                            "size": stat_info.st_size,
                            "mtime_ns": stat_info.st_mtime_ns,
                            "sha256": "deadbeef",
                            "changed": False,
                        }
                    ]
                }
            ],
            "clips": [
                {
                    "ok": True,
                    "source": str(source),
                    "destination": f"by_year/1999/{source.name}",
                    "title": {"status": "none", "detail": ""},
                    "scene": {"status": "skipped", "detail": "missing ollama"},
                    "transcript": {"status": "skipped", "detail": "missing model"},
                }
            ],
        }
        (run_dir / "categorize.json").write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )

    def test_skipped_transcript_or_scene_not_reused_when_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "clip01.mp4"
            source.write_bytes(b"clip")
            cat_dir = root / "categorized"
            settings = cs_categorize_record.Settings(
                transcript="auto",
                scene="auto",
                whisper_model=root / "w.bin",
                vad_model=root / "v.bin",
                ollama_models=root / "ollama",
            )
            self._write_prior(cat_dir, source, settings)
            # Without readiness (still missing), prior clip can be reused.
            reused = cs_categorize_resume.load_reusable(cat_dir, settings)
            self.assertIn(source.resolve(), reused)
            # Once transcript is ready, skipped transcript must NOT be reused.
            after_tx = cs_categorize_resume.load_reusable(
                cat_dir, settings, transcript_ready=True, scene_ready=False
            )
            self.assertEqual(after_tx, {})
            # Once scene is ready, skipped scene must NOT be reused.
            after_scene = cs_categorize_resume.load_reusable(
                cat_dir, settings, transcript_ready=False, scene_ready=True
            )
            self.assertEqual(after_scene, {})


class ReviewEditsTests(unittest.TestCase):
    """Review supports manual cuts, boundary timestamp edits, trims, and dropped thumbs."""

    def test_add_cut_edit_boundary_and_clip_trims(self) -> None:
        plan = _sample_plan()
        edited = cs_review.apply_boundary_edits(
            plan,
            add_cuts=(20.0,),
            boundary_edits=({"index": 0, "start": 9.5, "end": 11.5},),
            clip_trims=({"index": 1, "trim_head": 0.25, "trim_tail": 0.5},),
        )
        self.assertEqual(len(edited.boundaries), 2)
        self.assertEqual(
            (edited.boundaries[0].start, edited.boundaries[0].end), (9.5, 11.5)
        )
        self.assertEqual(edited.boundaries[1].start, 20.0)
        self.assertEqual(edited.boundaries[1].reason, "added in review")
        self.assertEqual(len(edited.clips), 3)
        self.assertEqual(edited.clips[0].trim_head, 0.25)
        self.assertEqual(edited.clips[0].trim_tail, 0.5)

    def test_invalid_edits_and_trims_raise_input_error(self) -> None:
        plan = _sample_plan()
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, add_cuts=(99.0,))
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, add_cuts=(True,))  # type: ignore[arg-type]
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, add_cuts=(float("inf"),))
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan, boundary_edits=({"index": 0, "start": 12.0, "end": 10.0},)
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan, boundary_edits=({"index": True, "start": 9.0, "end": 10.0},)
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan, boundary_edits=({"index": 9, "start": 9.0, "end": 10.0},)
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan,
                delete_indices=(0,),
                boundary_edits=({"index": 0, "start": 9.0, "end": 10.0},),
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan,
                boundary_edits=(
                    {"index": 0, "start": 9.5, "end": 10.5},
                    {"index": 0, "start": 9.6, "end": 10.4},
                ),
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan, clip_trims=({"index": 1, "trim_head": 6.0, "trim_tail": 6.0},)
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan, clip_trims=({"index": 1, "trim_head": -1.0, "trim_tail": 0.0},)
            )
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(
                plan,
                clip_trims=(
                    {"index": 1, "trim_head": 0.1, "trim_tail": 0.1},
                    {"index": 1, "trim_head": 0.2, "trim_tail": 0.2},
                ),
            )
        # Duplicate manual cuts deduplicate; already-promoted prefix is preserved.
        deduped = cs_review.apply_boundary_edits(
            plan,
            add_cuts=(15.0, 15.0),
            promote_indices=(0,),
        )
        self.assertEqual(len(deduped.boundaries), 3)
        re_plan = Plan(
            tape=plan.tape,
            slug=plan.slug,
            stamp_box=None,
            settings=plan.settings,
            boundaries=plan.boundaries,
            rejected=(cs_review_edits.Rejected(20.0, "promoted: already"),),
            clips=plan.clips,
            tool_version=plan.tool_version,
            dropped=(),
        )
        re_edited = cs_review.apply_boundary_edits(re_plan, promote_indices=(0,))
        self.assertEqual(re_edited.boundaries[-1].reason, "promoted: already")

    def test_load_review_state_includes_dropped_thumbnails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            thumbs = run_dir / "thumbs"
            thumbs.mkdir(parents=True)
            cs_plan.save_plan(run_dir / "plan.json", _sample_plan())
            (thumbs / "d01_start.jpg").write_bytes(b"S")
            (thumbs / "d01_end.jpg").write_bytes(b"E")
            state = cs_review.load_review_state(run_dir)
            dropped = state["dropped"]
            assert isinstance(dropped, list)
            self.assertEqual(len(dropped), 1)
            row = dropped[0]
            assert isinstance(row, dict)
            self.assertTrue(
                str(row["thumb_start"]).startswith("data:image/jpeg;base64,")
            )
            self.assertTrue(str(row["thumb_end"]).startswith("data:image/jpeg;base64,"))
            self.assertEqual(os.path.basename(str(state["run_dir"])), "run-01")


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
