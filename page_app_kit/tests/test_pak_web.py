"""pak_web, the copy install runs: only listed entries ship, and no link is followed.

Every test runs on signed_app's scripted host (``_pak_fixtures``), whose invented web root
holds development files and a ``node_modules/.bin`` link beside the three whitelisted
entries. Nothing is built, signed, or written outside the temporary folder.
"""

from __future__ import annotations

import os
import shutil
import sys
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import InstallKit, make_install_kit  # noqa: E402
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_web  # noqa: E402 - on sys.path once _pak_fixtures is imported
from app_bundle import Refused  # noqa: E402


_POSIX_INSTALL = "install_app requires POSIX private folders"


class WebCopyTest(unittest.TestCase):
    """The bundle's ``web/`` folder is the whitelist, copied without following a link."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)

    def install(self) -> Path:
        """Install the client's app as its manifest now reads; the bundle's path."""
        return pak_install.install_app(
            self.kit.manifest(), self.kit.python, self.kit.signing_config, self.kit.host
        )

    def refused(self) -> str:
        """The Refused message installing raises."""
        with self.assertRaises(Refused) as caught:
            self.install()
        return str(caught.exception)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_the_web_copy_holds_only_the_whitelisted_entries(self) -> None:
        web = self.install() / "Contents" / "Resources" / "web"
        names = {path.relative_to(web).as_posix() for path in web.rglob("*")}
        self.assertEqual(
            names,
            {"index.html", "app.js", "lib", "lib/tests", "lib/tests/kept.js"},
        )

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_no_development_file_ships(self) -> None:
        web = self.install() / "Contents" / "Resources" / "web"
        for name in (
            "node_modules",
            "dev",
            "tests",
            "package.json",
            "package-lock.json",
            "eslint.config.mjs",
            "tsconfig.json",
            ".prettierignore",
        ):
            with self.subTest(name=name):
                self.assertFalse(os.path.lexists(web / name))

    def test_a_link_in_an_included_folder_is_refused(self) -> None:
        web = self.kit.manifest().web_root
        (web / "lib" / "outside.txt").symlink_to(self.kit.base.home)
        self.assertIn("link", self.refused())
        self.assertFalse(self.kit.installed().exists())

    def test_an_included_entry_made_a_link_after_loading_is_refused(self) -> None:
        manifest = self.kit.manifest()
        shutil.rmtree(manifest.web_root / "lib")
        (manifest.web_root / "lib").symlink_to(self.kit.base.home)
        with self.assertRaises(Refused) as caught:
            pak_install.install_app(
                manifest, self.kit.python, self.kit.signing_config, self.kit.host
            )
        self.assertIn("link", str(caught.exception))

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_link_made_after_the_check_is_copied_as_a_link(self) -> None:
        manifest = self.kit.manifest()
        root, home = manifest.web_root, str(self.kit.base.home)
        with mock.patch.object(pak_web, "refuse_web_links"):
            (root / "lib" / "late.txt").symlink_to(home)
            (root / "app.js").unlink()
            (root / "app.js").symlink_to(home)
            bundle = pak_install.install_app(
                manifest, self.kit.python, self.kit.signing_config, self.kit.host
            )
        web = bundle / "Contents" / "Resources" / "web"
        for name in ("lib/late.txt", "app.js"):
            with self.subTest(name=name):
                self.assertTrue((web / name).is_symlink())
                self.assertEqual(os.readlink(web / name), home)

    def test_an_unreadable_included_folder_propagates_walk_error(self) -> None:
        manifest = self.kit.manifest()
        error = PermissionError("unreadable")

        def failing_walk(
            _top: object,
            *,
            onerror: Callable[[OSError], object] | None = None,
            **_kwargs: object,
        ) -> Iterator[tuple[str, list[str], list[str]]]:
            if onerror is None:
                self.fail("refuse_web_links must pass an onerror handler to os.walk")
            onerror(error)
            return iter(())

        with (
            mock.patch.object(pak_web.os, "walk", failing_walk),
            self.assertRaises(PermissionError) as caught,
        ):
            pak_web.refuse_web_links(manifest)
        self.assertIs(caught.exception, error)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
