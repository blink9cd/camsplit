"""Tests for cs_recategorize and cs_recategorize_plan."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_categorize_names  # noqa: E402 - import follows sys.path bootstrap
import cs_clip_txt  # noqa: E402 - same bootstrap
import cs_recategorize  # noqa: E402 - same bootstrap
import cs_recategorize_plan  # noqa: E402 - same bootstrap
from cs_categorize_overrides import DateOverride  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    DateVote,
    Flag,
    Scene,
    TitleRead,
    Transcript,
)
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap


def _make_run(
    root: Path,
    *,
    clean_names: bool = True,
    separate_notes: bool = True,
    clips_spec: list[dict[str, Any]] | None = None,
    rename_map: dict[str, str] | None = None,
) -> Path:
    """Create a realistic categorized/run-01 fixture on disk."""
    run_dir = root / "categorized" / "run-01"
    run_dir.mkdir(parents=True, exist_ok=True)
    tape_slug = "3_51890146_unmarked_cases_2_1_video"
    specs = clips_spec or [
        {
            "index": 1,
            "start": 0.0,
            "end": 12.5,
            "day": "1986-11-09",
            "time": "14:20",
            "flags": [],
            "scene": "Kids playing in the backyard",
            "title": (),
            "transcript": "Happy birthday!",
        },
        {
            "index": 2,
            "start": 12.5,
            "end": 25.0,
            "day": "1986-01-01",
            "time": "00:05",
            "flags": ["reset-clock"],
            "scene": "Opening gifts by the tree",
            "title": ("WINTER",),
            "transcript": "",
        },
        {
            "index": 3,
            "start": 25.0,
            "end": 40.0,
            "day": None,
            "time": None,
            "flags": ["no-stamp"],
            "scene": "",
            "title": ("SUMMER TRIP",),
            "transcript": "",
        },
    ]
    clip_rows: list[dict[str, Any]] = []
    for item in specs:
        idx = int(item["index"])
        slug = str(item.get("tape", tape_slug))
        tname = f"{slug}.mp4"
        raw_name = f"{slug}_clip{idx:02d}.mp4"
        day_str = item["day"]
        day_obj = None if day_str is None else date.fromisoformat(day_str)
        vote = DateVote(
            day=day_obj,
            hhmm=item["time"],
            share=1.0 if day_obj else 0.0,
            voters=5 if day_obj else 0,
            winners=5 if day_obj else 0,
            text="",
            override=bool(item.get("override", False)),
        )
        flags = tuple(Flag(f) for f in item["flags"])
        scene_text = str(item.get("scene", ""))
        scene = (
            Scene(scene_text, "made", "", "qwen2.5vl:3b")
            if scene_text
            else Scene("", "skipped", "off", "qwen2.5vl:3b")
        )
        title_lines = tuple(item.get("title", ()))
        title = TitleRead(title_lines, "read") if title_lines else TitleRead((), "none")
        speech_text = str(item.get("transcript", ""))
        transcript = (
            Transcript(speech_text, "made")
            if speech_text
            else Transcript("", "no-speech")
        )
        src = ClipSource(
            path=Path("/clips") / raw_name,
            tape_slug=slug,
            tape_name=tname,
            index=idx,
            start=float(item["start"]),
            end=float(item["end"]),
            stamp_box=None,
        )
        if clean_names:
            placement = cs_categorize_names.clean_placement(
                src, vote, flags, scene, title
            )
        else:
            import cs_vote

            placement = cs_vote.place(src, vote, flags)
        rel = placement.relpath
        actual_rel = (
            PurePosixPath(rename_map[str(rel)])
            if (rename_map and str(rel) in rename_map)
            else rel
        )
        mp4_path = run_dir.joinpath(*actual_rel.parts)
        mp4_path.parent.mkdir(parents=True, exist_ok=True)
        mp4_path.write_bytes(f"mp4-{slug}-{idx}".encode())
        txt_path = cs_categorize_names.sidecar_path(
            run_dir, actual_rel, separate_notes=separate_notes
        )
        txt_path.parent.mkdir(parents=True, exist_ok=True)
        txt_content = cs_clip_txt.render(src, vote, placement, title, transcript, scene)
        txt_path.write_text(txt_content, encoding="utf-8", newline="\n")
        clip_rows.append(
            {
                "source": str(src.path),
                "tape": slug,
                "index": idx,
                "start": src.start,
                "end": src.end,
                "destination": str(rel),
                "vote": {
                    "day": day_str,
                    "time": item["time"],
                    "share": vote.share,
                    "voters": vote.voters,
                    "winners": vote.winners,
                    **({"override": True} if vote.override else {}),
                },
                "flags": [f.value for f in flags],
                "title": {"status": title.status, "detail": title.detail},
                "scene": {"status": scene.status, "detail": scene.detail},
                "transcript": {
                    "status": transcript.status,
                    "detail": transcript.detail,
                },
                "ok": True,
                "reason": None,
            }
        )
    if rename_map is not None:
        rm_path = run_dir / "notes" / "rename_map.json"
        rm_path.parent.mkdir(parents=True, exist_ok=True)
        rm_path.write_text(json.dumps(rename_map), encoding="utf-8", newline="\n")
    doc = {
        "schema": 2,
        "tool_version": "0.5.0",
        "settings": {
            "min_confidence": 0.8,
            "link": False,
            "transcript": "auto",
            "whisper_model": "m",
            "vad_model": "v",
            "language": "en",
            "scene": "auto",
            "caption_model": "qwen2.5vl:3b",
            "ollama_models": "o",
            "clean_names": clean_names,
            "separate_notes": separate_notes,
            "this_year": 2026,
        },
        "inputs": [],
        "clips": clip_rows,
        "passed": len(clip_rows),
        "failed": 0,
    }
    (run_dir / "categorize.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return run_dir


class ShiftSpecTests(unittest.TestCase):
    """Parsing and applying `--shift` year-shift specs."""

    def test_parse_tape_range_and_single_clip_specs(self) -> None:
        whole = cs_recategorize_plan.parse_shift_spec(
            "3_51890146_unmarked_cases_2_1_video:+8"
        )
        self.assertEqual(whole.target_tape, "3_51890146_unmarked_cases_2_1_video")
        self.assertIsNone(whole.start_index)
        self.assertIsNone(whole.end_index)
        self.assertEqual(whole.years, 8)

        rng = cs_recategorize_plan.parse_shift_spec("T3-1 c28..c32:+8")
        self.assertEqual(rng.target_tape, "T3-1")
        self.assertEqual(rng.start_index, 28)
        self.assertEqual(rng.end_index, 32)
        self.assertEqual(rng.years, 8)

        single = cs_recategorize_plan.parse_shift_spec("T3-1 c5:-3")
        self.assertEqual(single.target_tape, "T3-1")
        self.assertEqual(single.start_index, 5)
        self.assertEqual(single.end_index, 5)
        self.assertEqual(single.years, -3)

    def test_rejects_malformed_shift_specs(self) -> None:
        for bad in (
            "",
            "T3-1",
            ":+8",
            "T3-1:",
            "T3-1:abc",
            "T3-1 c32..c28:+1",
            "T3-1 c0..c2:+1",
        ):
            with self.assertRaises(UsageError, msg=bad):
                cs_recategorize_plan.parse_shift_spec(bad)

    def test_shift_day_clamps_leap_day(self) -> None:
        self.assertEqual(
            cs_recategorize_plan.shift_day(date(1992, 2, 29), 1), date(1993, 2, 28)
        )
        self.assertEqual(
            cs_recategorize_plan.shift_day(date(1992, 2, 29), 4), date(1996, 2, 29)
        )
        with self.assertRaises(UsageError):
            cs_recategorize_plan.shift_day(date(1992, 2, 29), 9000)


class RecategorizeEngineTests(unittest.TestCase):
    """End-to-end recategorize: overrides, shifts, backup, dry-run, out-dir, security."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_override_by_tag_raw_name_and_disk_name_in_place(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        disk_name = "1986-11-09 14-20 - Kids playing in the backyard (T3-1 c01).mp4"
        overrides = {
            disk_name: DateOverride(date(1994, 11, 9), "14:20"),
            "(T3-1 c02)": DateOverride(date(1994, 12, 25), "09:00"),
            "3_51890146_unmarked_cases_2_1_video_clip03.mp4": DateOverride(
                date(1995, 7, 4), None
            ),
        }
        outcome = cs_recategorize.recategorize(
            run_dir, overrides=overrides, dry_run=False
        )
        self.assertEqual(outcome.changed_count, 3)
        self.assertIsNotNone(outcome.backup_path)
        assert outcome.backup_path is not None
        self.assertTrue(outcome.backup_path.is_file())
        self.assertEqual(outcome.backup_path.parent.name, "notes")
        # Old 1986 year directory pruned
        self.assertFalse((run_dir / "by_year" / "1986").exists())
        # New files exist on disk and categorize.json is in sync
        doc = json.loads((run_dir / "categorize.json").read_text(encoding="utf-8"))
        for row in doc["clips"]:
            dest = run_dir.joinpath(*PurePosixPath(row["destination"]).parts)
            self.assertTrue(dest.is_file(), row["destination"])
            txt = cs_categorize_names.sidecar_path(
                run_dir, PurePosixPath(row["destination"]), separate_notes=True
            )
            self.assertTrue(txt.is_file(), str(txt))
            content = txt.read_text(encoding="utf-8")
            self.assertIn("(verified override)", content)
        # Sidecar preserves Scene and Transcript verbatim
        txt1 = cs_categorize_names.sidecar_path(
            run_dir,
            PurePosixPath(doc["clips"][0]["destination"]),
            separate_notes=True,
        ).read_text(encoding="utf-8")
        self.assertIn("Kids playing in the backyard", txt1)
        self.assertIn("Happy birthday!", txt1)
        # Persisted notes/overrides.json keyed by raw clip filename
        saved_ov = json.loads(
            (run_dir / "notes" / "overrides.json").read_text(encoding="utf-8")
        )
        self.assertIn("3_51890146_unmarked_cases_2_1_video_clip01.mp4", saved_ov)
        self.assertEqual(
            saved_ov["3_51890146_unmarked_cases_2_1_video_clip01.mp4"]["day"],
            "1994-11-09",
        )

    def test_shift_and_dry_run_leaves_disk_untouched(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        before_json = (run_dir / "categorize.json").read_text(encoding="utf-8")
        outcome = cs_recategorize.recategorize(
            run_dir, shifts=("T3-1 c01..c02:+8",), dry_run=True
        )
        self.assertEqual(outcome.changed_count, 2)
        self.assertIsNone(outcome.backup_path)
        self.assertEqual(
            (run_dir / "categorize.json").read_text(encoding="utf-8"), before_json
        )
        self.assertTrue((run_dir / "by_year" / "1986").is_dir())
        self.assertFalse((run_dir / "by_year" / "1994").exists())

    def test_out_dir_writes_separate_copy_and_preserves_source(self) -> None:
        run_dir = _make_run(self.root, clean_names=False, separate_notes=False)
        out_dir = self.root / "recat-out"
        outcome = cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(None, None, undated=True)},
            out_dir=out_dir,
            dry_run=False,
        )
        self.assertEqual(outcome.changed_count, 1)
        self.assertTrue((run_dir / "by_year" / "1986").is_dir())
        self.assertTrue(
            (
                out_dir
                / "undated"
                / "no_date"
                / "3_51890146_unmarked_cases_2_1_video_clip01.mp4"
            ).is_file()
        )
        self.assertTrue(
            (
                out_dir
                / "undated"
                / "no_date"
                / "3_51890146_unmarked_cases_2_1_video_clip01.txt"
            ).is_file()
        )
        self.assertTrue((out_dir / "categorize.json").is_file())

    def test_rename_map_fallback_and_library_summary(self) -> None:
        old_rel = "by_year/1986/1986-11-09 14-20 - Kids playing in the backyard (T3-1 c01).mp4"
        renamed_rel = "by_year/1986/renamed_clip01.mp4"
        run_dir = _make_run(
            self.root,
            clean_names=True,
            separate_notes=True,
            rename_map={old_rel: renamed_rel},
        )
        lib = cs_recategorize.load_library_summary(run_dir)
        lib_clips = lib["clips"]
        assert isinstance(lib_clips, list)
        self.assertEqual(len(lib_clips), 3)
        self.assertEqual(lib_clips[0]["relpath"], renamed_rel)
        outcome = cs_recategorize.recategorize(
            run_dir, shifts=("T3-1 c01:+4",), dry_run=False
        )
        self.assertEqual(outcome.changed_count, 1)
        self.assertFalse((run_dir / "by_year" / "1986" / "renamed_clip01.mp4").exists())
        self.assertTrue((run_dir / "by_year" / "1990").is_dir())

    def test_rejects_symlink_and_path_traversal(self) -> None:
        run_dir = _make_run(self.root, clean_names=False, separate_notes=False)
        link = self.root / "link-run"
        os.symlink(run_dir, link)
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(link, shifts=("T3-1:+1",), dry_run=True)

        doc_path = run_dir / "categorize.json"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["clips"][0]["destination"] = "../escape.mp4"
        doc_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(run_dir, shifts=("T3-1:+1",), dry_run=True)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
