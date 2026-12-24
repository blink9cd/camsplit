"""mk_bundle's output folder: a signed build's folder made private, judged, and kept.

With an identity, `build_bundle` makes a missing output folder 0700 and refuses a folder
that is not a secure path before anything compiles, then assembles and signs in the
resolved folder that check judged, so a link swapped later leads nowhere. A relative
folder is made absolute against the working folder first. Every tool is a fake from
`_mk_fixtures`, and every folder is under a temporary root.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import importlib.util
import os
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_signable  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The bundle folder's name.
_APP = "Example.app"
#: Why bundle-build tests skip on Windows.
_POSIX_BUILD = "building a macOS .app bundle requires POSIX private folders"


class FolderCase(unittest.TestCase):
    """A fresh kit per test, and an output folder under its root."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()

    def build(self, *, sign: bool = False) -> int:
        """Run the build command against the kit."""
        return mk_bundle.run_build(
            self.kit.host, self.kit.layout, self.kit.package, self.out_dir, sign=sign
        )

    def signed_paths(self) -> list[str]:
        """The bundle path each codesign call was handed, in call order."""
        return [call[-1] for call in self.kit.tools.calls if call[0] == "codesign"]


@unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
class SignableFolderTest(FolderCase):
    """With --sign, an output folder unsafe to sign in is refused before anything runs."""

    def assert_nothing_left(self) -> None:
        """No tool ran, no scratch folder was made, and the output folder holds nothing."""
        self.assertEqual(self.kit.log, [])
        scratch = mk_bundle.scratch_path(
            self.kit.host, self.kit.layout, self.kit.package
        )
        self.assertFalse(scratch.parent.exists())
        if self.out_dir.exists():
            self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_a_folder_others_may_write_is_refused_before_building(self) -> None:
        self.kit.write_identity()
        self.out_dir.chmod(0o775)
        with self.assertRaisesRegex(mk_bundle.Refused, "lets group or others write"):
            self.build(sign=True)
        self.assert_nothing_left()

    def test_a_folder_of_another_user_is_refused_before_building(self) -> None:
        # The suite cannot chown, so the running user is made someone else instead.
        self.kit.write_identity()
        other = self.out_dir.stat().st_uid + 1
        with (
            mock.patch.object(app_signable, "_running_uid", return_value=other),
            self.assertRaisesRegex(mk_bundle.Refused, "belongs to another user"),
        ):
            self.build(sign=True)
        self.assert_nothing_left()

    def test_a_missing_folder_is_made_private_and_the_build_goes_ahead(self) -> None:
        # Its missing parents are made as assemble makes them; the folder itself is 0700.
        self.kit.write_identity()
        self.out_dir.rmdir()
        self.out_dir = self.out_dir / "nested" / "out"
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(stat.S_IMODE(self.out_dir.stat().st_mode), 0o700)
        self.assertTrue((self.out_dir / _APP).is_dir())
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])

    def test_a_folder_that_cannot_be_made_is_a_build_failure(self) -> None:
        self.kit.write_identity()
        (self.out_dir / "file").write_bytes(b"")
        self.out_dir = self.out_dir / "file" / "out"
        with self.assertRaisesRegex(mk_bundle.BuildFailed, "could not make"):
            self.build(sign=True)
        self.assertEqual(self.kit.log, [])

    def test_an_existing_folder_keeps_its_mode(self) -> None:
        self.kit.write_identity()
        self.out_dir.chmod(0o755)
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(stat.S_IMODE(self.out_dir.stat().st_mode), 0o755)

    def test_an_unsigned_build_does_not_judge_the_folder(self) -> None:
        self.out_dir.chmod(0o775)
        self.assertEqual(self.build(), 0)
        self.assertEqual(self.kit.log, ["build"])


class ResolvedFolderTest(FolderCase):
    """The output folder is made absolute, resolved once, and kept.

    The bundle is assembled and signed in the folder the check judged, so a link swapped
    after it leads nowhere; a relative folder is made absolute against the working
    folder, not judged in one folder and signed from another; a folder made here is
    chmodded through a descriptor that never follows a link swapped in.
    """

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_a_link_swapped_during_the_build_does_not_move_the_bundle(self) -> None:
        self.kit.write_identity()
        link = self.out_dir.parent / "link"
        link.symlink_to(self.out_dir)
        planted = self.out_dir.parent / "planted"
        planted.mkdir()
        real_run = self.kit.tools.run

        def swap_on_build(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            # The swap lands after the folder check and before assembly.
            if argv[0] == "swift" and link.is_symlink():
                link.unlink()
                link.symlink_to(planted)
            return real_run(argv, cwd=cwd, timeout=timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=swap_on_build)
        self.out_dir = link
        self.assertEqual(self.build(sign=True), 0)
        built = self.out_dir.parent / "out" / _APP
        self.assertTrue(built.is_dir())
        self.assertEqual(list(planted.iterdir()), [])
        self.assertEqual(self.signed_paths(), [str(built)] * 2)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_a_relative_out_is_built_and_signed_in_the_working_folder(self) -> None:
        built = self.out_dir / _APP
        with contextlib.chdir(self.out_dir.parent):
            bundle = mk_bundle.build_bundle(
                self.kit.host,
                self.kit.layout,
                self.kit.package,
                Path("out"),
                fx.FAKE_IDENTITY,
            )
        self.assertEqual(bundle, built)
        self.assertEqual(self.signed_paths(), [str(built)] * 2)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_a_relative_out_unsigned_is_reported_absolute(self) -> None:
        with contextlib.chdir(self.out_dir.parent):
            bundle = mk_bundle.build_bundle(
                self.kit.host, self.kit.layout, self.kit.package, Path("out"), None
            )
        self.assertEqual(bundle, self.out_dir / _APP)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_a_link_swapped_in_after_the_mkdir_is_never_chmodded(self) -> None:
        self.kit.write_identity()
        victim = self.out_dir.parent / "victim"
        victim.mkdir()
        victim.chmod(0o755)
        self.out_dir.rmdir()
        made = self.out_dir
        real_mkdir = Path.mkdir

        def mkdir_then_swap(
            path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
        ) -> None:
            real_mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)
            if path == made:
                os.rmdir(path)
                os.symlink(victim, path)

        with (
            mock.patch.object(Path, "mkdir", mkdir_then_swap),
            self.assertRaisesRegex(mk_bundle.BuildFailed, "could not make"),
        ):
            self.build(sign=True)
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o755)
        self.assertEqual(self.kit.log, [])

    def test_mk_bundle_imports_cleanly_on_win32(self) -> None:
        probe = "_mk_bundle_win32_probe"
        spec = importlib.util.spec_from_file_location(probe, Path(mk_bundle.__file__))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[probe] = module
        try:
            with mock.patch.object(sys, "platform", "win32"):
                spec.loader.exec_module(module)
        finally:
            sys.modules.pop(probe, None)
        self.assertTrue(hasattr(module, "BundleOptions"))

    def test_win32_make_missing_out_dir_raises_enosys(self) -> None:
        with (
            mock.patch.object(mk_bundle.sys, "platform", "win32"),
            self.assertRaises(OSError) as caught,
        ):
            mk_bundle._make_missing_out_dir(self.out_dir / "missing")
        self.assertEqual(caught.exception.errno, errno.ENOSYS)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
