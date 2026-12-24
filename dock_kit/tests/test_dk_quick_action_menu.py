"""dk_quick_action: what puts the action in Finder's Quick Actions submenu, and the hint.

A service entry with an icon name is listed as a Finder Quick Action rather than under
Services alone; macOS starts such an action switched off, so install tells the person how
to switch it on once. A drawn menu image rides in the bundle's Resources under
Automator's template name, so the menu tints it. Every bundle here is built in memory or
installed under a temporary home; nothing reaches the real one.
"""

from __future__ import annotations

import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_state  # noqa: E402, F401 - puts src/ and atomic_write on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402 - shared fixture
import dk_quick_action  # noqa: E402 - on sys.path once _dk_state is imported


class QuickActionsMenuTests(ManifestCase):
    """The service entry carries the two keys that list it under Quick Actions."""

    def test_the_service_names_an_icon_and_a_background(self) -> None:
        manifest = self.load(sample_document())
        files = dk_quick_action.build_workflow(manifest, ["/usr/bin/python3", "/e.py"])
        info: dict[str, Any] = plistlib.loads(files[dk_quick_action.INFO_PLIST])
        (service,) = info["NSServices"]
        self.assertEqual(service["NSIconName"], "NSActionTemplate")
        self.assertEqual(service["NSBackgroundColorName"], "background")


#: Stand-in bytes for a drawn menu image; the bundle carries them unread.
_IMAGE = b"\x89PNG invented menu image\n"


class MenuImageTests(ManifestCase):
    """A drawn menu image goes into Resources and the service names it, as a template."""

    def files(self, menu_image: bytes | None) -> dict[str, bytes]:
        """The sample's bundle files, built with *menu_image*."""
        manifest = self.load(sample_document())
        return dk_quick_action.build_workflow(
            manifest, ["/usr/bin/python3", "/e.py"], menu_image=menu_image
        )

    def service(self, files: dict[str, bytes]) -> dict[str, Any]:
        """The one service entry in *files*' Info.plist."""
        info: dict[str, Any] = plistlib.loads(files[dk_quick_action.INFO_PLIST])
        (service,) = info["NSServices"]
        return dict(service)

    def test_the_names_are_automator_s_template_form(self) -> None:
        self.assertEqual(
            dk_quick_action.CUSTOM_IMAGE_NAME, "workflowCustomImageTemplate"
        )
        self.assertEqual(
            dk_quick_action.CUSTOM_IMAGE_FILE,
            "Contents/Resources/workflowCustomImageTemplate.png",
        )
        self.assertEqual(dk_quick_action.MENU_IMAGE_PX, 36)

    def test_a_menu_image_is_written_to_resources(self) -> None:
        files = self.files(_IMAGE)
        self.assertEqual(files[dk_quick_action.CUSTOM_IMAGE_FILE], _IMAGE)

    def test_a_menu_image_names_the_custom_icon(self) -> None:
        service = self.service(self.files(_IMAGE))
        self.assertEqual(service["NSIconName"], "workflowCustomImageTemplate")

    def test_without_a_menu_image_the_system_icon_stays(self) -> None:
        files = self.files(None)
        self.assertNotIn(dk_quick_action.CUSTOM_IMAGE_FILE, files)
        self.assertEqual(self.service(files)["NSIconName"], "NSActionTemplate")

    def test_install_writes_the_menu_image_into_the_bundle(self) -> None:
        manifest = self.load(sample_document())
        with tempfile.TemporaryDirectory() as folder:
            bundle = dk_quick_action.install(
                manifest, ["/usr/bin/python3", "/e.py"], Path(folder), menu_image=_IMAGE
            )
            written = (bundle / dk_quick_action.CUSTOM_IMAGE_FILE).read_bytes()
        self.assertEqual(written, _IMAGE)


class EnableHintTests(ManifestCase):
    """The one line install prints, naming what to right-click and what to tick."""

    def hint(self, folders: bool, extensions: list[str]) -> str:
        """The hint for the sample manifest accepting *folders* and *extensions*."""
        accepts = {"folders": folders, "extensions": extensions}
        return dk_quick_action.enable_hint(self.load(sample_document(accepts=accepts)))

    def test_a_folder_tool(self) -> None:
        self.assertEqual(
            self.hint(True, []),
            "enable it once: right-click a folder > Quick Actions > Customize…,"
            ' and tick "Find lyrics"; the tick is kept across reinstalls under the'
            " same title",
        )

    def test_a_file_tool_names_its_extensions(self) -> None:
        self.assertIn(
            "right-click a .mp3 or .m4a file >", self.hint(False, [".mp3", ".m4a"])
        )

    def test_a_tool_taking_both(self) -> None:
        self.assertIn(
            "right-click a folder or a .mp3 file >", self.hint(True, [".mp3"])
        )

    def test_it_is_one_line(self) -> None:
        self.assertNotIn("\n", self.hint(True, [".mp3"]))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
