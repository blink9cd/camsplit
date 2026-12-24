"""Tests for camsplit's PageAppLive review app entry and manifest."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import app  # noqa: E402 - beside this file


class AppEntryTest(unittest.TestCase):
    """Manifest validation and entry dispatch for the PageAppLive review app."""

    def test_check_manifest_succeeds_and_names_actions(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = app.main(["--mode", "check-manifest"])
        self.assertEqual(code, 0)
        text = buf.getvalue()
        self.assertIn("camsplit-review", text)
        self.assertIn("Camsplit Review", text)
        for action in ("load-run", "update-plan", "cut-plan", "doctor", "setup-models"):
            self.assertIn(action, text)

    def test_manifest_declares_doctor_action_and_web_include(self) -> None:
        doc = json.loads(app.MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(doc["doctor_action"], "doctor")
        self.assertEqual(doc["web_include"], ["index.html", "css", "js"])

    def test_find_library_takes_the_kit_at_the_root(self) -> None:
        found = app.find_library(Path(app.__file__).resolve(), "page_app_kit")
        self.assertEqual(found, _HERE.parent / "page_app_kit")

    def test_find_library_never_takes_a_kit_above_the_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "page_app_kit"
            planted.mkdir()
            (planted / "page_app_kit.py").write_text("", encoding="utf-8", newline="\n")
            start = Path(tmp) / "project" / "app" / "app.py"
            with (
                mock.patch("sys.stderr", io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                app.find_library(start, "page_app_kit")
        self.assertEqual(caught.exception.code, app.EXIT_COULD_NOT_RUN)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
