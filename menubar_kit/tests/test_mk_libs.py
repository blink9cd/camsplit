"""mk_libs: each shared library found by a bounded upward search.

The real tree is searched only read-only; every other tree is an invented one in a
temporary folder, and `sys.path` is restored after each test that changes it.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - puts the kit's modules on sys.path
import mk_libs  # noqa: E402 - on sys.path once _mk_fixtures is imported


class TreeCase(unittest.TestCase):
    """An invented tree under a temporary root."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        # Where a caller's libs module sits: in a kit's src/, in a project under the root.
        self.start = self.root / "project/kit/src/ex_libs.py"

    def library(self, relative: str) -> Path:
        """Make a library folder at `relative`, holding its own module; return it."""
        folder = self.root / relative
        fx.touch(folder / f"{folder.name}.py")
        return folder


class LibraryDirsTest(TreeCase):
    """A library is found at the project's top, never under utilities/ or above it."""

    def test_a_utilities_folder_is_not_searched(self) -> None:
        self.library("project/utilities/shared_one")
        with self.assertRaises(ImportError):
            mk_libs.library_dirs(self.start, ("shared_one",))

    def test_the_shape_at_the_project_top(self) -> None:
        found = self.library("project/shared_one")
        self.assertEqual(mk_libs.library_dirs(self.start, ("shared_one",)), [found])

    def test_the_result_follows_the_order_of_the_names(self) -> None:
        one = self.library("project/one")
        two = self.library("project/two")
        self.assertEqual(mk_libs.library_dirs(self.start, ("two", "one")), [two, one])

    def test_a_library_above_the_project_is_not_found(self) -> None:
        self.library("signed_app")
        with self.assertRaises(ImportError) as caught:
            mk_libs.library_dirs(self.start, ("signed_app",))
        self.assertIn("signed_app", str(caught.exception))

    def test_the_bound_is_the_callers(self) -> None:
        found = self.library("signed_app")
        self.assertEqual(mk_libs.library_dirs(self.start, ("signed_app",), 4), [found])

    def test_the_error_names_the_caller_and_the_library(self) -> None:
        with self.assertRaises(ImportError) as caught:
            mk_libs.library_dirs(self.start, ("absent",))
        self.assertIn("ex_libs.py: library absent not found", str(caught.exception))

    def test_the_real_tree_holds_signed_app(self) -> None:
        folder = mk_libs.library_dirs(Path(mk_libs.__file__).resolve(), ("signed_app",))
        self.assertTrue((folder[0] / "signed_app.py").is_file())


class InstallTest(TreeCase):
    """install puts each folder on sys.path once, right after the caller's own src/."""

    def test_folders_go_after_the_own_src_entry(self) -> None:
        first = self.library("project/one")
        second = self.library("project/two")
        own = str(self.start.parent)
        with mock.patch.object(sys, "path", ["x", own, "y"]):
            mk_libs.install(self.start, ("one", "two"))
            self.assertEqual(sys.path, ["x", own, str(first), str(second), "y"])

    def test_without_an_own_src_entry_they_go_first(self) -> None:
        first = self.library("project/one")
        with mock.patch.object(sys, "path", ["x"]):
            mk_libs.install(self.start, ("one",))
            self.assertEqual(sys.path, [str(first), "x"])

    def test_a_folder_already_on_the_path_stays_where_it_is(self) -> None:
        first = self.library("project/one")
        with mock.patch.object(sys, "path", ["x", str(first)]):
            mk_libs.install(self.start, ("one",))
            self.assertEqual(sys.path, ["x", str(first)])

    def test_a_missing_library_changes_nothing(self) -> None:
        self.library("project/one")
        with mock.patch.object(sys, "path", ["x"]):
            with self.assertRaises(ImportError):
                mk_libs.install(self.start, ("one", "absent"))
            self.assertEqual(sys.path, ["x"])


class BootstrapTest(unittest.TestCase):
    """Importing the kit puts every library its modules import on sys.path."""

    def test_the_libraries_import(self) -> None:
        import app_bundle  # noqa: F401 - the import is the assertion
        import atomic_write  # noqa: F401 - the import is the assertion
        import launchd_agent  # noqa: F401 - the import is the assertion
        import swgate_signing  # noqa: F401 - the import is the assertion


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
