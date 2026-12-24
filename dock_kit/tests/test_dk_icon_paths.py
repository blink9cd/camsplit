"""dk_view_spec: an `app` icon path that is a symlink, too long, or a loop, kept or refused.

Every link and icon is written into a temporary folder, and nothing outside it is read.
The suite imports no property-test library, so it also runs on the oldest interpreter the
kit supports, where `Path.is_file` raises on a name too long and `Path.resolve` on a loop.
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import ManifestCase  # noqa: E402
from _dk_phase2_fixtures import APP, write_icons  # noqa: E402
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_fixtures is imported

#: Longer than any one path part the file system takes.
_TOO_LONG = "a" * 300


def _app_with_icon(icon: str) -> dict[str, Any]:
    """A deep copy of APP whose `icon` is *icon*."""
    app = copy.deepcopy(APP)
    app["icon"] = icon
    return app


class IconPathTests(ManifestCase):
    """An icon path resolves inside the manifest's folder, or is a ManifestError."""

    def setUp(self) -> None:
        super().setUp()
        write_icons(self.tool_dir)

    def refused_icon(self, icon: str) -> str:
        """The message an `app` whose icon is *icon* is refused with."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_view_spec.parse_app(_app_with_icon(icon), self.tool_dir)
        return str(caught.exception)

    def test_a_link_pointing_outside_is_refused(self) -> None:
        outside = self.root / "outside.svg"
        outside.write_text("<svg/>", encoding="utf-8", newline="\n")
        (self.tool_dir / "out.svg").symlink_to(outside)
        self.assertIn("app.icon must be inside", self.refused_icon("./out.svg"))

    def test_a_link_pointing_inside_is_kept_as_its_target(self) -> None:
        target = self.tool_dir / "icon" / "app-icon.svg"
        (self.tool_dir / "linked.svg").symlink_to(target)
        app = dk_view_spec.parse_app(_app_with_icon("./linked.svg"), self.tool_dir)
        self.assertEqual(app.icon, target.resolve())

    def test_a_link_loop_is_refused(self) -> None:
        loop = self.tool_dir / "loop.svg"
        loop.symlink_to(loop)
        message = self.refused_icon("./loop.svg")
        self.assertIn("app.icon", message)
        self.assertNotIn(str(self.tool_dir), message)

    def test_a_name_too_long_is_refused(self) -> None:
        message = self.refused_icon(_TOO_LONG)
        self.assertIn("app.icon", message)
        self.assertNotIn(str(self.tool_dir), message)

    def test_a_manifest_naming_one_is_refused(self) -> None:
        document = {
            "name": "tool",
            "action_title": "Run",
            "accepts": {"folders": True, "extensions": []},
            "actions": {
                "run": {
                    "label": "Run",
                    "command": ["{item}"],
                    "timeout_seconds": 1,
                    "summary": {"pattern": "^x", "sums": {}, "template": "x"},
                }
            },
            "app": _app_with_icon(_TOO_LONG),
        }
        self.assertIn("app.icon", self.refused(document))


class UnresolvableTests(ManifestCase):
    """Whichever check raises, the refusal names the field and the error type, no path."""

    def setUp(self) -> None:
        super().setUp()
        write_icons(self.tool_dir)

    def refused_with(self, method: str, error: Exception) -> str:
        """The message the icon is refused with when Path.*method* raises *error*."""
        with mock.patch.object(dk_view_spec.Path, method, side_effect=error):
            with self.assertRaises(dk_manifest.ManifestError) as caught:
                dk_view_spec.parse_app(copy.deepcopy(APP), self.tool_dir)
        return str(caught.exception)

    def test_resolve_raising_a_runtime_error(self) -> None:
        message = self.refused_with("resolve", RuntimeError("loop"))
        self.assertEqual(message, "app.icon cannot be resolved: RuntimeError")

    def test_is_file_raising_an_os_error(self) -> None:
        message = self.refused_with("is_file", OSError(63, "too long", "/secret"))
        self.assertEqual(message, "app.icon cannot be resolved: OSError")


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
