"""Branch-coverage tests for Wave 2A hardening paths (cs_keep, cs_discover, cs_proc, cs_resume)."""

from __future__ import annotations

import math
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_discover  # noqa: E402 - import follows the sys.path bootstrap above
import cs_keep  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_resume  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap


class Wave2ABranchTests(unittest.TestCase):
    """Cover every defensive branch added in Wave 2A hardening."""

    def test_cap_timeout_handles_non_finite(self) -> None:
        self.assertEqual(cs_proc.cap_timeout(math.inf), cs_proc.MAX_DURATION_TIMEOUT_S)
        self.assertEqual(cs_proc.cap_timeout(math.nan), cs_proc.MAX_DURATION_TIMEOUT_S)

    def test_keep_copy_one_refuses_lstat_symlink_and_non_regular(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "a.txt"
            src.write_text("hi", encoding="utf-8", newline="\n")
            item = cs_keep.KeptFile(src, Path("a.txt"), root / "out" / "a.txt")

            fake_lnk = mock.Mock(
                st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0, st_dev=1, st_ino=1
            )
            with (
                mock.patch.object(cs_keep.os, "lstat", return_value=fake_lnk),
                self.assertRaises(OSError),
            ):
                cs_keep._copy_one(item)

            fake_dir = mock.Mock(
                st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0, st_dev=1, st_ino=1
            )
            with (
                mock.patch.object(cs_keep.os, "lstat", return_value=fake_dir),
                self.assertRaises(OSError),
            ):
                cs_keep._copy_one(item)

    def test_discover_skips_symlink_pointing_into_own_output_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "work" / "run-01"
            out_dir.mkdir(parents=True)
            (out_dir / "plan.json").write_text("{}", encoding="utf-8", newline="\n")
            target = out_dir / "clip.mp4"
            target.write_bytes(b"clip")
            link = root / "link.mp4"
            link.write_bytes(b"placeholder")
            real_is_symlink = Path.is_symlink
            real_resolve = Path.resolve

            def fake_is_symlink(self_p: Path) -> bool:
                return True if self_p == link else real_is_symlink(self_p)

            def fake_resolve(self_p: Path, strict: bool = False) -> Path:
                if self_p == link:
                    return real_resolve(target, strict=strict)
                return real_resolve(self_p, strict=strict)

            with (
                mock.patch.object(Path, "is_symlink", fake_is_symlink),
                mock.patch.object(Path, "resolve", fake_resolve),
            ):
                self.assertEqual(cs_discover.discover_tapes(root, recursive=True), [])

    def test_resume_splits_matches_pair_rejects_malformed_csv_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            clips = run / "clips"
            clips.mkdir()
            (clips / "tape_clip01.mp4").write_bytes(b"c1")
            clips_dirs = {"clips": clips}
            expected = {"tape_clip01.mp4"}

            # Bad UTF-8 triggers read error path.
            bad_utf8 = run / "splits-bad.csv"
            bad_utf8.write_bytes(b"\xff\xfe")
            self.assertFalse(
                cs_resume.splits_matches_pair(bad_utf8, clips_dirs, expected)
            )

            # Header-only (empty rows).
            empty = run / "splits-empty.csv"
            empty.write_text(
                "clip,file,start,end,duration,flags,first_stamp\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertFalse(cs_resume.splits_matches_pair(empty, clips_dirs, expected))

            # Single-component file cell (len(rel.parts) != 2).
            flat = run / "splits-flat.csv"
            flat.write_text(
                "clip,file,start,end,duration,flags,first_stamp\n"
                "1,tape_clip01.mp4,0,10,10,,\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertFalse(cs_resume.splits_matches_pair(flat, clips_dirs, expected))

            # Rows referencing two different folders (len(folder_names) != 1).
            mixed = run / "splits-mixed.csv"
            mixed.write_text(
                "clip,file,start,end,duration,flags,first_stamp\n"
                "1,clips/tape_clip01.mp4,0,10,10,,\n"
                "2,clips-2/tape_clip02.mp4,10,20,10,,\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertFalse(cs_resume.splits_matches_pair(mixed, clips_dirs, expected))

            # Sanity check: _has_cut_outputs with a 1-clip plan rejects mismatched splits.
            tape = run / "tape.mp4"
            tape.write_bytes(b"tape")
            tid = cs_plan.tape_id(tape, ProbeFacts(10.0, 30.0, 640, 480, False))
            plan = cs_plan.Plan(
                tid,
                "tape",
                None,
                {},
                (),
                (),
                (cs_plan.PlanClip(1, 0.0, 10.0, (), None),),
                "0.4.0",
            )
            self.assertFalse(cs_resume._has_cut_outputs(run, plan))


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
