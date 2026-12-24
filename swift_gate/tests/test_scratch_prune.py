"""Grouped suite: each scratch dir names its package, and a dead package's dir is pruned.

Task worktrees are throwaway, so the build folder each one leaves under the scratch base
outlives the package it was built for. The package dir records its package's resolved
path in a marker; a run removes a sibling only when that marker is a real file under a
real folder of the user's own, hashes to the folder's own name, and names a path that is
gone. Everything here runs in a private temp dir, never the real scratch base.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import test_cli
from _fixtures import StagedRunner, another_uid, owned_as, write

import swgate_prune
import swgate_scratch
import swgate_stages

MARKER = swgate_prune.MARKER_NAME
TOMB = swgate_prune.TOMBSTONE_PREFIX


@contextlib.contextmanager
def fstat_fails_for(folder: Path) -> Iterator[None]:
    """``fstat`` raises for *folder*'s inode alone, as an I/O error would."""
    real_fstat = os.fstat
    inode = folder.stat().st_ino

    def fake_fstat(descriptor: int) -> os.stat_result:
        status = real_fstat(descriptor)
        if status.st_ino == inode:
            raise OSError(errno.EIO, "I/O error")
        return status

    with mock.patch.object(swgate_prune.os, "fstat", side_effect=fake_fstat):
        yield


def tombstones(base: Path) -> list[str]:
    """The tombstone names left in *base*: siblings renamed aside but not removed."""
    return sorted(p.name for p in base.iterdir() if p.name.startswith(TOMB))


@unittest.skipIf(sys.platform == "win32", "descriptor-relative folders are under test")
class _PruneCase(unittest.TestCase):
    """A private temp dir holding a base, a live package, and helpers to plant siblings."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / "base"
        self.base.mkdir(mode=0o700)
        self.live = self.root / "live"
        self.live.mkdir()

    def sibling(self, package: Path, marker: str | None = None) -> Path:
        """A scratch dir for *package* under the base, marked with *marker* or its path."""
        folder = swgate_stages.scratch_for(package, self.base)
        write(folder / "out" / "build.o", "object")
        write(folder / MARKER, str(package) if marker is None else marker)
        return folder

    def prune(self, keep: str = "") -> int:
        """Prune the base, keeping the dir named *keep*; the count removed."""
        return swgate_prune.prune_dead_scratch(self.base, keep=keep)


class MarkerTests(_PruneCase):
    """prepare_scratch records the package's resolved path in its scratch dir."""

    def prepare(self, package: Path) -> Path:
        """Prepare *package*'s scratch dir with its marker; the dir."""
        scratch, key = swgate_stages.scratch_and_key(package, self.base)
        swgate_stages.prepare_scratch(scratch, self.base, package_key=key)
        return scratch

    def test_a_key_that_does_not_name_the_dir_is_refused(self) -> None:
        # The marker must always hash to its dir's own name, or pruning would skip it.
        scratch = swgate_stages.scratch_for(self.live, self.base)
        with self.assertRaises(ValueError):
            swgate_stages.prepare_scratch(
                scratch, self.base, package_key=str(self.root / "other")
            )

    def test_prepare_writes_the_resolved_package_path(self) -> None:
        (self.root / "via").symlink_to(self.live, target_is_directory=True)
        scratch = self.prepare(self.root / "via")
        self.assertEqual((scratch / MARKER).read_text(encoding="utf-8"), str(self.live))
        self.assertEqual(sorted(p.name for p in scratch.iterdir()), [MARKER])

    def test_a_wrong_marker_is_rewritten(self) -> None:
        scratch = self.sibling(self.live, marker=str(self.root / "other"))
        self.prepare(self.live)
        self.assertEqual((scratch / MARKER).read_text(encoding="utf-8"), str(self.live))

    def test_a_linked_marker_is_replaced_and_its_target_untouched(self) -> None:
        target = write(self.root / "target.txt", "keep me")
        scratch = swgate_stages.scratch_for(self.live, self.base)
        scratch.mkdir(mode=0o700)
        (scratch / MARKER).symlink_to(target)
        self.prepare(self.live)
        self.assertFalse((scratch / MARKER).is_symlink())
        self.assertEqual((scratch / MARKER).read_text(encoding="utf-8"), str(self.live))
        self.assertEqual(target.read_text(encoding="utf-8"), "keep me")

    def test_a_right_marker_is_left_as_is(self) -> None:
        scratch = self.sibling(self.live)
        before = (scratch / MARKER).stat().st_ino
        self.prepare(self.live)
        self.assertEqual((scratch / MARKER).stat().st_ino, before)

    def test_a_marker_that_cannot_be_written_is_skipped_without_leftovers(self) -> None:
        # A folder in the marker's place: the replace fails, and the build goes on.
        scratch = swgate_stages.scratch_for(self.live, self.base)
        (scratch / MARKER / "inner").mkdir(parents=True)
        self.prepare(self.live)
        self.assertTrue((scratch / MARKER).is_dir())
        self.assertEqual(sorted(p.name for p in scratch.iterdir()), [MARKER])

    def test_no_package_writes_no_marker(self) -> None:
        scratch = swgate_stages.scratch_for(self.live, self.base)
        swgate_stages.prepare_scratch(scratch, self.base)
        self.assertEqual(list(scratch.iterdir()), [])


class PruneTests(_PruneCase):
    """Only a marked, owned, real folder whose recorded package is gone is removed."""

    def test_a_dead_sibling_is_pruned(self) -> None:
        dead = self.sibling(self.root / "gone")
        self.assertEqual(self.prune(), 1)
        self.assertFalse(dead.exists())
        self.assertEqual(list(self.base.iterdir()), [])  # no tombstone left behind

    def test_a_marker_with_a_nul_is_kept(self) -> None:
        # Regression: os.lstat raised ValueError on the embedded NUL, a traceback.
        text = str(self.root / "gone") + "\x00tail"
        folder = self.base / swgate_prune.scratch_name(text)
        write(folder / MARKER, text)
        self.assertEqual(self.prune(), 0)
        self.assertTrue(folder.is_dir())

    def test_a_path_the_os_rejects_is_kept(self) -> None:
        dead = self.sibling(self.root / "gone")
        with mock.patch.object(
            swgate_prune.os, "lstat", side_effect=ValueError("embedded null byte")
        ):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_live_sibling_is_kept(self) -> None:
        live = self.sibling(self.live)
        self.assertEqual(self.prune(), 0)
        self.assertTrue((live / MARKER).is_file())

    def test_an_unmarked_sibling_is_kept(self) -> None:
        old = swgate_stages.scratch_for(self.root / "gone", self.base)
        write(old / "out" / "build.o", "object")
        self.assertEqual(self.prune(), 0)
        self.assertTrue(old.is_dir())

    def test_a_linked_sibling_is_kept_and_its_target_untouched(self) -> None:
        # The link carries the dead package's name and points at a dead-marked folder.
        gone = self.root / "gone"
        elsewhere = self.root / "elsewhere"
        write(elsewhere / MARKER, str(gone))
        name = swgate_stages.scratch_for(gone, self.base).name
        (self.base / name).symlink_to(elsewhere, target_is_directory=True)
        self.assertEqual(self.prune(), 0)
        self.assertTrue((self.base / name).is_symlink())
        self.assertTrue((elsewhere / MARKER).is_file())

    def test_a_linked_marker_is_kept(self) -> None:
        gone = self.root / "gone"
        real = write(self.root / "real-marker", str(gone))
        folder = swgate_stages.scratch_for(gone, self.base)
        folder.mkdir()
        (folder / MARKER).symlink_to(real)
        self.assertEqual(self.prune(), 0)
        self.assertTrue(folder.is_dir())

    def test_a_marker_naming_another_folder_is_kept(self) -> None:
        # A planted or stale marker: its path is gone, but hashes to some other name.
        folder = self.sibling(self.live, marker=str(self.root / "gone"))
        self.assertEqual(self.prune(), 0)
        self.assertTrue(folder.is_dir())

    def test_the_current_dir_is_never_pruned(self) -> None:
        # Its package vanished mid-run: the run that is using the dir keeps it.
        current = self.sibling(self.root / "vanished")
        self.assertEqual(self.prune(keep=current.name), 0)
        self.assertTrue(current.is_dir())

    def test_another_users_sibling_is_kept(self) -> None:
        dead = self.sibling(self.root / "gone")
        with mock.patch.object(swgate_prune.os, "getuid", return_value=another_uid()):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_sibling_whose_status_cannot_be_read_is_kept(self) -> None:
        dead = self.sibling(self.root / "gone")
        with fstat_fails_for(dead):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_base_whose_status_cannot_be_read_prunes_nothing(self) -> None:
        dead = self.sibling(self.root / "gone")
        with fstat_fails_for(self.base):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_file_in_the_base_is_kept(self) -> None:
        stray = write(self.base / "stray", str(self.root / "gone"))
        self.assertEqual(self.prune(), 0)
        self.assertTrue(stray.is_file())

    def test_a_marker_that_is_not_a_regular_file_is_kept(self) -> None:
        gone = self.root / "gone"
        folder = swgate_stages.scratch_for(gone, self.base)
        (folder / MARKER).mkdir(parents=True)
        self.assertEqual(self.prune(), 0)
        self.assertTrue(folder.is_dir())

    def test_an_unreadable_marker_is_kept(self) -> None:
        dead = self.sibling(self.root / "gone")
        denied = OSError(errno.EIO, "I/O error")
        with mock.patch.object(swgate_prune.os, "read", side_effect=denied):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_unusable_marker_text_is_kept(self) -> None:
        cases = {
            "relative": "gone",
            "oversized": "/" + "x" * swgate_prune.MARKER_MAX_BYTES,
        }
        for label, text in cases.items():
            with self.subTest(label):
                # Named by the text's own hash, so only the text's shape is refused.
                folder = self.base / swgate_prune.scratch_name(text)
                write(folder / MARKER, text)
                self.assertEqual(self.prune(), 0)
                self.assertTrue(folder.is_dir())

    def test_a_marker_that_is_not_utf8_is_kept(self) -> None:
        folder = self.sibling(self.root / "gone")
        (folder / MARKER).write_bytes(b"/\xff\xfe")
        self.assertEqual(self.prune(), 0)
        self.assertTrue(folder.is_dir())

    def test_a_recorded_path_that_cannot_be_checked_is_kept(self) -> None:
        dead = self.sibling(self.root / "gone")
        denied = PermissionError(errno.EACCES, "Permission denied")
        real_lstat = os.lstat

        def fake_lstat(path: object, **kwargs: object) -> os.stat_result:
            if path == str(self.root / "gone"):
                raise denied
            return real_lstat(path, **kwargs)  # type: ignore[arg-type]  # os.lstat's own

        with mock.patch.object(swgate_prune.os, "lstat", side_effect=fake_lstat):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_removal_error_keeps_the_tombstone_and_goes_on(self) -> None:
        self.sibling(self.root / "gone-a")
        self.sibling(self.root / "gone-b")
        real_rmtree = shutil.rmtree
        calls: list[str] = []

        def flaky(path: str, **kwargs: object) -> None:
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "Permission denied")
            real_rmtree(path, **kwargs)  # type: ignore[call-overload]  # rmtree's own

        flaky.avoids_symlink_attacks = True  # type: ignore[attr-defined]  # as rmtree
        with mock.patch.object(swgate_prune.shutil, "rmtree", flaky):
            self.assertEqual(self.prune(), 1)
        left = [p.name for p in self.base.iterdir()]
        self.assertEqual(left, tombstones(self.base))
        self.assertEqual(len(left), 1)
        # A tombstone has no hash name, so it is never pruned here: the outside sweep's.
        self.assertEqual(self.prune(), 0)
        self.assertEqual(tombstones(self.base), left)

    def test_a_rename_error_skips_that_sibling(self) -> None:
        dead = self.sibling(self.root / "gone")
        denied = PermissionError(errno.EACCES, "Permission denied")
        with mock.patch.object(swgate_prune.os, "rename", side_effect=denied):
            self.assertEqual(self.prune(), 0)
        self.assertTrue((dead / MARKER).is_file())
        self.assertEqual(tombstones(self.base), [])

    def test_a_folder_swapped_in_before_the_rename_is_not_removed(self) -> None:
        # The judged folder moves away and another takes its name: the rename then
        # carries the other folder, whose inode differs, so it is left as a tombstone,
        # never removed and never renamed back over whatever now holds the name.
        dead = self.sibling(self.root / "gone")
        real_rename = os.rename

        def swap_then_rename(src: str, dst: str, **kwargs: object) -> None:
            if dst.startswith(TOMB):
                real_rename(src, "judged-aside", **kwargs)  # type: ignore[arg-type]
                write(dead / "decoy.txt", "keep me")
            real_rename(src, dst, **kwargs)  # type: ignore[arg-type]  # os's own

        with mock.patch.object(swgate_prune.os, "rename", swap_then_rename):
            self.assertEqual(self.prune(), 0)
        self.assertFalse(dead.exists())
        (tomb,) = tombstones(self.base)
        self.assertEqual(
            (self.base / tomb / "decoy.txt").read_text(encoding="utf-8"), "keep me"
        )
        self.assertTrue((self.base / "judged-aside" / MARKER).is_file())

    def test_a_tombstone_that_cannot_be_checked_is_left(self) -> None:
        dead = self.sibling(self.root / "gone")
        real_lstat = os.lstat

        def fake_lstat(path: str, **kwargs: object) -> os.stat_result:
            if path.startswith(TOMB):
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_lstat(path, **kwargs)  # type: ignore[arg-type]  # os.lstat's own

        with mock.patch.object(swgate_prune.os, "lstat", side_effect=fake_lstat):
            self.assertEqual(self.prune(), 0)
        self.assertFalse(dead.exists())
        self.assertEqual(len(tombstones(self.base)), 1)

    def test_no_pruning_without_a_symlink_safe_rmtree(self) -> None:
        dead = self.sibling(self.root / "gone")
        with mock.patch.object(shutil.rmtree, "avoids_symlink_attacks", False):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_missing_or_linked_base_prunes_nothing(self) -> None:
        self.assertEqual(
            swgate_prune.prune_dead_scratch(self.root / "absent", keep=""), 0
        )
        link = self.root / "link"
        link.symlink_to(self.base, target_is_directory=True)
        self.sibling(self.root / "gone")
        self.assertEqual(swgate_prune.prune_dead_scratch(link, keep=""), 0)

    def test_a_base_of_another_user_prunes_nothing(self) -> None:
        dead = self.sibling(self.root / "gone")
        with owned_as(self.base, uid=another_uid()):
            self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())

    def test_a_base_others_may_write_prunes_nothing(self) -> None:
        dead = self.sibling(self.root / "gone")
        self.base.chmod(0o770)
        self.assertEqual(self.prune(), 0)
        self.assertTrue(dead.is_dir())
        self.base.chmod(0o700)
        self.assertEqual(self.prune(), 1)

    def test_an_unlistable_base_prunes_nothing(self) -> None:
        self.sibling(self.root / "gone")
        denied = PermissionError(errno.EACCES, "Permission denied")
        with mock.patch.object(swgate_prune.os, "listdir", side_effect=denied):
            self.assertEqual(self.prune(), 0)

    def test_the_name_matches_scratch_for(self) -> None:
        self.assertEqual(
            swgate_prune.scratch_name(str(self.live)),
            swgate_scratch.scratch_for(self.live, self.base).name,
        )


@unittest.skipIf(sys.platform == "win32", "descriptor-relative folders are under test")
class RunPruneTests(test_cli._CliCase):
    """Through main(): a dead worktree's build folder does not survive the next run."""

    def test_a_dead_worktrees_folder_is_removed_by_a_run(self) -> None:
        # Regression: before the marker and prune, this folder stayed until an outside
        # temp sweep, about 200 MB per throwaway worktree.
        gone = self.root / "old-worktree" / "pkg"
        dead = swgate_stages.scratch_for(gone, self.base)
        write(dead / "out" / "build.o", "object")
        write(dead / MARKER, str(gone))
        # The report's header names the package from ``~``, so the temp tree stands in
        # for the home: with the real home, the last assertion held only on a host whose
        # temp folder sits under it, and failed wherever it does not (Linux's /tmp).
        code, out, _ = self.main([], StagedRunner(), home=self.root)
        self.assertNotEqual(code, 2, out)
        self.assertFalse(dead.exists())
        own = swgate_stages.scratch_for(self.pkg, self.base)
        self.assertEqual((own / MARKER).read_text(encoding="utf-8"), str(self.pkg))
        self.assertNotIn(str(self.root), out)

    def test_a_removal_error_leaves_the_exit_code_alone(self) -> None:
        gone = self.root / "old-worktree" / "pkg"
        dead = swgate_stages.scratch_for(gone, self.base)
        write(dead / MARKER, str(gone))
        expected, _, _ = self.main([], StagedRunner())
        write(dead / MARKER, str(gone))

        def refuse(path: str, **kwargs: object) -> None:
            del path, kwargs  # every removal fails
            raise PermissionError(errno.EACCES, "Permission denied")

        refuse.avoids_symlink_attacks = True  # type: ignore[attr-defined]  # as rmtree
        with mock.patch.object(swgate_prune.shutil, "rmtree", refuse):
            code, out, err = self.main([], StagedRunner())
        self.assertEqual(code, expected)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(len(tombstones(self.base)), 1)

    def test_a_run_resolves_the_package_path_once(self) -> None:
        # The dir name and the marker come from one resolve, so they always agree.
        real_key = swgate_scratch._package_key
        calls: list[Path] = []

        def counted(package: Path) -> str:
            calls.append(package)
            return real_key(package)

        with mock.patch.object(swgate_scratch, "_package_key", counted):
            self.main([], StagedRunner())
        self.assertEqual(calls, [self.pkg])


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
