"""The signing output folder judged as a secure path, and signed at the path it judged.

Invariants verified for the signed-app build:
- The output folder is resolved once to an absolute path before checking or assembling,
  every directory from the root down to it is checked without following symlinks, and both
  assembly and codesign operate on that resolved path.
- A relative output folder is resolved against the process's working directory before
  validation or signing, so both see the same path.
- The output folder itself must be owned by the running user (root-owned output folders
  are rejected), and assembly builds in and returns the resolved folder.

The walk's file-status reader is injected where a test needs a status the suite cannot
make (a folder of another user's, or of root's); everything else is real folders and
links under a temporary root, with every name invented.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import stat
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"
#: The invented bundle's folder name.
_APP = fx.InventedSpec().app_name
#: A folder its user alone may write, others may read.
_OWN_MODE = 0o755
#: A folder its user may read but not write.
_READ_ONLY_MODE = 0o555
#: A folder anyone may write, with and without the sticky bit.
_SHARED_MODE = 0o777
_STICKY_MODE = 0o1777
#: The file-type bits of a symbolic link, for a status the walk must refuse.
_LINK_TYPE = stat.S_IFLNK


def _another_uid() -> int:
    """A user id that is not the running user's; Windows has no POSIX uid to differ."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 1
    return os.getuid() + 1


def _status_as(real: os.stat_result, *, uid: int, mode: int) -> os.stat_result:
    """`real` with its uid and mode replaced; the other fields are kept."""
    fields = list(real[:10])
    fields[stat.ST_UID] = uid
    fields[stat.ST_MODE] = mode
    return os.stat_result(fields)


def _lstat_with(
    target: Path, change: Callable[[os.stat_result], os.stat_result]
) -> Callable[[Path], os.stat_result]:
    """A file-status reader that reports `target` changed by `change`, the rest as found."""

    def lstat(path: Path) -> os.stat_result:
        found = os.lstat(path)
        return change(found) if Path(path) == target else found

    return lstat


class SignableCase(unittest.TestCase):
    """A kit, and an output folder of the running user's, mode 0755, with a bundle."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=fx.InventedSpec().executable
        )
        self.root = self.kit.home.parent
        self.out_dir = self.root / "out"
        self.out_dir.mkdir(mode=_OWN_MODE)
        self.out_dir.chmod(_OWN_MODE)
        (self.out_dir / _APP).mkdir()

    def signed_paths(self) -> list[str]:
        """The bundle path each codesign call was handed, in call order."""
        return [call[-1] for call in self.kit.tools.calls if call[0] == "codesign"]

    def refused(self, folder: Path, **kwargs: Callable[[Path], os.stat_result]) -> str:
        """The Refused message require_signable_folder gives for `folder`."""
        with self.assertRaises(app_bundle.Refused) as caught:
            app_bundle.require_signable_folder(folder, self.kit.home, **kwargs)
        return str(caught.exception)


class LinkedFolderTest(SignableCase):
    """M1: a link is resolved once, and codesign is handed the folder it led to."""

    def test_a_linked_output_folder_is_signed_at_its_target(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.out_dir)
        app_bundle.sign_bundle(self.kit.host, link / _APP, fx.FAKE_IDENTITY)
        self.assertEqual(self.signed_paths(), [str(self.out_dir / _APP)] * 2)

    def test_a_linked_ancestor_is_resolved_too(self) -> None:
        link = self.root / "above"
        link.symlink_to(self.root)
        app_bundle.sign_bundle(self.kit.host, link / "out" / _APP, fx.FAKE_IDENTITY)
        self.assertEqual(self.signed_paths(), [str(self.out_dir / _APP)] * 2)

    def test_a_link_swapped_after_the_check_does_not_redirect_codesign(self) -> None:
        # The attack: another user owns the link and points it at a folder of their
        # own, holding a same-named bundle, after the check passes.
        link = self.root / "link"
        link.symlink_to(self.out_dir)
        planted = self.root / "planted"
        (planted / _APP).mkdir(parents=True)
        real_run = self.kit.tools.run

        def swap_then_run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if link.is_symlink() and os.readlink(link) != str(planted):
                link.unlink()
                link.symlink_to(planted)
            return real_run(argv, cwd=cwd, timeout=timeout)

        host = dataclasses.replace(self.kit.host, run=swap_then_run)
        app_bundle.sign_bundle(host, link / _APP, fx.FAKE_IDENTITY)
        self.assertEqual(self.signed_paths(), [str(self.out_dir / _APP)] * 2)

    def test_the_folder_judged_is_returned_resolved(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.out_dir)
        self.assertEqual(
            app_bundle.require_signable_folder(link, self.kit.home), self.out_dir
        )

    def test_a_link_loop_is_refused_as_unchecked(self) -> None:
        loop = self.root / "loop"
        loop.symlink_to(loop)
        self.assertIn("could not check the output folder", self.refused(loop))

    def test_a_missing_output_folder_is_refused_as_unchecked(self) -> None:
        self.assertIn(
            "could not check the output folder", self.refused(self.root / "absent")
        )


class AncestorTest(SignableCase):
    """M1: every folder from the root down is judged, not just the output folder."""

    @unittest.skipIf(
        sys.platform == "win32", "POSIX directory modes do not exist on Windows"
    )
    def test_an_ancestor_others_may_write_is_refused(self) -> None:
        shared = self.root / "shared"
        inner = shared / "out"
        inner.mkdir(parents=True)
        inner.chmod(_OWN_MODE)
        shared.chmod(_SHARED_MODE)
        self.addCleanup(shared.chmod, _OWN_MODE)
        text = self.refused(inner)
        self.assertIn("above the output folder", text)
        self.assertIn(f"mode {_SHARED_MODE:04o}", text)

    def test_a_sticky_ancestor_holding_the_user_s_folder_is_accepted(self) -> None:
        # /tmp's case: anyone may write it, but none may move another's entry.
        shared = self.root / "sticky"
        inner = shared / "out"
        inner.mkdir(parents=True)
        inner.chmod(_OWN_MODE)
        shared.chmod(_STICKY_MODE)
        self.addCleanup(shared.chmod, _OWN_MODE)
        self.assertEqual(
            app_bundle.require_signable_folder(inner, self.kit.home), inner
        )

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_a_sticky_ancestor_holding_another_user_s_folder_is_refused(self) -> None:
        sticky = self.root / "sticky"
        inner = sticky / "theirs" / "out"
        inner.mkdir(parents=True)
        inner.chmod(_OWN_MODE)
        sticky.chmod(_STICKY_MODE)
        self.addCleanup(sticky.chmod, _OWN_MODE)
        theirs = sticky / "theirs"
        lstat = _lstat_with(
            theirs,
            lambda found: _status_as(found, uid=_another_uid(), mode=found.st_mode),
        )
        text = self.refused(inner, lstat=lstat)
        self.assertIn("belongs to another user", text)
        self.assertIn("above the output folder", text)

    def test_an_ancestor_of_root_s_is_accepted(self) -> None:
        lstat = _lstat_with(
            self.root, lambda found: _status_as(found, uid=0, mode=found.st_mode)
        )
        self.assertEqual(
            app_bundle.require_signable_folder(
                self.out_dir, self.kit.home, lstat=lstat
            ),
            self.out_dir,
        )

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_an_output_folder_of_root_s_is_refused(self) -> None:
        # Root may own a folder above it, but the output folder itself must be yours.
        lstat = _lstat_with(
            self.out_dir, lambda found: _status_as(found, uid=0, mode=found.st_mode)
        )
        text = self.refused(self.out_dir, lstat=lstat)
        self.assertIn("belongs to another user", text)
        self.assertNotIn("above the output folder", text)

    def test_an_ancestor_found_to_be_a_link_is_refused(self) -> None:
        # Swapped in after the resolve: the walk never follows it.
        lstat = _lstat_with(
            self.root,
            lambda found: _status_as(found, uid=found.st_uid, mode=_LINK_TYPE | 0o755),
        )
        self.assertIn("is not a folder", self.refused(self.out_dir, lstat=lstat))

    def test_an_ancestor_that_cannot_be_checked_is_refused(self) -> None:
        def lstat(path: Path) -> os.stat_result:
            if Path(path) == self.root:
                raise PermissionError(path)
            return os.lstat(path)

        self.assertIn(
            "could not check the output folder", self.refused(self.out_dir, lstat=lstat)
        )


class AssembledWhereSignedTest(SignableCase):
    """assemble builds in the resolved, absolute folder that signing will judge."""

    def built(self) -> Path:
        """An invented executable to assemble, outside the output folder."""
        built = self.root / "built"
        built.write_bytes(fx.BUILT_BYTES)
        return built

    def assemble_into(self, out_dir: Path) -> Path:
        """The bundle assemble returns for `out_dir`, under the invented bundle layout."""
        return app_bundle.assemble(fx.InventedSpec(), out_dir, self.built(), b"")

    def test_a_linked_output_folder_is_assembled_at_its_target(self) -> None:
        target = self.root / "target"
        target.mkdir()
        link = self.root / "link"
        link.symlink_to(target)
        self.assertEqual(self.assemble_into(link), target / _APP)

    def test_a_relative_output_folder_is_made_absolute(self) -> None:
        (self.root / "rel").mkdir()
        with contextlib.chdir(self.root):
            bundle = self.assemble_into(Path("rel"))
        self.assertEqual(bundle, self.root / "rel" / _APP)

    def test_an_output_folder_not_yet_made_is_made_where_resolved(self) -> None:
        (self.root / "target").mkdir()
        link = self.root / "link"
        link.symlink_to(self.root / "target")
        self.assertEqual(
            self.assemble_into(link / "fresh"), self.root / "target" / "fresh" / _APP
        )

    def test_an_output_folder_in_a_link_loop_fails(self) -> None:
        loop = self.root / "loop"
        loop.symlink_to(loop)
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            self.assemble_into(loop)
        self.assertIn("could not resolve the output folder", str(caught.exception))

    def test_an_output_folder_that_is_a_file_fails(self) -> None:
        (self.root / "file").write_text("not a folder", encoding="utf-8", newline="\n")
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            self.assemble_into(self.root / "file")
        self.assertIn("could not resolve the output folder", str(caught.exception))

    def test_a_bundle_that_cannot_be_written_fails(self) -> None:
        (self.out_dir / _APP).rmdir()
        if sys.platform == "win32":
            # Windows ignores POSIX 0555 directory bits for the file's uid; inject the OSError.
            with (
                mock.patch.object(
                    app_bundle.shutil, "copy2", side_effect=PermissionError("denied")
                ),
                self.assertRaises(app_bundle.BuildFailed) as caught,
            ):
                self.assemble_into(self.out_dir)
        else:
            self.out_dir.chmod(_READ_ONLY_MODE)
            self.addCleanup(self.out_dir.chmod, _OWN_MODE)
            with self.assertRaises(app_bundle.BuildFailed) as caught:
                self.assemble_into(self.out_dir)
        self.assertIn("could not assemble", str(caught.exception))


class RelativeFolderTest(SignableCase):
    """L1: a relative bundle path is made absolute before it is judged or signed."""

    def test_a_relative_bundle_is_signed_where_it_was_judged(self) -> None:
        # The tools run from the entry script's folder, not this working folder.
        with contextlib.chdir(self.root):
            app_bundle.sign_bundle(self.kit.host, Path("out") / _APP, fx.FAKE_IDENTITY)
        self.assertEqual(self.signed_paths(), [str(self.out_dir / _APP)] * 2)

    def test_relative_entitlements_are_made_absolute(self) -> None:
        (self.root / "grants.plist").write_bytes(b"")
        with contextlib.chdir(self.root):
            app_bundle.sign_bundle(
                self.kit.host,
                self.out_dir / _APP,
                fx.FAKE_IDENTITY,
                entitlements=Path("grants.plist"),
            )
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        granted = sign[sign.index("--entitlements") + 1]
        self.assertEqual(granted, str(self.root / "grants.plist"))

    def test_the_working_folder_is_not_the_entry_script_s(self) -> None:
        # Guards the two tests above: they prove nothing if the folders coincide.
        self.assertNotEqual(self.root, self.kit.host.script.parent)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
