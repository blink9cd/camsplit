"""dk_status: the Choose button's label, printed only when the manifest's `app` names one.

The key is left out, not printed as null, when the manifest has none, so the status of
an app without one keeps the shape it had before the key existed. The app's fixture
holding the key is in ``app/Tests/DockCoreTests/Fixtures``.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import write_manifest  # noqa: E402 - puts the kit on the path
from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
from _dk_state import StateCase  # noqa: E402 - a temporary home
from _dk_shape import app_fixture, json_kind  # noqa: E402 - beside this file
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_status  # noqa: E402 - on sys.path once _dk_seams is imported

#: A label the manifest names, with the ellipsis character.
_LABEL = "Choose Albums…"


class ChooseLabelTest(StateCase):
    """A manifest with an `app` section, with and without `choose_label`."""

    def setUp(self) -> None:
        super().setUp()
        self.tool = self.home / "tool" / "dock"
        self.tool.mkdir(parents=True)
        write_icons(self.tool)

    def status(self, document: dict[str, Any]) -> dict[str, Any]:
        """The status for *document*, written as the manifest, through a JSON round trip."""
        path = self.tool / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        manifest = dk_manifest.load_manifest(path)
        state = dk_spool.state_dir(manifest.name, self.home)
        return dict(
            json.loads(json.dumps(dk_status.status_document(manifest, state, 5)))
        )

    def test_no_key_without_one(self) -> None:
        self.assertNotIn("choose_label", self.status(phase2_document()))

    def test_no_key_without_an_app(self) -> None:
        manifest = dk_manifest.load_manifest(
            write_manifest(self.home / "bare" / "dock")
        )
        state = dk_spool.state_dir(manifest.name, self.home)
        self.assertNotIn("choose_label", dk_status.status_document(manifest, state, 5))

    def test_the_label_follows_the_help_line(self) -> None:
        document = phase2_document()
        document["app"]["choose_label"] = _LABEL
        printed = self.status(document)
        self.assertEqual(printed["choose_label"], _LABEL)
        keys = list(printed)
        self.assertEqual(keys.index("choose_label"), keys.index("help_line") + 1)
        # The app's fixture holding the key holds it as the same JSON kind.
        fixture = app_fixture("status-pictures.json")
        self.assertEqual(
            json_kind(printed["choose_label"]), json_kind(fixture["choose_label"])
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
