"""Grouped suite: the scratch base's parent is trusted, and the package folder is judged.

A base whose parent another user owns, or may rename entries in, can be swapped for that
user's own folder between the check and the build, so both the default and a given base
refuse such a parent, and every folder above it is held to the same rule, read without
following a link. A link loop is a scratch refusal, never a traceback. The package's own
folder under the base is created and opened through the judged base's descriptor, never
by path, and without following a link: a link or another user's folder planted there
while the base was open is refused.

No test reaches a real shared folder: another user, or root, is stood in for by a
patched user id or a patched ``fstat`` or ``lstat`` uid on a folder under a private
temp dir.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _fixtures import another_uid, lstat_as, owned_as, write

import swgate_scratch
import swgate_stages

_OPEN_MODE = 0o777
_STICKY_OPEN_MODE = 0o1777
_SHARED_READ_MODE = 0o755
_ROOT_UID = 0
_GROUP_OPEN_MODE = 0o775


@unittest.skipIf(sys.platform == "win32", "a POSIX mode and uid are under test")
class _TrustCase(unittest.TestCase):
    """A private temp dir holding a parent folder, the base in it, and a package path."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.parent = self.root / "parent"
        self.parent.mkdir()
        self.base = self.parent / "swift_gate"
        self.scratch = swgate_stages.scratch_for(self.root / "pkg", self.base)

    def refused(self, *, given: bool) -> str:
        """Prepare the scratch dir, which must refuse as ``secure``; its OS reason."""
        with self.assertRaises(swgate_stages.ScratchError) as caught:
            swgate_stages.prepare_scratch(self.scratch, self.base, given=given)
        self.assertEqual(caught.exception.action, "secure")
        return str(caught.exception.error)


class ParentTests(_TrustCase):
    """L2: the base's parent must be the user's or root's, and closed unless sticky."""

    def test_a_parent_of_another_user_is_refused_before_the_base_is_made(self) -> None:
        for given in (True, False):
            with (
                self.subTest(given=given),
                mock.patch.object(
                    swgate_scratch.os, "getuid", return_value=another_uid()
                ),
            ):
                reason = self.refused(given=given)
                self.assertIn("parent folder belongs to another user", reason)
                self.assertFalse(self.base.exists())

    def test_a_sticky_parent_of_another_user_is_refused(self) -> None:
        # Another user's own 1777 folder: the sticky bit lets its owning user still rename
        # any entry in it, so only the user's or root's sticky folder is trusted.
        self.parent.chmod(_STICKY_OPEN_MODE)
        with owned_as(self.parent, uid=another_uid()):
            self.assertIn("another user", self.refused(given=True))

    def test_a_shared_writable_parent_is_refused_for_the_default_base(self) -> None:
        self.parent.chmod(_OPEN_MODE)
        reason = self.refused(given=False)
        self.assertIn(f"parent folder's mode {_OPEN_MODE:04o}", reason)
        self.assertFalse(self.base.exists())

    def test_a_root_owned_parent_is_trusted(self) -> None:
        # The shared /tmp: root's, sticky and open to all.
        self.parent.chmod(_STICKY_OPEN_MODE)
        for given in (True, False):
            with self.subTest(given=given), owned_as(self.parent, uid=_ROOT_UID):
                swgate_stages.prepare_scratch(self.scratch, self.base, given=given)
                self.assertTrue(self.scratch.is_dir())

    def test_a_root_owned_shared_writable_parent_is_refused(self) -> None:
        with owned_as(self.parent, uid=_ROOT_UID, mode=stat.S_IFDIR | _OPEN_MODE):
            self.assertIn("parent folder's mode", self.refused(given=False))

    def test_a_base_of_another_user_under_a_trusted_parent_is_refused(self) -> None:
        self.base.mkdir()
        for given in (True, False):
            with self.subTest(given=given), owned_as(self.base, uid=another_uid()):
                self.assertIn("it belongs to another user", self.refused(given=given))
                self.assertFalse(self.scratch.exists())


class HeldBaseTests(_TrustCase):
    """L2: the package folder is made in the base that was judged, not the path's."""

    def test_the_package_folder_is_made_in_the_judged_base(self) -> None:
        # The held descriptor ties the judging to the making: a folder put at the base's
        # path after its check gets nothing, and the package folder lands in the base
        # that was judged. That the path stays the judged base for the build afterward
        # is the parent rule's guarantee (ParentTests), not this descriptor's.
        moved = self.parent / "judged"
        real_require_own: Callable[[os.stat_result], None] = swgate_scratch._require_own
        swapped: list[bool] = []

        def swap_then_check(status: os.stat_result) -> None:
            real_require_own(status)
            if not swapped:
                swapped.append(True)
                self.base.rename(moved)
                self.base.mkdir()

        with mock.patch.object(
            swgate_scratch, "_require_own", side_effect=swap_then_check
        ):
            swgate_stages.prepare_scratch(self.scratch, self.base, given=True)
        self.assertTrue((moved / self.scratch.name).is_dir())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_an_entry_that_cannot_be_read_is_not_a_link(self) -> None:
        # Only names a failure already raised, so an unreadable entry reads as no link.
        descriptor = os.open(self.parent, os.O_RDONLY)
        self.addCleanup(os.close, descriptor)
        self.assertFalse(swgate_scratch._is_link_at(descriptor, "absent"))

    def test_a_scratch_dir_outside_the_base_is_a_value_error(self) -> None:
        with self.assertRaises(ValueError):
            swgate_stages.prepare_scratch(self.root / "elsewhere" / "x", self.base)


class PackageFolderTests(_TrustCase):
    """L3: the predictable ``<hash>`` folder planted while the base was open is refused."""

    def setUp(self) -> None:
        super().setUp()
        self.base.mkdir(mode=swgate_scratch.PRIVATE_MODE)

    def test_a_link_at_the_package_folder_is_refused_and_not_followed(self) -> None:
        target = self.root / "planted"
        target.mkdir()
        self.scratch.symlink_to(target, target_is_directory=True)
        for given in (True, False):
            with self.subTest(given=given):
                self.refused(given=given)
        self.assertTrue(self.scratch.is_symlink())
        self.assertEqual(list(target.iterdir()), [])

    def test_a_package_folder_of_another_user_is_refused(self) -> None:
        self.scratch.mkdir()
        with owned_as(self.scratch, uid=another_uid()):
            self.assertIn("another user", self.refused(given=True))

    def test_a_shared_writable_package_folder_is_refused_unchanged(self) -> None:
        self.scratch.mkdir()
        self.scratch.chmod(_OPEN_MODE)
        self.assertIn("package's scratch folder", self.refused(given=True))
        self.assertEqual(stat.S_IMODE(self.scratch.stat().st_mode), _OPEN_MODE)

    def test_an_existing_own_package_folder_is_reused(self) -> None:
        self.scratch.mkdir(mode=_SHARED_READ_MODE)
        marker = write(self.scratch / "kept", "")
        swgate_stages.prepare_scratch(self.scratch, self.base, given=True)
        self.assertTrue(marker.is_file())

    def test_a_new_package_folder_is_made_0700(self) -> None:
        swgate_stages.prepare_scratch(self.scratch, self.base, given=True)
        self.assertEqual(
            stat.S_IMODE(self.scratch.stat().st_mode), swgate_scratch.PRIVATE_MODE
        )


class AncestorTests(_TrustCase):
    """N1: every folder above the base's parent is a real folder, the user's or root's."""

    def setUp(self) -> None:
        super().setUp()
        self.grandparent = self.root

    def refused_above(self, **fields: int) -> str:
        """Both bases refuse when the grandparent reads with *fields*; the last reason."""
        reason = ""
        for given in (True, False):
            with self.subTest(given=given), lstat_as(self.grandparent, **fields):
                reason = self.refused(given=given)
                self.assertIn("a folder above its parent", reason)
                self.assertFalse(self.base.exists())
        return reason

    def test_a_grandparent_of_another_user_is_refused(self) -> None:
        reason = self.refused_above(uid=another_uid())
        self.assertIn("belongs to another user", reason)

    def test_a_group_writable_grandparent_without_the_sticky_bit_is_refused(
        self,
    ) -> None:
        reason = self.refused_above(mode=stat.S_IFDIR | _GROUP_OPEN_MODE)
        self.assertIn(f"mode {_GROUP_OPEN_MODE:04o}", reason)

    def test_a_link_at_an_ancestor_is_refused(self) -> None:
        reason = self.refused_above(mode=stat.S_IFLNK | _SHARED_READ_MODE)
        self.assertIn("not a folder", reason)

    def test_a_root_owned_sticky_grandparent_is_trusted(self) -> None:
        # The shared /private/tmp: root's, sticky and open to all.
        fields = {"uid": _ROOT_UID, "mode": stat.S_IFDIR | _STICKY_OPEN_MODE}
        for given in (True, False):
            with self.subTest(given=given), lstat_as(self.grandparent, **fields):
                swgate_stages.prepare_scratch(self.scratch, self.base, given=given)
                self.assertTrue(self.scratch.is_dir())

    def test_an_ancestor_that_cannot_be_read_is_refused(self) -> None:
        real_lstat = os.lstat

        def unreadable(path: object, **kwargs: object) -> os.stat_result:
            if path == self.grandparent:
                raise PermissionError(errno.EACCES, "denied")
            return real_lstat(path, **kwargs)  # type: ignore[arg-type]  # os.lstat's

        with mock.patch.object(swgate_scratch.os, "lstat", side_effect=unreadable):
            self.assertIn("denied", self.refused(given=True))

    def test_the_walk_spans_the_root_down_to_the_grandparent(self) -> None:
        levels = swgate_scratch._levels_above_parent(self.base)
        self.assertEqual(levels[0], Path(self.base.anchor))
        self.assertEqual(levels[-1], self.grandparent)


class LinkLoopTests(_TrustCase):
    """N2: a link loop is a refusal or a kept path, never a ``RuntimeError`` traceback."""

    def test_a_loop_in_the_package_path_is_a_scratch_error(self) -> None:
        loop = RuntimeError("Symlink loop")
        with (
            mock.patch.object(Path, "resolve", side_effect=loop),
            self.assertRaises(swgate_stages.ScratchError) as caught,
        ):
            swgate_stages.scratch_for(self.root / "pkg", self.base)
        self.assertEqual(caught.exception.action, "create")

    def test_an_os_error_resolving_the_package_path_is_a_scratch_error(self) -> None:
        failure = OSError(errno.ELOOP, "Too many levels of symbolic links")
        with (
            mock.patch.object(Path, "resolve", side_effect=failure),
            self.assertRaises(swgate_stages.ScratchError) as caught,
        ):
            swgate_stages.scratch_for(self.root / "pkg", self.base)
        self.assertIs(caught.exception.error, failure)

    def test_a_loop_above_the_base_keeps_the_path_as_given(self) -> None:
        # As Python 3.13's non-strict resolve does: the build then refuses the loop.
        for failure in (RuntimeError("Symlink loop"), OSError(errno.ELOOP, "loop")):
            with (
                self.subTest(failure=type(failure).__name__),
                mock.patch.object(Path, "resolve", side_effect=failure),
            ):
                self.assertEqual(swgate_stages.canonical_base(self.base), self.base)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
