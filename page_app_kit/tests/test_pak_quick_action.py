"""pak_quick_action: Finder Quick Action workflow bundle install, replace, and removal.

Every test writes into a temporary services folder, never the real home's Library/Services.
"""

from __future__ import annotations

import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _pak_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _pak_fixtures import (  # noqa: E402
    client_document,
    make_install_kit,
    write_client,
    write_document,
)
import page_app_kit  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_quick_action  # noqa: E402 - on sys.path once _pak_fixtures is imported
from pak_quick_action import (  # noqa: E402
    QuickActionError,
    build_document_types_plist,
    carries_marker,
    install_quick_action,
    uninstall_quick_action,
)


def _file_manifest_doc() -> dict[str, object]:
    """A valid file-document manifest with accept_extensions and quick_action."""
    return {
        **client_document(),
        "document": {"kind": "file", "new_title": "New Document"},
        "accept_extensions": [".pdf", ".docx", ".txt"],
        "quick_action": {
            "title": "Inspect with Example Pages",
            "utis": [
                "com.adobe.pdf",
                "org.openxmlformats.wordprocessingml.document",
                "public.plain-text",
            ],
        },
    }


class QuickActionTest(unittest.TestCase):
    """Build, install, replace, and remove a Finder Quick Action workflow bundle."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.client = self.root / "client"
        self.client.mkdir()
        self.services = self.root / "Services"
        self.services.mkdir()
        self.manifest_path = write_client(self.client, _file_manifest_doc())
        self.manifest = pak_manifest.load_manifest(self.manifest_path)

    def test_install_and_uninstall_roundtrip(self) -> None:
        workflow = install_quick_action(self.manifest, services_dir=self.services)
        self.assertEqual(
            workflow, self.services / "Inspect with Example Pages.workflow"
        )
        info_plist = workflow / "Contents" / "Info.plist"
        doc_wflow = workflow / "Contents" / "document.wflow"
        self.assertTrue(info_plist.is_file())
        self.assertTrue(doc_wflow.is_file())

        info = plistlib.loads(info_plist.read_bytes())
        self.assertIs(info[pak_quick_action.MARKER_KEY], True)
        service = info["NSServices"][0]
        self.assertEqual(service["NSMenuItem"]["default"], "Inspect with Example Pages")
        self.assertEqual(
            service["NSSendFileTypes"],
            [
                "com.adobe.pdf",
                "org.openxmlformats.wordprocessingml.document",
                "public.plain-text",
            ],
        )

        wflow = plistlib.loads(doc_wflow.read_bytes())
        cmd = wflow["actions"][0]["action"]["ActionParameters"]["COMMAND_STRING"]
        self.assertIn('open -b local.pageappkit.example-pages -- "$@"', cmd)
        self.assertTrue(cmd.endswith("|| true"))

        removed = uninstall_quick_action(self.manifest, services_dir=self.services)
        self.assertTrue(removed)
        self.assertFalse(workflow.exists())

    def test_reinstall_replaces_existing_kit_bundle(self) -> None:
        first = install_quick_action(self.manifest, services_dir=self.services)
        marker_file = first / "Contents" / "stale.txt"
        marker_file.write_bytes(b"old")
        second = install_quick_action(self.manifest, services_dir=self.services)
        self.assertEqual(first, second)
        self.assertFalse(marker_file.exists())

    def test_install_refuses_non_kit_bundle_and_regular_file_at_target(self) -> None:
        target = self.services / "Inspect with Example Pages.workflow"
        target.write_bytes(b"not-a-bundle")
        self.assertFalse(pak_quick_action.is_kit_bundle(target))
        with self.assertRaises(QuickActionError):
            install_quick_action(self.manifest, services_dir=self.services)
        target.unlink()
        (target / "Contents").mkdir(parents=True)
        (target / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleName": "Foreign"})
        )
        with self.assertRaises(QuickActionError):
            install_quick_action(self.manifest, services_dir=self.services)
        self.assertTrue(target.exists())

    def test_uninstall_when_absent_returns_false(self) -> None:
        self.assertFalse(
            uninstall_quick_action(self.manifest, services_dir=self.services)
        )

    def test_uninstall_refuses_non_kit_bundle(self) -> None:
        target = self.services / "Inspect with Example Pages.workflow"
        target.mkdir()
        with self.assertRaises(QuickActionError):
            uninstall_quick_action(self.manifest, services_dir=self.services)
        self.assertTrue(target.exists())

    def test_refuses_manifest_without_quick_action(self) -> None:
        folder_manifest = pak_manifest.load_manifest(
            write_document(self.client, client_document())
        )
        with self.assertRaises(QuickActionError):
            install_quick_action(folder_manifest, services_dir=self.services)
        with self.assertRaises(QuickActionError):
            uninstall_quick_action(folder_manifest, services_dir=self.services)

    def test_install_uses_home_library_services_when_services_dir_omitted(self) -> None:
        home = self.root / "home"
        workflow = install_quick_action(self.manifest, home=home)
        self.assertEqual(
            workflow,
            home / "Library" / "Services" / "Inspect with Example Pages.workflow",
        )
        self.assertTrue(uninstall_quick_action(self.manifest, home=home))

    def test_build_document_types_plist(self) -> None:
        extra = build_document_types_plist(self.manifest)
        doc_types = extra["CFBundleDocumentTypes"]
        assert isinstance(doc_types, list)
        self.assertEqual(doc_types[0]["CFBundleTypeExtensions"], ["pdf", "docx", "txt"])
        self.assertEqual(
            doc_types[0]["LSItemContentTypes"],
            [
                "com.adobe.pdf",
                "org.openxmlformats.wordprocessingml.document",
                "public.plain-text",
            ],
        )

        folder_manifest = pak_manifest.load_manifest(
            write_document(self.client, client_document())
        )
        self.assertEqual(build_document_types_plist(folder_manifest), {})

    def test_swap_failure_restores_previous_bundle_and_cleans_staging(self) -> None:
        with (
            mock.patch.object(
                pak_quick_action.os, "rename", side_effect=OSError("fresh fail")
            ),
            self.assertRaises(OSError),
        ):
            install_quick_action(self.manifest, services_dir=self.services)
        self.assertEqual(list(self.services.iterdir()), [])

        workflow = install_quick_action(self.manifest, services_dir=self.services)
        sentinel = workflow / "Contents" / "keep.txt"
        sentinel.write_bytes(b"keep")

        real_rename = pak_quick_action.os.rename
        calls = 0

        def fail_second_rename(src: object, dst: object) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated rename failure")
            real_rename(src, dst)  # type: ignore[arg-type]

        with (
            mock.patch.object(
                pak_quick_action.os, "rename", side_effect=fail_second_rename
            ),
            self.assertRaises(OSError),
        ):
            install_quick_action(self.manifest, services_dir=self.services)
        self.assertTrue(sentinel.is_file())

    def test_staging_failure_cleans_partial_folder(self) -> None:
        with (
            mock.patch.object(
                pak_quick_action.atomic_write,
                "replace_bytes",
                side_effect=OSError("disk full"),
            ),
            self.assertRaises(OSError),
        ):
            install_quick_action(self.manifest, services_dir=self.services)
        self.assertEqual(list(self.services.iterdir()), [])

    def test_set_aside_refuses_swapped_non_kit_bundle(self) -> None:
        install_quick_action(self.manifest, services_dir=self.services)
        with (
            mock.patch.object(
                pak_quick_action, "is_kit_bundle", side_effect=[True, False]
            ),
            self.assertRaises(QuickActionError),
        ):
            install_quick_action(self.manifest, services_dir=self.services)

    def test_cli_modes_install_and_uninstall_quick_action(self) -> None:
        kit = make_install_kit(self)
        write_document(kit.manifest_path.parent, _file_manifest_doc())
        rc = page_app_kit.main(
            ["--mode", "install-quick-action"],
            manifest=kit.manifest_path,
            entry=kit.entry,
            home=kit.base.home,
            host=kit.host,
        )
        self.assertEqual(rc, 0)
        self.assertIn("installed quick action", kit.output())
        rc = page_app_kit.main(
            ["--mode", "uninstall-quick-action"],
            manifest=kit.manifest_path,
            entry=kit.entry,
            home=kit.base.home,
            host=kit.host,
        )
        self.assertEqual(rc, 0)
        self.assertIn("removed quick action", kit.output())
        rc = page_app_kit.main(
            ["--mode", "uninstall-quick-action"],
            manifest=kit.manifest_path,
            entry=kit.entry,
            home=kit.base.home,
            host=kit.host,
        )
        self.assertEqual(rc, 0)
        self.assertIn("no quick action installed", kit.output())

    def test_cli_modes_return_refused_when_quick_action_missing(self) -> None:
        kit = make_install_kit(self)
        rc = page_app_kit.main(
            ["--mode", "install-quick-action"],
            manifest=kit.manifest_path,
            entry=kit.entry,
            home=kit.base.home,
            host=kit.host,
        )
        self.assertEqual(rc, 2)
        rc = page_app_kit.main(
            ["--mode", "uninstall-quick-action"],
            manifest=kit.manifest_path,
            entry=kit.entry,
            home=kit.base.home,
            host=kit.host,
        )
        self.assertEqual(rc, 2)

    @given(st.binary(max_size=256))
    def test_fuzz_carries_marker(self, raw: bytes) -> None:
        self.assertIsInstance(carries_marker(raw), bool)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
