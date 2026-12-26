"""Wave 2 hardening tests for `sa_notarize` (AGT-13)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as _fx  # noqa: E402, F401 - puts src/ and shared libs on sys.path
import sa_notarize  # noqa: E402 - on sys.path once _app_fixtures is imported


class NotarizeHardeningTest(unittest.TestCase):
    """AGT-13: pinned absolute system tool paths and RecursionError guard."""

    def test_system_tool_paths_are_absolute(self) -> None:
        self.assertEqual(getattr(sa_notarize, "_DITTO", None), "/usr/bin/ditto")
        self.assertEqual(getattr(sa_notarize, "_XCRUN", None), "/usr/bin/xcrun")
        self.assertEqual(getattr(sa_notarize, "_SPCTL", None), "/usr/sbin/spctl")

    def test_parse_json_object_catches_recursion_error(self) -> None:
        with mock.patch.object(
            sa_notarize.json, "loads", side_effect=RecursionError("too deep")
        ):
            self.assertIsNone(sa_notarize._parse_json_object("{}"))


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
