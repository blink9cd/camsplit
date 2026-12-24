"""Tests for `app_host` system tool pinning and argv rewriting.

Verifies that `SYSTEM_TOOLS` pins Apple's signing, notarization, archiving, and
Gatekeeper assessment tools to their macOS system paths so PATH shadowing cannot
hijack them, while leaving non-system tools and absolute paths untouched.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402, F401 - puts src/ and shared libs on sys.path
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported


class SystemToolsPinningTest(unittest.TestCase):
    """SYSTEM_TOOLS pins every macOS system tool used for signing and notarization."""

    def test_notarization_tools_are_pinned_to_system_paths(self) -> None:
        expected = {
            "codesign": "/usr/bin/codesign",
            "sips": "/usr/bin/sips",
            "iconutil": "/usr/bin/iconutil",
            "ditto": "/usr/bin/ditto",
            "xcrun": "/usr/bin/xcrun",
            "spctl": "/usr/sbin/spctl",
        }
        for name, pinned in expected.items():
            with self.subTest(tool=name):
                self.assertEqual(app_host.SYSTEM_TOOLS.get(name), pinned)
                self.assertEqual(
                    app_host.system_tool_argv([name, "--version"]),
                    [pinned, "--version"],
                )

    def test_lsregister_remains_pinned_to_launchservices_framework(self) -> None:
        self.assertTrue(
            app_host.SYSTEM_TOOLS["lsregister"].endswith(
                "/LaunchServices.framework/Support/lsregister"
            )
        )

    @unittest.skipUnless(sys.platform == "darwin", "macOS system binaries only")
    def test_every_pinned_system_tool_exists_on_darwin(self) -> None:
        for name, pinned in app_host.SYSTEM_TOOLS.items():
            with self.subTest(tool=name, path=pinned):
                self.assertTrue(Path(pinned).is_file(), f"missing {pinned}")

    def test_non_system_tools_and_explicit_paths_are_unchanged(self) -> None:
        for argv in (
            ["swift", "build"],
            ["git", "status"],
            ["/opt/custom/ditto", "-c"],
        ):
            with self.subTest(tool=argv[0]):
                self.assertEqual(app_host.system_tool_argv(argv), argv)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
