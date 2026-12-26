"""dk_app_scratch: the build's private temporary folder, and the old cache's removal.

The install tests drive ``install_app`` through signed_app's scripted host
(``_dk_app_fixtures``), with a temporary folder of their own as the build's temporary
root, so nothing is built, signed or registered, and nothing is written outside the
temporary folders.
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, make_app_kit  # noqa: E402
import dk_app_install  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_app_layout  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_app_scratch  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
from app_bundle import BuildFailed  # noqa: E402

#: The line install prints when it removes the old cache.
_REMOVED_LINE = "removed the old build cache in the state folder"


def _temporary_folder(test: unittest.TestCase) -> Path:
    """A fresh temporary folder, removed when *test* ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name).resolve()


class ScratchInstallCase(unittest.TestCase):
    """A scripted host with the sample tool, and a temporary root for the build."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        self.temp_root = _temporary_folder(self)

    def install(self) -> Path:
        """Install the sample's app, its build under the temporary root."""
        return dk_app_install.install_app(
            self.kit.manifest,
            self.kit.entry,
            {"": sys.executable},
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
            temp_root=self.temp_root,
        )

    def scratch_paths(self) -> list[Path]:
        """Every ``--scratch-path`` the scripted host's swift was given."""
        return [
            Path(call[call.index("--scratch-path") + 1])
            for call in self.kit.base.tools.calls
            if call[0] == "swift"
        ]

    def old_cache(self) -> Path:
        """Where earlier installs kept the build cache, in the state folder."""
        return self.kit.state / dk_app_scratch.SCRATCH_DIRNAME


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class BuildScratchTest(ScratchInstallCase):
    """The build runs in a private folder under the temporary root, gone afterward."""

    def test_build_scratch_is_outside_the_state_folder(self) -> None:
        self.install()
        paths = self.scratch_paths()
        self.assertTrue(paths)
        for path in paths:
            self.assertIn(self.temp_root, path.parents)
            self.assertNotIn(self.kit.state, path.parents)

    def test_the_scratch_folder_is_named_for_the_bundle(self) -> None:
        self.install()
        bundle_id = dk_app_layout.layout_for(self.kit.manifest).bundle_id
        (path, *_) = self.scratch_paths()
        self.assertTrue(path.name.startswith(f"{bundle_id}-build-"))

    def test_build_scratch_is_removed_after_install(self) -> None:
        self.install()
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_build_scratch_is_removed_when_the_build_fails(self) -> None:
        self.kit.base.tools.build_rc = 1
        with self.assertRaises(BuildFailed):
            self.install()
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_no_cache_is_left_in_the_state_folder(self) -> None:
        self.install()
        self.assertFalse(os.path.lexists(self.old_cache()))


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class OldCacheInstallTest(ScratchInstallCase):
    """Install removes the cache earlier installs kept in the state folder."""

    def test_the_old_state_scratch_folder_is_removed(self) -> None:
        (self.old_cache()).mkdir(parents=True)
        (self.old_cache() / "x").write_text("cache", encoding="utf-8", newline="\n")
        self.install()
        self.assertFalse(os.path.lexists(self.old_cache()))
        self.assertIn(_REMOVED_LINE, self.kit.output())

    def test_an_old_state_scratch_link_is_unlinked_only(self) -> None:
        target = _temporary_folder(self) / "elsewhere"
        target.mkdir()
        (target / "x").write_text("kept", encoding="utf-8", newline="\n")
        self.kit.state.mkdir(parents=True)
        self.old_cache().symlink_to(target)
        self.install()
        self.assertFalse(os.path.lexists(self.old_cache()))
        self.assertEqual((target / "x").read_text(encoding="utf-8"), "kept")

    def test_nothing_is_printed_without_an_old_cache(self) -> None:
        self.install()
        self.assertNotIn(_REMOVED_LINE, self.kit.output())


class RemoveOldCacheTest(unittest.TestCase):
    """remove_old_cache on its own: absent, a file, and a folder that will not go."""

    def setUp(self) -> None:
        self.state = _temporary_folder(self)
        self.cache = self.state / dk_app_scratch.SCRATCH_DIRNAME
        self.err = io.StringIO()

    def test_absent_is_nothing_to_do(self) -> None:
        self.assertFalse(dk_app_scratch.remove_old_cache(self.state, self.err))
        self.assertEqual(self.err.getvalue(), "")

    def test_a_plain_file_is_left_alone(self) -> None:
        self.cache.write_text("not a cache", encoding="utf-8", newline="\n")
        self.assertFalse(dk_app_scratch.remove_old_cache(self.state, self.err))
        self.assertTrue(self.cache.is_file())

    def test_a_folder_is_removed_and_reported(self) -> None:
        (self.cache / "deep").mkdir(parents=True)
        self.assertTrue(dk_app_scratch.remove_old_cache(self.state, self.err))
        self.assertFalse(os.path.lexists(self.cache))
        self.assertIn(_REMOVED_LINE, self.err.getvalue())

    def test_a_link_is_unlinked_without_following(self) -> None:
        target = _temporary_folder(self)
        (target / "keep").write_text("x", encoding="utf-8", newline="\n")
        os.symlink(target, self.cache, target_is_directory=True)
        self.assertTrue(dk_app_scratch.remove_old_cache(self.state, self.err))
        self.assertFalse(os.path.lexists(self.cache))
        self.assertTrue((target / "keep").is_file())

    def test_a_folder_that_will_not_go_is_a_warning(self) -> None:
        self.cache.mkdir()
        failing = mock.patch.object(shutil, "rmtree", side_effect=PermissionError)
        with failing:
            removed = dk_app_scratch.remove_old_cache(self.state, self.err)
        self.assertFalse(removed)
        self.assertIn(
            "WARNING: could not remove the old build cache", self.err.getvalue()
        )
        self.assertIn("PermissionError", self.err.getvalue())


class BuildScratchFolderTest(unittest.TestCase):
    """build_scratch on its own: private while open, removed on exit."""

    def setUp(self) -> None:
        self.root = _temporary_folder(self)
        self.err = io.StringIO()

    @unittest.skipIf(
        sys.platform == "win32", "POSIX mode bits are not meaningful on NTFS"
    )
    def test_it_is_private_while_open(self) -> None:
        with dk_app_scratch.build_scratch(
            "local.invented", self.root, err=self.err
        ) as s:
            self.assertEqual(os.stat(s).st_mode & 0o777, 0o700)
            self.assertEqual(s.parent, self.root)
        self.assertFalse(s.exists())

    def test_it_is_removed_when_the_body_raises(self) -> None:
        with self.assertRaises(RuntimeError):
            with dk_app_scratch.build_scratch(
                "local.invented", self.root, err=self.err
            ):
                raise RuntimeError("invented")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_folder_that_will_not_go_is_a_warning(self) -> None:
        failing = mock.patch.object(shutil, "rmtree", side_effect=PermissionError)
        with dk_app_scratch.build_scratch("local.invented", self.root, err=self.err):
            failing.start()
        failing.stop()
        self.assertIn("WARNING: could not remove the build folder", self.err.getvalue())

    def test_the_default_root_is_the_system_temporary_folder(self) -> None:
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            with dk_app_scratch.build_scratch(
                "local.invented", None, err=self.err
            ) as s:
                self.assertEqual(s.parent, self.root)


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
