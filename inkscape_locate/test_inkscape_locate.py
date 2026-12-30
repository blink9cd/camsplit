#!/usr/bin/env python3
"""Unit tests for inkscape_locate, bare-runnable (python test_inkscape_locate.py).

They cover the whole resolution cascade in order: the caller's override, ``$INKSCAPE``,
``PATH``, the macOS ``.app`` bundle, the Windows ``%ProgramFiles%`` layout, and the
bare-name last resort, including a ``%ProgramFiles%`` that is set but holds no executable.

Nothing touches the host: the environment is replaced wholesale for each test,
``shutil.which`` is patched, and every fallback test pins ``_MACOS_INKSCAPE_APP`` at a
path that exists nowhere, so the ``.app`` branch is skipped deterministically whether or
not the machine running the suite has Inkscape installed. The two install layouts that
must exist as files are built under a temporary folder.

These tests moved here from render_svg's toolchain suite with the function they cover.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

# The library under test sits beside this file; import it by location so the test runs
# from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import inkscape_locate  # noqa: E402 - import follows the sys.path bootstrap above


class TestDiscoverInkscape(unittest.TestCase):
    """Resolution cascade: override > $INKSCAPE > PATH > macOS .app > %ProgramFiles% > bare name."""

    # A path that exists on no host, so the macOS .app branch is deterministically skipped in
    # the fallback tests regardless of whether the test host actually has Inkscape installed.
    _NO_APP = Path("/no/such/Inkscape.app/inkscape")

    def test_override_wins(self) -> None:
        self.assertEqual(inkscape_locate.discover_inkscape("  /opt/ink  "), "/opt/ink")

    def test_whitespace_only_override_and_env_fall_through(self) -> None:
        abs_dir = os.path.abspath(os.sep)
        with (
            mock.patch.dict(
                os.environ, {"INKSCAPE": "   \t ", "PATH": abs_dir}, clear=True
            ),
            mock.patch(
                "inkscape_locate.shutil.which", return_value="/usr/bin/inkscape"
            ),
        ):
            self.assertEqual(
                inkscape_locate.discover_inkscape("   "), "/usr/bin/inkscape"
            )

    def test_env_var_used(self) -> None:
        with mock.patch.dict(os.environ, {"INKSCAPE": "  /env/ink  "}, clear=True):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "/env/ink")

    def test_path_lookup_used(self) -> None:
        abs_dir = os.path.abspath(os.sep)
        with (
            mock.patch.dict(os.environ, {"PATH": abs_dir}, clear=True),
            mock.patch(
                "inkscape_locate.shutil.which", return_value="/usr/bin/inkscape"
            ),
        ):
            self.assertEqual(
                inkscape_locate.discover_inkscape(None), "/usr/bin/inkscape"
            )

    def test_relative_path_entries_and_windows_cwd_hit_ignored(self) -> None:
        abs_dir = os.path.abspath(os.sep)
        with (
            mock.patch.dict(
                os.environ, {"PATH": f".{os.pathsep}{os.pathsep}rel"}, clear=True
            ),
            mock.patch(
                "inkscape_locate.shutil.which",
                side_effect=AssertionError("must not call"),
            ),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")
        with (
            mock.patch.dict(os.environ, {"PATH": abs_dir}, clear=True),
            mock.patch(
                "inkscape_locate.shutil.which",
                return_value=os.path.join(".", "inkscape.exe"),
            ),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
            mock.patch.object(inkscape_locate.sys, "platform", "win32"),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_path_lookup_miss_falls_through(self) -> None:
        abs_dir = os.path.abspath(os.sep)
        with (
            mock.patch.dict(os.environ, {"PATH": abs_dir}, clear=True),
            mock.patch("inkscape_locate.shutil.which", return_value=None),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_macos_app_bundle_used(self) -> None:
        # No override/env/PATH hit -> the standard macOS Inkscape.app CLI is found (its binary
        # is not on PATH), so no $INKSCAPE export is needed on a Mac.
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "inkscape"
            app.write_text("", encoding="utf-8", newline="")
            app.chmod(0o755)
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch("inkscape_locate.shutil.which", return_value=None),
                mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", app),
            ):
                self.assertEqual(inkscape_locate.discover_inkscape(None), str(app))

    def test_macos_app_bundle_non_executable_skipped(self) -> None:
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "inkscape"
            app.write_text("", encoding="utf-8", newline="")
            app.chmod(0o644)
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch("inkscape_locate.shutil.which", return_value=None),
                mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", app),
                mock.patch("inkscape_locate.os.access", return_value=False),
            ):
                self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_program_files_fallback(self) -> None:
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Inkscape" / "bin" / "inkscape.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8", newline="")
            with (
                mock.patch.dict(os.environ, {"ProgramFiles": tmp}, clear=True),
                mock.patch("inkscape_locate.shutil.which", return_value=None),
                mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
                mock.patch.object(inkscape_locate.sys, "platform", "win32"),
            ):
                self.assertEqual(inkscape_locate.discover_inkscape(None), str(exe))

    def test_program_files_ignored_outside_windows(self) -> None:
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Inkscape" / "bin" / "inkscape.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8", newline="")
            with (
                mock.patch.dict(os.environ, {"ProgramFiles": tmp}, clear=True),
                mock.patch("inkscape_locate.shutil.which", return_value=None),
                mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
                mock.patch.object(inkscape_locate.sys, "platform", "darwin"),
            ):
                self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_program_files_relative_path_ignored(self) -> None:
        with (
            mock.patch.dict(os.environ, {"ProgramFiles": "relative/dir"}, clear=True),
            mock.patch("inkscape_locate.shutil.which", return_value=None),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
            mock.patch.object(inkscape_locate.sys, "platform", "win32"),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_program_files_unset_on_windows_falls_back(self) -> None:
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("inkscape_locate.shutil.which", return_value=None),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
            mock.patch.object(inkscape_locate.sys, "platform", "win32"),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_falls_back_to_bare_name(self) -> None:
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("inkscape_locate.shutil.which", return_value=None),
            mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
        ):
            self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")

    def test_program_files_set_but_exe_absent_falls_back(self) -> None:
        with TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"ProgramFiles": tmp}, clear=True),
                mock.patch("inkscape_locate.shutil.which", return_value=None),
                mock.patch.object(inkscape_locate, "_MACOS_INKSCAPE_APP", self._NO_APP),
                mock.patch.object(inkscape_locate.sys, "platform", "win32"),
            ):
                self.assertEqual(inkscape_locate.discover_inkscape(None), "inkscape")


if __name__ == "__main__":
    unittest.main()
