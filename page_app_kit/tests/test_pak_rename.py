"""pak_install's record of the installed bundle, and the app left under an earlier name.

Install records the bundle it placed in the state folder's ``app.json``; a later install
under a new ``display_name``, and uninstall, remove and unregister the recorded bundle
when it is still the kit's own app in the home's Applications folder. Every test runs on
signed_app's scripted host (``_pak_fixtures``); nothing is built or registered.
"""

from __future__ import annotations

import json
import plistlib
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    CASE_INSENSITIVE_TMP,
    CASE_SENSITIVE_REASON,
    InstallKit,
    client_document,
    make_install_kit,
    write_document,
)
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_record  # noqa: E402 - on sys.path once _pak_fixtures is imported


_POSIX_INSTALL = "install_app requires POSIX private folders"


class RenameCase(unittest.TestCase):
    """A scripted host with the invented client, installed once under its first name."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)
        self.state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)

    def install(self) -> Path:
        """Install the client's app as its manifest now reads; the bundle's path."""
        return pak_install.install_app(
            self.kit.manifest(), self.kit.python, self.kit.signing_config, self.kit.host
        )

    def rename(self, shown: str) -> None:
        """Rewrite the client's manifest with the display name *shown*."""
        document = client_document()
        document["display_name"] = shown
        write_document(self.kit.manifest_path.parent, document)

    def record(self) -> dict[str, object]:
        """The state folder's ``app.json``."""
        return dict(json.loads((self.state / "app.json").read_text(encoding="utf-8")))

    def write_record(self, text: str) -> None:
        """Replace ``app.json`` with *text*."""
        (self.state / "app.json").write_text(text, encoding="utf-8", newline="\n")


@unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
class RecordTest(RenameCase):
    """Install records the bundle; a dry bundle records nothing."""

    def test_install_records_the_bundle_privately(self) -> None:
        installed = self.install()
        self.assertEqual(self.record(), {"bundle": str(installed)})
        mode = stat.S_IMODE((self.state / "app.json").stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_uninstall_removes_the_record(self) -> None:
        self.install()
        pak_install.uninstall_app(self.kit.manifest(), self.kit.host)
        self.assertFalse((self.state / "app.json").exists())


@unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
class RenamedTest(RenameCase):
    """The bundle under an earlier name goes, unregistered, when it is the kit's own."""

    def test_a_reinstall_under_a_new_name_removes_the_old_bundle(self) -> None:
        old = self.install()
        self.rename("Renamed Pages")
        new = self.install()
        self.assertFalse(old.exists())
        self.assertTrue(new.is_dir())
        self.assertIn("lsregister -u Example Pages.app", self.kit.log)
        self.assertIn("earlier name", self.kit.output())
        self.assertEqual(self.record(), {"bundle": str(new)})

    def test_uninstall_reaches_the_bundle_under_the_earlier_name(self) -> None:
        old = self.install()
        self.rename("Renamed Pages")
        removed = pak_install.uninstall_app(self.kit.manifest(), self.kit.host)
        self.assertEqual(removed, [old])
        self.assertFalse(old.exists())

    def test_uninstall_removes_both_the_current_and_the_earlier_bundle(self) -> None:
        old = self.install()
        self.rename("Renamed Pages")
        new = self.install()
        # A stale record naming the earlier bundle, now put back by hand.
        old.mkdir()
        self.write_record(json.dumps({"bundle": str(old)}))
        (old / "Contents").mkdir()
        (old / "Contents" / "Info.plist").write_bytes(
            (new / "Contents" / "Info.plist").read_bytes()
        )
        removed = pak_install.uninstall_app(self.kit.manifest(), self.kit.host)
        self.assertEqual(removed, [new, old])

    @unittest.skipUnless(CASE_INSENSITIVE_TMP, CASE_SENSITIVE_REASON)
    def test_a_case_only_rename_keeps_the_one_bundle(self) -> None:
        self.install()
        self.rename("example pages")
        new = self.install()
        self.assertTrue(new.is_dir())
        self.assertNotIn("earlier name", self.kit.output())


class LeftAloneTest(RenameCase):
    """A recorded bundle the kit cannot vouch for is never removed."""

    def recorded_elsewhere(self, bundle: Path, bundle_id: str) -> Path:
        """A bundle at *bundle* naming *bundle_id*, recorded in ``app.json``."""
        self.install()
        (bundle / "Contents").mkdir(parents=True)
        plist = bundle / "Contents" / "Info.plist"
        plist.write_bytes(
            (self.kit.installed() / "Contents" / "Info.plist")
            .read_bytes()
            .replace(b"local.pageappkit.example-pages", bundle_id.encode())
        )
        self.write_record(json.dumps({"bundle": str(bundle)}))
        return bundle

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_recorded_bundle_outside_applications_is_left(self) -> None:
        bundle = self.kit.base.home / "Elsewhere" / "Old.app"
        self.recorded_elsewhere(bundle, "local.pageappkit.example-pages")
        self.install()
        self.assertTrue(bundle.is_dir())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_recorded_bundle_of_another_app_is_left(self) -> None:
        bundle = self.kit.applications / "Other.app"
        self.recorded_elsewhere(bundle, "local.pageappkit.other")
        self.install()
        self.assertTrue(bundle.is_dir())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_recorded_link_is_left(self) -> None:
        target = self.kit.base.home / "Elsewhere" / "Old.app"
        self.recorded_elsewhere(target, "local.pageappkit.example-pages")
        link = self.kit.applications / "Old.app"
        link.symlink_to(target)
        self.write_record(json.dumps({"bundle": str(link)}))
        self.install()
        self.assertTrue(link.is_symlink())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_an_unreadable_record_is_ignored(self) -> None:
        for text in ("{", "[]", '{"bundle": 3}', '{"bundle": "Old.app"}'):
            with self.subTest(text=text):
                self.install()
                self.write_record(text)
                self.assertTrue(self.install().is_dir())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_missing_record_is_ignored(self) -> None:
        self.install()
        (self.state / "app.json").unlink()
        self.assertEqual(pak_install.recorded_bundle(self.state), None)
        self.assertTrue(self.install().is_dir())

    def test_only_a_record_naming_an_absolute_bundle_is_read(self) -> None:
        self.state.mkdir(parents=True)
        for text in ("{", "[]", '{"bundle": 3}', '{"bundle": "Old.app"}'):
            with self.subTest(text=text):
                self.write_record(text)
                self.assertIsNone(pak_install.recorded_bundle(self.state))
        pak_record.write_record(self.state, self.kit.installed())
        found = pak_install.recorded_bundle(self.state)
        self.assertEqual(found, self.kit.installed())

    def test_what_the_kit_cannot_vouch_for_is_not_removed(self) -> None:
        final = self.kit.installed()
        ours = "local.pageappkit.example-pages"
        cases = {
            "elsewhere": (self.kit.base.home / "Old.app", ours, False),
            "another app": (
                final.with_name("Other.app"),
                "local.pageappkit.other",
                False,
            ),
            "the same folder": (final.with_name("Old.app"), ours, True),
        }
        for name, (bundle, bundle_id, same) in cases.items():
            (bundle / "Contents").mkdir(parents=True)
            (bundle / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps({"CFBundleIdentifier": bundle_id})
            )
            with (
                self.subTest(name),
                mock.patch.object(pak_record, "same_folder", return_value=same),
                mock.patch.object(pak_record, "remove_bundle") as remove,
            ):
                self.assertIsNone(
                    pak_record.remove_renamed(
                        self.kit.host, self.state, bundle, final, ours
                    )
                )
                remove.assert_not_called()

    def test_paths_that_cannot_be_read_are_not_the_same_folder(self) -> None:
        missing = self.kit.base.home / "absent.app"
        self.assertFalse(pak_install.same_folder(missing, missing))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
