"""dk_app_install.uninstall_app: remove the kit's own app, keep the queue and the roles.

Every test runs against signed_app's scripted host (``_dk_app_fixtures``); the app removed
is one the scripted install put in a temporary home's Applications folder.
"""

from __future__ import annotations

import dataclasses
import errno
import os
import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, make_app_kit  # noqa: E402
from test_dk_app_open import link_check_fails  # noqa: E402 - 3.12's raising link check
import dk_app_install  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_roles  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
from app_bundle import BuildFailed, Refused  # noqa: E402


class UninstallCase(unittest.TestCase):
    """The sample's app installed by the scripted host, with a queue beside it."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        dk_app_install.install_app(
            self.kit.manifest,
            self.kit.entry,
            {"": sys.executable},
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )
        dk_roles.write_roles(self.kit.state, {"sync": sys.executable})
        (self.kit.state / dk_handoff.NOTIFICATIONS_FILE).write_text(
            '{"allowed": true}', encoding="utf-8", newline="\n"
        )
        album = self.kit.base.home / "Album"
        album.mkdir()
        dk_spool.enqueue(self.kit.state, [album], lambda: 1)
        self.kit.log.clear()

    def uninstall(self) -> bool:
        """Remove the sample's app; whether any bundle was removed."""
        return bool(dk_app_install.uninstall_app(self.kit.manifest, self.kit.host))


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class UninstallTest(UninstallCase):
    """The kit's own bundle goes, with the two app files; the queue and roles stay."""

    def test_the_bundle_and_the_app_files_go(self) -> None:
        self.assertTrue(self.uninstall())
        self.assertFalse(self.kit.installed().exists())
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())
        self.assertFalse((self.kit.state / dk_handoff.NOTIFICATIONS_FILE).exists())

    def test_the_queue_history_and_roles_stay(self) -> None:
        self.uninstall()
        self.assertEqual(len(dk_spool.pending_names(self.kit.state)), 1)
        self.assertEqual(dk_roles.read_roles(self.kit.state), {"sync": sys.executable})

    def test_it_unregisters_before_removing(self) -> None:
        self.uninstall()
        self.assertEqual(self.kit.log, ["lsregister -u Example Tool.app"])

    def test_nothing_installed_still_clears_the_app_files(self) -> None:
        self.uninstall()
        (self.kit.state / dk_handoff.APP_FILE).write_text(
            "{}", encoding="utf-8", newline="\n"
        )
        self.assertFalse(self.uninstall())
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())

    def test_nothing_installed_in_a_fresh_home_makes_nothing(self) -> None:
        fresh = make_app_kit(self)
        self.assertFalse(dk_app_install.uninstall_app(fresh.manifest, fresh.host))
        self.assertFalse(fresh.state.exists())

    def test_run_uninstall_reports_each_outcome(self) -> None:
        self.assertEqual(
            dk_app_install.run_uninstall(self.kit.manifest, self.kit.host), 0
        )
        self.assertIn(f"removed {self.kit.installed()}", self.kit.base.out.getvalue())
        self.assertEqual(
            dk_app_install.run_uninstall(self.kit.manifest, self.kit.host), 0
        )
        self.assertIn("no app installed", self.kit.base.out.getvalue())

    def test_a_removal_that_cannot_finish_is_a_warning(self) -> None:
        with mock.patch.object(
            dk_app_install.shutil, "rmtree", side_effect=PermissionError("invented")
        ):
            self.assertTrue(self.uninstall())
        self.assertFalse(self.kit.installed().exists())
        self.assertIn("WARNING", self.kit.base.err.getvalue())


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class UninstallRefusalTest(UninstallCase):
    """Anything at the path that is not the kit's own bundle is left alone."""

    def assert_refused(self, reason: str) -> None:
        with self.assertRaises(Refused) as caught:
            self.uninstall()
        self.assertIn(reason, str(caught.exception))
        self.assertTrue((self.kit.state / dk_handoff.APP_FILE).exists())
        self.assertEqual(self.kit.log, [])

    def test_another_bundle_id_is_refused(self) -> None:
        plist = self.kit.installed() / "Contents" / "Info.plist"
        plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
        self.assert_refused("another app")
        self.assertTrue(self.kit.installed().exists())

    def test_an_unreadable_plist_is_refused(self) -> None:
        plist = self.kit.installed() / "Contents" / "Info.plist"
        plist.write_bytes(b"not a plist")
        self.assert_refused("another app")

    def test_a_plist_that_is_not_a_dictionary_is_refused(self) -> None:
        plist = self.kit.installed() / "Contents" / "Info.plist"
        plist.write_bytes(plistlib.dumps(["local.dockkit.example-tool"]))
        self.assert_refused("another app")

    def test_a_link_is_refused(self) -> None:
        installed = self.kit.installed()
        moved = installed.with_name("Moved.app")
        installed.rename(moved)
        os.symlink(moved, installed)
        self.assert_refused("another app")
        self.assertTrue(moved.exists())

    def test_a_link_check_that_cannot_answer_is_refused(self) -> None:
        with link_check_fails(self.kit.installed()):
            self.assert_refused("another app")
        self.assertTrue(self.kit.installed().is_dir())

    def test_a_manifest_without_an_app_is_refused(self) -> None:
        bare = dataclasses.replace(self.kit.manifest, app=None)
        with self.assertRaises(Refused):
            dk_app_install.uninstall_app(bare, self.kit.host)

    def test_a_rename_that_fails_is_build_failed(self) -> None:
        with (
            mock.patch.object(
                dk_app_install.os, "rename", side_effect=PermissionError("invented")
            ),
            self.assertRaises(BuildFailed) as caught,
        ):
            self.uninstall()
        self.assertIn("could not remove", str(caught.exception))
        self.assertTrue(self.kit.installed().exists())

    def test_a_cross_volume_rename_removes_bundle_in_place(self) -> None:
        exdev = OSError(errno.EXDEV, "cross-device link")
        with mock.patch.object(dk_app_install.os, "rename", side_effect=exdev):
            self.assertTrue(self.uninstall())
        self.assertFalse(self.kit.installed().exists())

    def test_a_cross_volume_rmtree_failure_is_build_failed(self) -> None:
        exdev = OSError(errno.EXDEV, "cross-device link")
        with (
            mock.patch.object(dk_app_install.os, "rename", side_effect=exdev),
            mock.patch.object(
                dk_app_install.shutil, "rmtree", side_effect=PermissionError("denied")
            ),
            self.assertRaises(BuildFailed) as caught,
        ):
            self.uninstall()
        self.assertIn("could not remove", str(caught.exception))

    def test_run_uninstall_answers_1_for_a_failed_step(self) -> None:
        with mock.patch.object(
            dk_app_install.os, "rename", side_effect=PermissionError("invented")
        ):
            code = dk_app_install.run_uninstall(self.kit.manifest, self.kit.host)
        self.assertEqual(code, 1)
        self.assertIn("could not remove the app: ", self.kit.base.err.getvalue())

    def test_run_uninstall_answers_2_for_a_refusal(self) -> None:
        plist = self.kit.installed() / "Contents" / "Info.plist"
        plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
        self.assertEqual(
            dk_app_install.run_uninstall(self.kit.manifest, self.kit.host), 2
        )
        self.assertIn("could not remove the app: ", self.kit.base.err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
