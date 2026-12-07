"""Tests for cs_scratch: scratch work-area routing, .scratch-caches, and .scratch-done.

Every fstab is a temporary file beside a temporary home, so no test reads the host
`/etc/fstab` or touches the real home or scratch volume.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_scratch  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import UsageError  # noqa: E402 - same bootstrap


def _fstab_for(mount_point: Path) -> str:
    """One fstab line mounting an APFS volume at `mount_point`."""
    escaped = str(mount_point).replace(" ", "\\040")
    return f"UUID=11111111-2222-3333-4444-555555555555 {escaped} apfs rw,noauto\n"


class WorkDirRoutingTests(unittest.TestCase):
    """Default work routing is inactive here; work_dir_for always returns None."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.scratch = self.home / "workspace_files" / "scratch"
        self.fstab = self.tmp / "fstab"

    def test_work_dir_is_none_for_any_fstab(self) -> None:
        self.fstab.write_text(_fstab_for(self.scratch), encoding="utf-8", newline="\n")
        self.assertIsNone(
            cs_scratch.work_dir_for("family_tapes", self.home, self.fstab)
        )
        self.assertIsNone(cs_scratch.work_dir_for("family_tapes", self.home, None))

    def test_default_work_dir_is_none(self) -> None:
        self.assertIsNone(cs_scratch.default_work_dir("demo"))


class RecordCachesTests(unittest.TestCase):
    """Recording regenerable folders in `<work>/.scratch-caches` atomically."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.tmp / "camsplit-demo"
        self.work.mkdir()

    def test_records_existing_cache_dirs_sorted_and_relative(self) -> None:
        thumbs = self.work / "tape_a" / "run-01" / "thumbs"
        scratch = self.work / "tape_a" / "run-01" / ".scratch"
        thumbs.mkdir(parents=True)
        scratch.mkdir(parents=True)
        written = cs_scratch.record_caches(self.work, [thumbs, scratch, thumbs])
        self.assertEqual(written, self.work / cs_scratch.CACHES_FILE)
        self.assertEqual(
            (self.work / cs_scratch.CACHES_FILE).read_text(encoding="utf-8"),
            "tape_a/run-01/.scratch\ntape_a/run-01/thumbs\n",
        )

    def test_merges_with_existing_entries_preserving_prior_runs(self) -> None:
        caches_file = self.work / cs_scratch.CACHES_FILE
        caches_file.write_text(
            "tape_a/run-01/thumbs\n\n", encoding="utf-8", newline="\n"
        )
        new_cache = self.work / "tape_b" / "run-01" / ".scratch"
        new_cache.mkdir(parents=True)
        cs_scratch.record_caches(self.work, [new_cache])
        self.assertEqual(
            caches_file.read_text(encoding="utf-8"),
            "tape_a/run-01/thumbs\ntape_b/run-01/.scratch\n",
        )

    def test_skips_missing_symlinks_and_outside_paths(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        link = self.work / "tape_a" / "run-01" / "link"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside)
        missing = self.work / "tape_a" / "run-01" / "absent"
        result = cs_scratch.record_caches(
            self.work, [outside, link, missing, self.work]
        )
        self.assertIsNone(result)
        self.assertFalse((self.work / cs_scratch.CACHES_FILE).exists())

    def test_skips_cache_behind_a_symlinked_parent(self) -> None:
        outside = self.tmp / "outside"
        (outside / "thumbs").mkdir(parents=True)
        (self.work / "hop").symlink_to(outside)
        result = cs_scratch.record_caches(self.work, [self.work / "hop" / "thumbs"])
        self.assertIsNone(result)

    def test_refuses_symlink_or_directory_at_caches_file(self) -> None:
        cache = self.work / "tape" / "run-01" / "thumbs"
        cache.mkdir(parents=True)
        victim = self.tmp / "victim"
        victim.write_text("keep", encoding="utf-8", newline="\n")
        (self.work / cs_scratch.CACHES_FILE).symlink_to(victim)
        with self.assertRaises(UsageError):
            cs_scratch.record_caches(self.work, [cache])
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

        (self.work / cs_scratch.CACHES_FILE).unlink()
        (self.work / cs_scratch.CACHES_FILE).mkdir()
        with self.assertRaises(UsageError):
            cs_scratch.record_caches(self.work, [cache])

    def test_cleans_up_temp_file_when_replace_fails(self) -> None:
        cache = self.work / "tape" / "run-01" / "thumbs"
        cache.mkdir(parents=True)
        with (
            mock.patch.object(os, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            cs_scratch.record_caches(self.work, [cache])
        self.assertEqual(list(self.work.glob("*.tmp")), [])


class WriteDoneMarkerTests(unittest.TestCase):
    """Writing `<work>/.scratch-done` atomically and refusing symlinks or folders."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.tmp / "camsplit-demo"
        self.work.mkdir()

    def test_writes_done_marker_with_utc_timestamp_and_reason(self) -> None:
        marker = cs_scratch.write_done_marker(
            self.work, reason="retired by camsplit keep"
        )
        self.assertEqual(marker, self.work / cs_scratch.DONE_MARKER)
        text = marker.read_text(encoding="utf-8")
        self.assertTrue(text.endswith(" retired by camsplit keep\n"), text)
        self.assertIn("T", text)
        self.assertIn("Z ", text)

    def test_refuses_symlink_or_directory_at_done_marker(self) -> None:
        victim = self.tmp / "victim"
        victim.write_text("keep", encoding="utf-8", newline="\n")
        (self.work / cs_scratch.DONE_MARKER).symlink_to(victim)
        with self.assertRaises(UsageError):
            cs_scratch.write_done_marker(self.work, reason="done")
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

        (self.work / cs_scratch.DONE_MARKER).unlink()
        (self.work / cs_scratch.DONE_MARKER).mkdir()
        with self.assertRaises(UsageError):
            cs_scratch.write_done_marker(self.work, reason="done")


if __name__ == "__main__":
    unittest.main()
