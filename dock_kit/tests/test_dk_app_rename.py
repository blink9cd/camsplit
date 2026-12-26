"""dk_app_install after a ``display_name`` change: the old bundle goes, when it is safe.

An install under a new name leaves the old ``<old>.app`` holding the same bundle id and
URL scheme, so LaunchServices could hand results to it and uninstall would never find it.
Install and uninstall each remove the bundle ``app.json`` recorded, but only one directly
in the home's Applications folder, not a link, and reading back this app's bundle id.

Every test runs against signed_app's scripted host (``_dk_app_fixtures``): nothing is
built, signed, registered with LaunchServices or written outside a temporary folder.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, make_app_kit  # noqa: E402
from test_dk_app_open import link_check_fails  # noqa: E402 - 3.12's raising link check
import dk_app_install  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
from app_bundle import BuildFailed  # noqa: E402

#: The display name the sample is renamed to.
_RENAMED = "Renamed Tool"


class RenameCase(unittest.TestCase):
    """The sample's app installed under its first name, ``old`` its bundle."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        self.old = self.install()
        self.kit.log.clear()

    def install(self) -> Path:
        """Install the sample's app under the manifest's current name."""
        return dk_app_install.install_app(
            self.kit.manifest,
            self.kit.entry,
            {"": sys.executable},
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )

    def rename(self, display_name: str = _RENAMED) -> None:
        """Give the sample's app section *display_name* and reload the manifest."""
        path = self.kit.manifest_path
        document = json.loads(path.read_text(encoding="utf-8"))
        document["app"]["display_name"] = display_name
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        self.kit.manifest = dk_manifest.load_manifest(path)

    def recorded(self) -> str:
        """The bundle ``app.json`` names."""
        text = (self.kit.state / dk_handoff.APP_FILE).read_text(encoding="utf-8")
        return str(json.loads(text)["bundle"])

    def record_bundle(self, bundle: Path) -> None:
        """Make ``app.json`` name *bundle*."""
        document = {"bundle": str(bundle), "scheme": "example-tool-dock"}
        (self.kit.state / dk_handoff.APP_FILE).write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )

    def move_old_to(self, bundle: Path) -> None:
        """Move the first install's bundle to *bundle* and record it there."""
        bundle.parent.mkdir(parents=True, exist_ok=True)
        self.old.rename(bundle)
        self.record_bundle(bundle)


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class InstallRenameTest(RenameCase):
    """A reinstall under a new name removes the bundle of the old one."""

    def test_the_old_bundle_goes_and_the_record_names_the_new(self) -> None:
        self.rename()
        new = self.install()
        self.assertEqual(new.name, f"{_RENAMED}.app")
        self.assertTrue(new.is_dir())
        self.assertFalse(os.path.lexists(self.old))
        self.assertEqual(self.recorded(), str(new))
        self.assertIn("lsregister -u Example Tool.app", self.kit.log)
        self.assertIn(f"removed {self.old}", self.kit.base.out.getvalue())

    def test_the_same_name_removes_nothing(self) -> None:
        self.install()
        self.assertTrue(self.old.is_dir())
        self.assertNotIn("lsregister -u Example Tool.app", self.kit.log)

    def test_a_change_of_case_alone_keeps_the_new_bundle(self) -> None:
        self.rename("example tool")
        new = self.install()
        self.assertTrue(new.is_dir())
        self.assertEqual(self.recorded(), str(new))

    def test_one_folder_by_two_paths_is_the_same_folder(self) -> None:
        # Deterministic whatever the file system's case handling: one path twice.
        self.assertTrue(dk_app_install._same_folder(self.old, self.old))
        self.assertFalse(dk_app_install._same_folder(self.old, self.kit.state))
        self.assertFalse(dk_app_install._same_folder(self.old, self.old / "absent"))

    def test_a_failed_removal_fails_and_keeps_the_old_record(self) -> None:
        self.rename()
        with (
            mock.patch.object(
                dk_app_install,
                "_remove_bundle",
                side_effect=BuildFailed("invented"),
            ),
            self.assertRaises(BuildFailed),
        ):
            self.install()
        self.assertEqual(self.recorded(), str(self.old))


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class InstallRenameLeftAloneTest(RenameCase):
    """A recorded bundle that fails any one check is left where it is."""

    def install_renamed(self) -> Path:
        """Rename the sample and install it; the new bundle."""
        self.rename()
        return self.install()

    def test_one_below_a_subfolder_of_applications_stays(self) -> None:
        moved = self.kit.applications / "Kept" / self.old.name
        self.move_old_to(moved)
        self.install_renamed()
        self.assertTrue(moved.is_dir())

    def test_one_outside_applications_stays(self) -> None:
        moved = self.kit.base.home / "Elsewhere" / self.old.name
        self.move_old_to(moved)
        self.install_renamed()
        self.assertTrue(moved.is_dir())

    def test_a_link_stays_with_what_it_leads_to(self) -> None:
        target = self.kit.base.home / "Elsewhere" / self.old.name
        self.move_old_to(target)
        os.symlink(target, self.old)
        self.record_bundle(self.old)
        self.install_renamed()
        self.assertTrue(self.old.is_symlink())
        self.assertTrue(target.is_dir())

    def test_one_whose_link_check_cannot_answer_stays(self) -> None:
        with link_check_fails(self.old):
            self.install_renamed()
        self.assertTrue(self.old.is_dir())
        self.assertNotIn("lsregister -u Example Tool.app", self.kit.log)

    def test_another_bundle_id_stays(self) -> None:
        plist = self.old / "Contents" / "Info.plist"
        plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
        self.install_renamed()
        self.assertTrue(self.old.is_dir())
        self.assertNotIn("lsregister -u Example Tool.app", self.kit.log)

    def test_a_recorded_bundle_already_gone_is_no_error(self) -> None:
        shutil.rmtree(self.old)
        self.assertTrue(self.install_renamed().is_dir())


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class UninstallRenameTest(RenameCase):
    """Uninstall after a rename removes the recorded bundle as well as the named one."""

    def uninstall(self) -> list[Path]:
        """Remove the sample's app; the bundles removed."""
        return dk_app_install.uninstall_app(self.kit.manifest, self.kit.host)

    def test_both_bundles_go(self) -> None:
        self.rename()
        new = self.kit.installed()
        shutil.copytree(self.old, new, symlinks=True)
        self.assertEqual(self.uninstall(), [new, self.old])
        self.assertFalse(os.path.lexists(new))
        self.assertFalse(os.path.lexists(self.old))
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())

    def test_the_old_bundle_alone_goes(self) -> None:
        self.rename()
        self.assertEqual(self.uninstall(), [self.old])
        self.assertEqual(self.kit.log, ["lsregister -u Example Tool.app"])

    def test_a_recorded_bundle_failing_a_check_stays(self) -> None:
        plist = self.old / "Contents" / "Info.plist"
        plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
        self.rename()
        self.assertEqual(self.uninstall(), [])
        self.assertTrue(self.old.is_dir())

    def test_run_uninstall_names_each_bundle_removed(self) -> None:
        self.rename()
        shutil.copytree(self.old, self.kit.installed(), symlinks=True)
        code = dk_app_install.run_uninstall(self.kit.manifest, self.kit.host)
        self.assertEqual(code, 0)
        out = self.kit.base.out.getvalue()
        self.assertIn(f"removed {self.kit.installed()}\n", out)
        self.assertIn(f"removed {self.old}\n", out)


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class RecordedBundleTest(RenameCase):
    """dk_handoff.recorded_bundle reads only an absolute path from ``app.json``."""

    def write_record(self, document: object) -> None:
        """Make ``app.json`` hold *document*."""
        (self.kit.state / dk_handoff.APP_FILE).write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )

    def test_the_installed_bundle_is_read(self) -> None:
        self.assertEqual(dk_handoff.recorded_bundle(self.kit.state), self.old)

    def test_anything_else_is_none(self) -> None:
        documents: list[object] = [{"bundle": 1}, {"bundle": "relative.app"}, {}, []]
        for document in documents:
            with self.subTest(document=document):
                self.write_record(document)
                self.assertIsNone(dk_handoff.recorded_bundle(self.kit.state))

    def test_no_record_is_none(self) -> None:
        (self.kit.state / dk_handoff.APP_FILE).unlink()
        self.assertIsNone(dk_handoff.recorded_bundle(self.kit.state))


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
