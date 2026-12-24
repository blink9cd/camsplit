"""app_plist: info_plist's `ui_element` option, and app_bundle's re-export of it.

Every name is invented (`_app_fixtures.InventedSpec`), and nothing touches the disk.
"""

from __future__ import annotations

import plistlib
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_plist  # noqa: E402 - on sys.path once _app_fixtures is imported

#: An invented Automation prompt.
_PROMPT = "Invented Example reads an invented thing."
#: The key a menu-bar app sets and a regular Dock app leaves out.
_UI_ELEMENT_KEY = "LSUIElement"


class UiElementTest(unittest.TestCase):
    """A menu-bar app by default; a regular Dock app, with no LSUIElement key, on request."""

    def setUp(self) -> None:
        self.bundle_info = fx.InventedSpec()

    def plist(
        self, *, ui_element: bool = True, extra: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        """The loaded property list info_plist writes with `ui_element` and `extra`."""
        raw = app_plist.info_plist(
            self.bundle_info,
            automation_prompt=_PROMPT,
            ui_element=ui_element,
            extra={} if extra is None else extra,
        )
        loaded: dict[str, object] = plistlib.loads(raw)
        return loaded

    def test_the_default_marks_a_menu_bar_app(self) -> None:
        self.assertIs(self.plist()[_UI_ELEMENT_KEY], True)

    def test_ui_element_true_is_the_default(self) -> None:
        self.assertEqual(
            app_plist.info_plist(self.bundle_info, ui_element=True),
            app_plist.info_plist(self.bundle_info),
        )

    def test_a_dock_app_omits_the_key_rather_than_writing_false(self) -> None:
        self.assertNotIn(_UI_ELEMENT_KEY, self.plist(ui_element=False))

    def test_a_dock_app_keeps_every_other_key(self) -> None:
        menu_bar = self.plist()
        del menu_bar[_UI_ELEMENT_KEY]
        self.assertEqual(self.plist(ui_element=False), menu_bar)

    def test_extra_still_wins_over_a_dock_app(self) -> None:
        # extra is merged last, so a caller can still state the key by hand.
        loaded = self.plist(ui_element=False, extra={_UI_ELEMENT_KEY: False})
        self.assertIs(loaded[_UI_ELEMENT_KEY], False)


class ReExportTest(unittest.TestCase):
    """app_bundle's callers keep reaching the same function and floor."""

    def test_app_bundle_re_exports_info_plist(self) -> None:
        self.assertIs(app_bundle.info_plist, app_plist.info_plist)

    def test_app_bundle_re_exports_the_minimum_system(self) -> None:
        self.assertEqual(app_bundle.MINIMUM_SYSTEM, app_plist.MINIMUM_SYSTEM)


if __name__ == "__main__":
    unittest.main()
