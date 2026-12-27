"""Tests for cs_keep: copying chosen work-area outputs safely and retiring the work area."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_keep  # noqa: E402 - import follows the sys.path bootstrap above
import cs_publish  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap


class KeepCase(unittest.TestCase):
    """A temporary work area with clips and categorized outputs, and a destination folder."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.tmp / "camsplit-family"
        self.dest = self.tmp / "keepers"
        self.clip1 = self.work / "tape_1" / "run-01" / "clips" / "tape_1_clip01.mp4"
        self.clip2 = self.work / "tape_1" / "run-01" / "clips" / "tape_1_clip02.mp4"
        self.cat_file = (
            self.work / "categorized" / "run-01" / "by_year" / "2001" / "clip.mp4"
        )
        for path, data in (
            (self.clip1, b"clip-one"),
            (self.clip2, b"clip-two"),
            (self.cat_file, b"cat-one"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


class KeepSuccessTests(KeepCase):
    def test_copies_relative_and_absolute_sources_and_writes_done_marker(self) -> None:
        outcome = cs_keep.keep(
            self.work,
            [Path("tape_1/run-01/clips/tape_1_clip01.mp4"), self.cat_file],
            self.dest,
        )
        self.assertEqual(outcome.dest, self.dest)
        self.assertEqual(outcome.marker, self.work / cs_scratch.DONE_MARKER)
        self.assertTrue((self.work / cs_scratch.DONE_MARKER).is_file())
        self.assertEqual(
            (self.dest / "tape_1/run-01/clips/tape_1_clip01.mp4").read_bytes(),
            b"clip-one",
        )
        self.assertEqual(
            (self.dest / "categorized/run-01/by_year/2001/clip.mp4").read_bytes(),
            b"cat-one",
        )
        self.assertEqual(len(outcome.copied), 2)

    def test_copies_folder_recursively_and_deduplicates_overlapping_sources(
        self,
    ) -> None:
        tape_dir = self.work / "tape_1"
        outcome = cs_keep.keep(self.work, [tape_dir, self.clip1], self.dest)
        self.assertEqual(
            [item.relpath.as_posix() for item in outcome.copied],
            [
                "tape_1/run-01/clips/tape_1_clip01.mp4",
                "tape_1/run-01/clips/tape_1_clip02.mp4",
            ],
        )
        self.assertEqual(
            (self.dest / "tape_1/run-01/clips/tape_1_clip02.mp4").read_bytes(),
            b"clip-two",
        )

    def test_no_retire_skips_writing_done_marker(self) -> None:
        outcome = cs_keep.keep(self.work, [self.clip1], self.dest, retire=False)
        self.assertIsNone(outcome.marker)
        self.assertFalse((self.work / cs_scratch.DONE_MARKER).exists())
        self.assertEqual(
            (self.dest / "tape_1/run-01/clips/tape_1_clip01.mp4").read_bytes(),
            b"clip-one",
        )

    def test_skips_ds_store_and_appledouble_files_in_copied_folder(self) -> None:
        clips_dir = self.work / "tape_1" / "run-01" / "clips"
        (clips_dir / ".DS_Store").write_bytes(b"finder")
        (clips_dir / "._tape_1_clip01.mp4").write_bytes(b"appledouble")
        outcome = cs_keep.keep(self.work, [clips_dir], self.dest, retire=False)
        names = [item.relpath.name for item in outcome.copied]
        self.assertNotIn(".DS_Store", names)
        self.assertNotIn("._tape_1_clip01.mp4", names)
        self.assertEqual(names, ["tape_1_clip01.mp4", "tape_1_clip02.mp4"])

    def test_realpath_mismatch_between_work_and_absolute_source_succeeds(self) -> None:
        # Simulate macOS /var -> /private/var symlinked ancestor on --work
        alias_parent = self.tmp / "alias_parent"
        real_parent = self.tmp / "real_parent"
        real_parent.mkdir()
        alias_parent.symlink_to(real_parent)
        real_work = real_parent / "work"
        real_work.mkdir()
        src_file = real_work / "clip.mp4"
        src_file.write_bytes(b"ok")
        alias_work = alias_parent / "work"
        outcome = cs_keep.keep(
            alias_work, [src_file, alias_work / "clip.mp4"], self.dest, retire=False
        )
        self.assertEqual(len(outcome.copied), 1)
        self.assertEqual((self.dest / "clip.mp4").read_bytes(), b"ok")


class KeepRefusalTests(KeepCase):
    def test_refuses_overwrite_without_writing_anything_or_done_marker(self) -> None:
        existing = self.dest / "tape_1/run-01/clips/tape_1_clip02.mp4"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"original")
        with self.assertRaisesRegex(UsageError, "already exists"):
            cs_keep.keep(self.work, [self.clip1, self.clip2], self.dest)
        self.assertFalse((self.dest / "tape_1/run-01/clips/tape_1_clip01.mp4").exists())
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertFalse((self.work / cs_scratch.DONE_MARKER).exists())

    def test_refuses_destination_ancestor_that_is_a_file_or_symlink(self) -> None:
        self.dest.mkdir()
        (self.dest / "tape_1").write_bytes(b"blocker")
        with self.assertRaisesRegex(UsageError, "not a folder"):
            cs_keep.keep(self.work, [self.clip1], self.dest)
        self.assertFalse((self.work / cs_scratch.DONE_MARKER).exists())

        (self.dest / "tape_1").unlink()
        other = self.tmp / "other"
        other.mkdir()
        (self.dest / "tape_1").symlink_to(other)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(self.work, [self.clip1], self.dest)

    def test_refuses_bad_work_folder(self) -> None:
        with self.assertRaises(UsageError):
            cs_keep.keep(self.tmp / "absent", [Path("x")], self.dest)
        link = self.tmp / "work_link"
        link.symlink_to(self.work)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(link, [Path("tape_1")], self.dest)

    def test_refuses_bad_dest_folder(self) -> None:
        file_dest = self.tmp / "file_dest"
        file_dest.write_bytes(b"x")
        with self.assertRaises(UsageError):
            cs_keep.keep(self.work, [self.clip1], file_dest)

        link_dest = self.tmp / "link_dest"
        link_dest.symlink_to(self.tmp)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(self.work, [self.clip1], link_dest)

        with self.assertRaisesRegex(UsageError, "inside --work"):
            cs_keep.keep(self.work, [self.clip1], self.work / "sub")

        with self.assertRaisesRegex(UsageError, "inside --work"):
            cs_keep.keep(self.work, [self.clip1], self.work)

        inputs_dest = self.tmp / "area" / "inputs" / "out"
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            cs_keep.keep(self.work, [self.clip1], inputs_dest)

    def test_refuses_empty_sources_and_missing_source(self) -> None:
        with self.assertRaises(UsageError):
            cs_keep.keep(self.work, [], self.dest)
        with self.assertRaises(InputError):
            cs_keep.keep(self.work, [Path("tape_1/missing.mp4")], self.dest)

    def test_refuses_source_escaping_work_or_equal_to_work(self) -> None:
        outside = self.tmp / "secret.txt"
        outside.write_bytes(b"secret")
        for bad in (outside, Path("../secret.txt"), self.work, Path(".")):
            with self.subTest(bad=bad), self.assertRaises(UsageError):
                cs_keep.keep(self.work, [bad], self.dest)

    def test_refuses_symlink_source_or_intermediate_symlink(self) -> None:
        outside = self.tmp / "outside.mp4"
        outside.write_bytes(b"out")
        link_file = self.work / "link.mp4"
        link_file.symlink_to(outside)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(self.work, [link_file], self.dest)

        hop = self.work / "hop"
        hop.symlink_to(self.work / "tape_1")
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(
                self.work, [hop / "run-01" / "clips" / "tape_1_clip01.mp4"], self.dest
            )

    def test_refuses_symlink_inside_source_folder(self) -> None:
        outside = self.tmp / "outside.mp4"
        outside.write_bytes(b"out")
        folder = self.work / "folder_with_link"
        folder.mkdir()
        (folder / "good.mp4").write_bytes(b"ok")
        (folder / "bad.mp4").symlink_to(outside)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(self.work, [folder], self.dest)
        self.assertFalse(self.dest.exists())

        (folder / "bad.mp4").unlink()
        (folder / "sublink").symlink_to(self.tmp)
        with self.assertRaisesRegex(UsageError, "symlink"):
            cs_keep.keep(self.work, [folder], self.dest)

    def test_refuses_empty_source_folder(self) -> None:
        empty = self.work / "empty_dir"
        empty.mkdir()
        with self.assertRaisesRegex(UsageError, "no files"):
            cs_keep.keep(self.work, [empty], self.dest)

    def test_refuses_non_regular_source(self) -> None:
        fake = self.work / "special"
        fake.write_bytes(b"x")
        with (
            mock.patch.object(Path, "is_file", return_value=False),
            self.assertRaisesRegex(UsageError, "regular file"),
        ):
            cs_keep.keep(self.work, [fake], self.dest)

        folder = self.work / "tape_1" / "run-01" / "clips"
        with (
            mock.patch.object(Path, "is_file", return_value=False),
            self.assertRaisesRegex(UsageError, "regular file"),
        ):
            cs_keep.keep(self.work, [folder], self.dest)

    def test_refuses_non_regular_done_marker_before_copying(self) -> None:
        (self.work / cs_scratch.DONE_MARKER).mkdir()
        with self.assertRaises(UsageError):
            cs_keep.keep(self.work, [self.clip1], self.dest)
        self.assertFalse(self.dest.exists())

    def test_mid_copy_race_raises_usage_error_and_does_not_retire(self) -> None:
        with (
            mock.patch.object(
                cs_publish, "publish_file", side_effect=FileExistsError("taken")
            ),
            self.assertRaisesRegex(UsageError, "already exists"),
        ):
            cs_keep.keep(self.work, [self.clip1], self.dest)
        self.assertFalse((self.work / cs_scratch.DONE_MARKER).exists())

    def test_cleans_up_temp_file_on_copy_error(self) -> None:
        with (
            mock.patch.object(shutil, "copyfileobj", side_effect=OSError("boom")),
            self.assertRaises(OSError),
        ):
            cs_keep.keep(self.work, [self.clip1], self.dest)
        self.assertEqual(list(self.dest.rglob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
