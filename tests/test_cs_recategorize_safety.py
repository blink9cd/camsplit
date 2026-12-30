"""Safety, rollback, case-collision, symlink, and override validation tests for recategorize."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_categorize_names  # noqa: E402 - import follows sys.path bootstrap
import cs_categorize_overrides  # noqa: E402 - same bootstrap
import cs_recategorize  # noqa: E402 - same bootstrap
import cs_recategorize_cli  # noqa: E402 - same bootstrap
import cs_recategorize_plan  # noqa: E402 - same bootstrap
from cs_categorize_overrides import DateOverride  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from test_cs_recategorize import _make_run  # noqa: E402 - same bootstrap


class RecategorizeSafetyTests(unittest.TestCase):
    """Rollback, case-insensitive collisions, symlink rejection, temp safety, no-op."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_in_place_rollback_restores_files_and_leaves_no_stage_dotfiles(
        self,
    ) -> None:
        run_dir = _make_run(self.root, clean_names=False, separate_notes=False)
        doc = json.loads((run_dir / "categorize.json").read_text(encoding="utf-8"))
        mp4_1 = run_dir.joinpath(*PurePosixPath(doc["clips"][0]["destination"]).parts)
        mp4_2 = run_dir.joinpath(*PurePosixPath(doc["clips"][1]["destination"]).parts)
        orig_1 = mp4_1.read_bytes()
        orig_2 = mp4_2.read_bytes()

        real_replace = os.replace
        calls = 0

        def fail_on_third(
            src: os.PathLike[str] | str, dst: os.PathLike[str] | str
        ) -> None:
            nonlocal calls
            calls += 1
            # Call 1 = backup replace, calls 2-3 = phase 1 staging; fail on call 4 (phase 2)
            if calls == 4:
                raise OSError("simulated disk full")
            real_replace(src, dst)

        with (
            mock.patch.object(os, "replace", side_effect=fail_on_third),
            self.assertRaisesRegex(OSError, "simulated disk full"),
        ):
            cs_recategorize.recategorize(
                run_dir,
                overrides={
                    "T3-1 c01": DateOverride(date(1994, 11, 9), "14:20"),
                    "T3-1 c02": DateOverride(date(1994, 12, 25), "09:00"),
                },
            )
        # Both original files restored intact and no hidden stage files left behind.
        self.assertTrue(mp4_1.is_file())
        self.assertEqual(mp4_1.read_bytes(), orig_1)
        self.assertTrue(mp4_2.is_file())
        self.assertEqual(mp4_2.read_bytes(), orig_2)
        dotfiles = [p for p in run_dir.rglob(".*") if p.is_file()]
        self.assertEqual(dotfiles, [])

    def test_copy_to_out_dir_cleans_up_partial_output_on_error(self) -> None:
        run_dir = _make_run(self.root, clean_names=False, separate_notes=False)
        out_dir = self.root / "partial-out"
        with (
            mock.patch.object(
                cs_recategorize.shutil, "copy2", side_effect=OSError("copy failed")
            ),
            self.assertRaisesRegex(OSError, "copy failed"),
        ):
            cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
                out_dir=out_dir,
            )
        self.assertFalse(out_dir.exists())

    def test_case_insensitive_destination_collision_is_refused(self) -> None:
        specs = [
            {
                "index": 1,
                "tape": "Alpha",
                "start": 0.0,
                "end": 10.0,
                "day": "1990-05-01",
                "time": None,
                "flags": [],
                "scene": "Park",
                "title": (),
                "transcript": "",
            },
            {
                "index": 1,
                "tape": "alpha",
                "start": 0.0,
                "end": 10.0,
                "day": "1991-05-01",
                "time": None,
                "flags": [],
                "scene": "Park",
                "title": (),
                "transcript": "",
            },
        ]
        run_dir = _make_run(
            self.root, clean_names=True, separate_notes=False, clips_spec=specs
        )
        with self.assertRaisesRegex(UsageError, "collision"):
            cs_recategorize.recategorize(
                run_dir,
                overrides={"alpha_clip01.mp4": DateOverride(date(1990, 5, 1), None)},
                dry_run=True,
            )

    def test_case_only_sidecar_rename_preserves_new_sidecar(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        # Simulate a case-only rename on the same path by making old_txt and new_txt
        # point to the same inode (samefile -> True) even if Path.resolve differs.
        with mock.patch.object(os.path, "samefile", return_value=True) as samefile_mock:
            outcome = cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
            )
        self.assertEqual(outcome.changed_count, 1)
        self.assertGreaterEqual(samefile_mock.call_count, 1)
        new_txt = cs_categorize_names.sidecar_path(
            run_dir, outcome.changes[0].new_relpath, separate_notes=True
        )
        self.assertTrue(new_txt.is_file())

    def test_refuses_symlinked_notes_dir(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        outside = self.root / "outside_notes"
        outside.mkdir()
        real_notes = run_dir / "notes"
        for child in list(real_notes.iterdir()):
            child.rename(outside / child.name)
        real_notes.rmdir()
        real_notes.symlink_to(outside)
        with self.assertRaisesRegex(InputError, "symlink"):
            cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
            )
        # _prune_empty_dirs also leaves symlinked notes/ untouched
        empty_inside = outside / "by_year" / "1999"
        empty_inside.mkdir(parents=True)
        cs_recategorize._prune_empty_dirs(run_dir)
        self.assertTrue(empty_inside.is_dir())

    def test_same_second_backups_are_disambiguated(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        fixed_now = datetime(2026, 5, 1, 12, 0, 0)
        with mock.patch.object(cs_recategorize, "datetime") as dt_mock:
            dt_mock.now.return_value = fixed_now
            out1 = cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
            )
            out2 = cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1995, 11, 9), "14:20")},
            )
            out3 = cs_recategorize.recategorize(
                run_dir,
                overrides={"T3-1 c01": DateOverride(date(1996, 11, 9), "14:20")},
            )
        self.assertIsNotNone(out1.backup_path)
        self.assertIsNotNone(out2.backup_path)
        self.assertIsNotNone(out3.backup_path)
        assert (
            out1.backup_path is not None
            and out2.backup_path is not None
            and out3.backup_path is not None
        )
        self.assertNotEqual(out1.backup_path, out2.backup_path)
        self.assertTrue(out1.backup_path.is_file())
        self.assertTrue(out2.backup_path.is_file())
        self.assertTrue(out3.backup_path.is_file())
        self.assertTrue(out2.backup_path.name.endswith("-2.json"))
        self.assertTrue(out3.backup_path.name.endswith("-3.json"))

    def test_empty_changes_is_clean_noop_without_backup_or_rewrite(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        # First apply an override so clip01 already has override=True on 1994-11-09.
        cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
        )
        backups_before = sorted((run_dir / "notes").glob("categorize.bak*.json"))
        cat_mtime_before = (run_dir / "categorize.json").stat().st_mtime_ns
        # Re-applying the exact same override produces zero changes -> no-op!
        outcome = cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
        )
        self.assertEqual(outcome.changed_count, 0)
        self.assertIsNone(outcome.backup_path)
        self.assertEqual(
            sorted((run_dir / "notes").glob("categorize.bak*.json")), backups_before
        )
        self.assertEqual(
            (run_dir / "categorize.json").stat().st_mtime_ns, cat_mtime_before
        )

    def test_persist_overrides_drops_stale_compact_tag_key(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        ov_path = run_dir / "notes" / "overrides.json"
        ov_path.write_text(
            json.dumps({"T3-1 c01": {"day": "1990-01-02"}}) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(date(1994, 11, 9), "14:20")},
        )
        saved = json.loads(ov_path.read_text(encoding="utf-8"))
        self.assertNotIn("T3-1 c01", saved)
        self.assertIn("3_51890146_unmarked_cases_2_1_video_clip01.mp4", saved)

    def _make_swapped_run(self) -> tuple[Path, str, str]:
        specs = [
            {
                "index": 1,
                "start": 0.0,
                "end": 10.0,
                "day": "1986-11-09",
                "time": None,
                "flags": [],
                "scene": "Beach",
                "title": (),
                "transcript": "Clip one speech",
            },
            {
                "index": 2,
                "start": 10.0,
                "end": 20.0,
                "day": "1987-03-15",
                "time": None,
                "flags": [],
                "scene": "Beach",
                "title": (),
                "transcript": "Clip two speech",
            },
        ]
        rel_a = "by_year/1986/1986-11-09 - Beach (T3-1 c01).mp4"
        rel_b = "by_year/1987/1987-03-15 - Beach (T3-1 c02).mp4"
        run_dir = _make_run(
            self.root,
            clean_names=True,
            separate_notes=True,
            clips_spec=specs,
            rename_map={rel_a: rel_b, rel_b: rel_a},
        )
        cat_path = run_dir / "categorize.json"
        doc = json.loads(cat_path.read_text(encoding="utf-8"))
        doc["clips"][0]["destination"] = rel_b
        doc["clips"][1]["destination"] = rel_a
        cat_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        return run_dir, rel_a, rel_b

    def test_swapping_two_clips_preserves_both_rewritten_sidecars(self) -> None:
        run_dir, rel_a, rel_b = self._make_swapped_run()
        outcome = cs_recategorize.recategorize(
            run_dir,
            overrides={
                "T3-1 c01": DateOverride(date(1986, 11, 9), None),
                "T3-1 c02": DateOverride(date(1987, 3, 15), None),
            },
        )
        self.assertEqual(outcome.changed_count, 2)
        self.assertEqual(outcome.changes[0].old_relpath, PurePosixPath(rel_b))
        self.assertEqual(outcome.changes[0].new_relpath, PurePosixPath(rel_a))
        self.assertEqual(outcome.changes[1].old_relpath, PurePosixPath(rel_a))
        self.assertEqual(outcome.changes[1].new_relpath, PurePosixPath(rel_b))
        txt_a = cs_categorize_names.sidecar_path(
            run_dir, PurePosixPath(rel_a), separate_notes=True
        )
        txt_b = cs_categorize_names.sidecar_path(
            run_dir, PurePosixPath(rel_b), separate_notes=True
        )
        self.assertTrue(txt_a.is_file())
        self.assertTrue(txt_b.is_file())
        self.assertIn("Clip one speech", txt_a.read_text(encoding="utf-8"))
        self.assertIn("1986-11-09", txt_a.read_text(encoding="utf-8"))
        self.assertIn("Clip two speech", txt_b.read_text(encoding="utf-8"))
        self.assertIn("1987-03-15", txt_b.read_text(encoding="utf-8"))

    def test_in_place_rollback_restores_overwritten_sidecar_bytes(self) -> None:
        run_dir, rel_a, rel_b = self._make_swapped_run()
        txt_a = cs_categorize_names.sidecar_path(
            run_dir, PurePosixPath(rel_a), separate_notes=True
        )
        txt_b = cs_categorize_names.sidecar_path(
            run_dir, PurePosixPath(rel_b), separate_notes=True
        )
        orig_a = txt_a.read_bytes()
        orig_b = txt_b.read_bytes()

        real_write_atomic = cs_recategorize._write_atomic

        def fail_on_categorize_json(target: Path, payload: bytes) -> None:
            if target.name == "categorize.json":
                raise OSError("simulated json commit failure")
            real_write_atomic(target, payload)

        with (
            mock.patch.object(
                cs_recategorize, "_write_atomic", side_effect=fail_on_categorize_json
            ),
            self.assertRaisesRegex(OSError, "simulated json commit failure"),
        ):
            cs_recategorize.recategorize(
                run_dir,
                overrides={
                    "T3-1 c01": DateOverride(date(1986, 11, 9), None),
                    "T3-1 c02": DateOverride(date(1987, 3, 15), None),
                },
            )
        self.assertEqual(txt_a.read_bytes(), orig_a)
        self.assertEqual(txt_b.read_bytes(), orig_b)


class RecategorizePlanM4Tests(unittest.TestCase):
    """Public parse_override_entry, InputError wrapping, bool rejection, shift warnings, sorting."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_public_parse_override_entry_exposed(self) -> None:
        entry = cs_categorize_overrides.parse_override_entry(
            "clip01.mp4", {"day": "1994-11-09", "time": "14:20"}
        )
        self.assertEqual(entry, DateOverride(date(1994, 11, 9), "14:20", False))

    def test_malformed_day_flag_and_bool_numbers_raise_input_error_or_default(
        self,
    ) -> None:
        run_dir = _make_run(self.root, clean_names=False, separate_notes=False)
        doc_path = run_dir / "categorize.json"

        # Invalid ISO day -> InputError (not ValueError)
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["clips"][0]["vote"]["day"] = "not-a-date"
        doc_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_dir)

        # Invalid Flag -> InputError (not ValueError)
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["clips"][0]["vote"]["day"] = "1986-11-09"
        doc["clips"][0]["flags"] = ["bogus-flag"]
        doc_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_dir)

        # Bool for numeric fields is rejected with InputError
        doc["clips"][0]["flags"] = []
        for patch in (
            ("settings", "min_confidence", True),
            ("clip", "start", True),
            ("clip", "end", False),
            ("vote", "share", True),
        ):
            mut = json.loads(json.dumps(doc))
            if patch[0] == "settings":
                mut["settings"][patch[1]] = patch[2]
            elif patch[0] == "clip":
                mut["clips"][0][patch[1]] = patch[2]
            else:
                mut["clips"][0]["vote"][patch[1]] = patch[2]
            doc_path.write_text(json.dumps(mut), encoding="utf-8", newline="\n")
            with self.assertRaises(InputError):
                cs_recategorize_plan.load_run(run_dir)

    def test_shift_warns_when_matching_undated_clips(self) -> None:
        run_dir = _make_run(self.root, clean_names=True, separate_notes=True)
        outcome = cs_recategorize.recategorize(
            run_dir, shifts=("T3-1:+8",), dry_run=True
        )
        self.assertEqual(len(outcome.warnings), 1)
        self.assertIn("undated", outcome.warnings[0])
        self.assertIn("clip03.mp4", outcome.warnings[0])

        # CLI prints the warning to stderr
        ns = argparse.Namespace(
            categorized_dir=run_dir,
            overrides=None,
            shift=["T3-1:+8"],
            out_dir=None,
            dry_run=True,
        )
        err, out = io.StringIO(), io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            code = cs_recategorize_cli.run_recategorize(ns, tool_version="0.5.0")
        self.assertEqual(code, 0)
        self.assertIn("warning:", err.getvalue())

    def test_plan_moves_sorts_tape_clips_by_index_before_out_of_order_check(
        self,
    ) -> None:
        # Clips stored out of index order in categorize.json: index 3, 1, 2
        # In true index order (1, 2, 3): 1995-01-02, 1990-01-02, 1995-01-03 -> clip 2 is OUT_OF_ORDER!
        # Unsorted (3, 1, 2): 1995-01-03, 1995-01-02, 1990-01-02 -> clip 2 is last, so NOT flagged!
        specs = [
            {
                "index": 3,
                "start": 20.0,
                "end": 30.0,
                "day": "1995-01-03",
                "time": None,
                "flags": [],
                "scene": "C",
                "title": (),
                "transcript": "",
            },
            {
                "index": 1,
                "start": 0.0,
                "end": 10.0,
                "day": "1995-01-02",
                "time": None,
                "flags": [],
                "scene": "A",
                "title": (),
                "transcript": "",
            },
            {
                "index": 2,
                "start": 10.0,
                "end": 20.0,
                "day": "1990-01-02",
                "time": None,
                "flags": [],
                "scene": "B",
                "title": (),
                "transcript": "",
            },
        ]
        run_dir = _make_run(
            self.root, clean_names=False, separate_notes=False, clips_spec=specs
        )
        run = cs_recategorize_plan.load_run(run_dir)
        moves = cs_recategorize_plan.plan_moves(run, {})
        by_index = {m.clip.source.index: m for m in moves}
        self.assertEqual([f.value for f in by_index[2].new_flags], ["out-of-order"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
