"""Edge-case and error-path tests for cs_recategorize and cs_recategorize_plan."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path, PurePosixPath
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_recategorize  # noqa: E402 - import follows sys.path bootstrap
import cs_recategorize_plan  # noqa: E402 - same bootstrap
from cs_categorize_overrides import DateOverride  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from test_cs_recategorize import _make_run  # noqa: E402 - same bootstrap


class RecategorizeEdgeTests(unittest.TestCase):
    """Error handling, malformed inputs, pruning, and collision edge cases."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_plan_validation_and_sidecar_error_paths(self) -> None:
        with self.assertRaises(UsageError):
            cs_recategorize_plan.parse_shift_spec("T3-1 c0:+1")
        parsed_ov = cs_recategorize_plan.parse_overrides_mapping(
            {"a.mp4": {"day": "1990-01-02"}}
        )
        self.assertIn("a.mp4", parsed_ov)
        with self.assertRaises(InputError):
            cs_recategorize_plan.safe_relpath(123)
        with self.assertRaises(InputError):
            cs_recategorize_plan.safe_relpath("a\\b.mp4")

        bad_dir = self.root / "bad-run"
        bad_dir.mkdir()
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(bad_dir)
        (bad_dir / "categorize.json").write_text("{}", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(bad_dir)
        (bad_dir / "categorize.json").write_text(
            json.dumps({"clips": []}), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(bad_dir)

        run_dir = _make_run(self.root / "rm", clean_names=False, separate_notes=False)
        rm_path = run_dir / "notes" / "rename_map.json"
        rm_path.parent.mkdir(parents=True, exist_ok=True)
        rm_path.write_text("{bad", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_dir)
        rm_path.write_text("[]", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_dir)
        rm_path.write_text(json.dumps({"a": 123}), encoding="utf-8", newline="\n")
        loaded = cs_recategorize_plan.load_run(run_dir)
        self.assertEqual(len(loaded.clips), 3)
        rm_path.unlink()

        tname, title, scene = cs_recategorize_plan._parse_sidecar("not six", "slug")
        self.assertEqual((tname, title, scene), ("slug.mp4", None, None))
        with self.assertRaises(InputError):
            cs_recategorize_plan._parse_vote("not-a-dict")
        with self.assertRaises(InputError):
            cs_recategorize_plan._strict_int({"voters": -1}, "voters", 0)

        run_sym = _make_run(self.root / "sym", clean_names=False, separate_notes=False)
        doc_sym = json.loads((run_sym / "categorize.json").read_text(encoding="utf-8"))
        first_rel = PurePosixPath(doc_sym["clips"][0]["destination"])
        first_mp4 = run_sym.joinpath(*first_rel.parts)
        first_txt = first_mp4.with_suffix(".txt")
        other = self.root / "other.txt"
        other.write_text("hi", encoding="utf-8", newline="\n")
        first_txt.unlink()
        os.symlink(other, first_txt)
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_sym)
        first_txt.unlink()
        first_txt.write_bytes(b"\xff\xfe")
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_sym)
        first_txt.unlink()
        loaded_no_txt = cs_recategorize_plan.load_run(run_sym)
        self.assertIsNone(loaded_no_txt.clips[0].prior_txt)
        first_mp4.unlink()
        os.symlink(other, first_mp4)
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_sym)

    def test_engine_backups_pruning_malformed_sidecar_and_collisions(self) -> None:
        run_dir = _make_run(self.root / "e1", clean_names=False, separate_notes=False)
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(run_dir)
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(run_dir, shifts=("NOPE:+1",), dry_run=True)
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(
                run_dir,
                overrides={"missing.mp4": DateOverride(date(1990, 1, 1))},
                dry_run=True,
            )
        res_whole = cs_recategorize.recategorize(
            run_dir, shifts=("T3-1:+2",), dry_run=True
        )
        self.assertGreaterEqual(res_whole.changed_count, 1)
        self.assertEqual(res_whole.changes[0].as_dict()["tag"], "T3-1 c01")

        # Same-date override (old_rel == new_rel, override flag flips True)
        same_out = cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(date(1986, 11, 9), "14:20")},
            dry_run=False,
        )
        self.assertEqual(same_out.changed_count, 1)

        # Mark only dated clip as undated -> prunes by_year/ completely, and test malformed sidecar rewrite
        clip1_txt = (
            run_dir
            / "by_year"
            / "1986"
            / "1986-11-09_1420_3_51890146_unmarked_cases_2_1_video_clip01.txt"
        )
        clip1_txt.write_text("malformed sidecar\n", encoding="utf-8", newline="\n")
        outcome_undated = cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(None, None, undated=True)},
            dry_run=False,
        )
        self.assertIsNotNone(outcome_undated.backup_path)
        assert outcome_undated.backup_path is not None
        self.assertEqual(same_out.backup_path.name, "categorize.bak.json")  # type: ignore[union-attr]
        self.assertFalse((run_dir / "by_year").exists())

        # Remove notes/ to hit second fallback categorize.bak-<stamp>.json and prune undated/
        shutil.rmtree(run_dir / "notes")
        clip2_txt = (
            run_dir
            / "undated"
            / "untrusted_date"
            / "3_51890146_unmarked_cases_2_1_video_clip02.txt"
        )
        clip2_txt.unlink()
        outcome2 = cs_recategorize.recategorize(
            run_dir,
            overrides={
                "T3-1 c01": DateOverride(date(1991, 5, 1), None),
                "T3-1 c02": DateOverride(date(1991, 5, 2), None),
                "T3-1 c03": DateOverride(date(1991, 5, 3), None),
            },
            dry_run=False,
        )
        self.assertEqual(outcome2.changed_count, 3)
        self.assertFalse((run_dir / "undated").exists())

        # Merge with existing notes/overrides.json
        outcome3 = cs_recategorize.recategorize(
            run_dir,
            overrides={"T3-1 c01": DateOverride(date(1992, 6, 1), None)},
            dry_run=False,
        )
        self.assertEqual(outcome3.changed_count, 1)
        saved = json.loads(
            (run_dir / "notes" / "overrides.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(saved), 3)

        # Collisions, missing mp4, existing out_dir, duplicate destinations, multi-tape shift, atomic write cleanup
        run_err = _make_run(self.root / "e2", clean_names=False, separate_notes=False)
        existing_out = self.root / "exists-out"
        existing_out.mkdir()
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(
                run_err, shifts=("T3-1 c01:+1",), out_dir=existing_out
            )
        target_col = (
            run_err
            / "by_year"
            / "1987"
            / "1987-11-09_1420_3_51890146_unmarked_cases_2_1_video_clip01.mp4"
        )
        target_col.parent.mkdir(parents=True, exist_ok=True)
        target_col.write_bytes(b"blocker")
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(run_err, shifts=("T3-1 c01:+1",))
        target_col.unlink()
        orig_mp4 = (
            run_err
            / "by_year"
            / "1986"
            / "1986-11-09_1420_3_51890146_unmarked_cases_2_1_video_clip01.mp4"
        )
        orig_mp4.unlink()
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(run_err, shifts=("T3-1 c01:+1",))
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(
                run_err, shifts=("T3-1 c01:+1",), out_dir=self.root / "out-missing"
            )

        run_dup = _make_run(self.root / "e3", clean_names=False, separate_notes=False)
        doc_dup = json.loads((run_dup / "categorize.json").read_text(encoding="utf-8"))
        doc_dup["clips"].append({"ok": False, "reason": "failed"})
        doc_dup["clips"].append(dict(doc_dup["clips"][0]))
        (run_dup / "categorize.json").write_text(
            json.dumps(doc_dup), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError):
            cs_recategorize.recategorize(
                run_dup,
                overrides={"T3-1 c01": DateOverride(date(1990, 1, 1))},
                dry_run=True,
            )
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(run_dup, shifts=("T3-1 c02:+1",), dry_run=True)

        run_mt = _make_run(
            self.root / "mt",
            clean_names=False,
            separate_notes=False,
            clips_spec=[
                {
                    "tape": "other_tape",
                    "index": 1,
                    "start": 0.0,
                    "end": 5.0,
                    "day": "1986-05-05",
                    "time": None,
                    "flags": [],
                },
                {
                    "tape": "3_51890146_unmarked_cases_2_1_video",
                    "index": 1,
                    "start": 0.0,
                    "end": 5.0,
                    "day": "1986-05-05",
                    "time": None,
                    "flags": [],
                },
            ],
        )
        res_mt = cs_recategorize.recategorize(
            run_mt, shifts=("T3-1 c01:+1",), dry_run=True
        )
        self.assertEqual(res_mt.changed_count, 1)

        bad_target = self.root / "dir-as-target"
        bad_target.mkdir()
        with self.assertRaises(OSError):
            cs_recategorize._write_atomic(bad_target, b"data")

    def test_reset_years_and_short_clip_preserved_in_recategorize(self) -> None:
        run_dir = _make_run(
            self.root / "reset-short",
            clean_names=False,
            separate_notes=False,
            clips_spec=[
                {
                    "tape": "t1",
                    "index": 1,
                    "start": 0.0,
                    "end": 10.0,
                    "day": "1996-01-01",
                    "time": None,
                    "flags": ["reset-clock"],
                },
                {
                    "tape": "t1",
                    "index": 2,
                    "start": 10.0,
                    "end": 12.0,
                    "day": "1998-06-15",
                    "time": None,
                    "flags": [],
                },
            ],
        )
        cat_path = run_dir / "categorize.json"
        doc = json.loads(cat_path.read_text(encoding="utf-8"))
        doc["settings"]["reset_years"] = [1996]
        doc["clips"][1]["vote"] = {
            "day": "1998-06-15",
            "time": None,
            "share": 1.0,
            "voters": 2,
            "winners": 2,
        }
        cat_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        loaded = cs_recategorize_plan.load_run(run_dir)
        self.assertEqual(loaded.reset_years, frozenset({1996}))
        moves = cs_recategorize_plan.plan_moves(loaded, {})
        self.assertIn("reset-clock", [f.value for f in moves[0].new_flags])
        self.assertEqual(moves[1].new_flags, ())

    def test_shift_zero_refused_and_non_finite_or_duplicate_json_rejected(self) -> None:
        with self.assertRaises(UsageError):
            cs_recategorize_plan.parse_shift_spec("T3-1:+0")
        with self.assertRaises(UsageError):
            cs_recategorize_plan.parse_shift_spec("T3-1:0")
        with self.assertRaises(InputError):
            cs_recategorize_plan._strict_float({"x": float("nan")}, "x", 0.5)
        with self.assertRaises(InputError):
            cs_recategorize_plan._strict_float({"x": float("inf")}, "x", 0.5)

        run_dup = self.root / "dup-json"
        run_dup.mkdir()
        (run_dup / "categorize.json").write_text(
            '{"clips": [], "clips": [], "settings": {}}',
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(InputError):
            cs_recategorize_plan.load_run(run_dup)

    def test_out_dir_inside_categorized_or_failure_rolls_back(self) -> None:
        run_dir = _make_run(self.root / "rb", clean_names=False, separate_notes=False)
        with self.assertRaises(UsageError):
            cs_recategorize.recategorize(
                run_dir, shifts=("T3-1 c01:+1",), out_dir=run_dir / "nested"
            )
        out_fail = self.root / "rb-out"
        with (
            mock.patch.object(
                cs_recategorize,
                "_persist_overrides",
                side_effect=OSError("disk full"),
            ),
            self.assertRaises(OSError),
        ):
            cs_recategorize.recategorize(
                run_dir, shifts=("T3-1 c01:+1",), out_dir=out_fail
            )
        self.assertFalse(out_fail.exists())

    def test_prune_empty_dirs_suppresses_oserror_on_iterdir_and_rmdir(self) -> None:
        import cs_recategorize_fs

        run_dir = self.root / "prune-perm"
        year_dir = run_dir / "by_year" / "1995"
        year_dir.mkdir(parents=True)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            cs_recategorize_fs.prune_empty_dirs(run_dir)
        self.assertTrue(year_dir.is_dir())
        with mock.patch.object(Path, "rmdir", side_effect=OSError("busy")):
            cs_recategorize_fs.prune_empty_dirs(run_dir)
        self.assertTrue(year_dir.is_dir())

    def test_check_out_dir_parents_and_plan_validation_edges(self) -> None:
        import cs_recategorize_fs

        target = self.root / "real_target"
        target.mkdir()
        link = self.root / "link_parent"
        link.symlink_to(target)
        with self.assertRaises(UsageError):
            cs_recategorize_fs.check_out_dir_parents(link / "out")
        if sys.platform == "darwin":
            cs_recategorize_fs.check_out_dir_parents(
                Path("/var/nonexistent-camsplit-test-dir")
            )

        bad_rm = self.root / "bad-rm"
        (bad_rm / "notes").mkdir(parents=True)
        (bad_rm / "notes" / "rename_map.json").write_bytes(b"\xff\xfe")
        with self.assertRaises(InputError):
            cs_recategorize_plan._read_rename_map(bad_rm)

        self.assertIsNone(cs_recategorize_plan._parse_vote(None).day)
        for bad_vote in ({"day": 123}, {"time": 123}):
            with self.assertRaises(InputError):
                cs_recategorize_plan._parse_vote(bad_vote)

        run_dir = _make_run(
            self.root / "bad-flags", clean_names=False, separate_notes=False
        )
        for bad_flags in ("not-a-list", [123]):
            row = {
                "status": "ok",
                "destination": "by_year/1995/clip.mp4",
                "tape": "tape",
                "index": 1,
                "start": 0.0,
                "end": 1.0,
                "source": "clip.mp4",
                "flags": bad_flags,
            }
            with self.assertRaises(InputError):
                cs_recategorize_plan._load_clip_row(
                    run_dir, 0, row, {}, separate_notes=False
                )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
