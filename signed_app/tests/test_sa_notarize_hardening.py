"""Hardening tests for `sa_notarize`."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as _fx  # noqa: E402, F401 - puts src/ and shared libs on sys.path
import sa_notarize  # noqa: E402 - on sys.path once _app_fixtures is imported


class NotarizeHardeningTest(unittest.TestCase):
    """Pinned absolute system tool paths and RecursionError guard."""

    def test_system_tool_paths_are_absolute(self) -> None:
        self.assertEqual(getattr(sa_notarize, "_DITTO", None), "/usr/bin/ditto")
        self.assertEqual(getattr(sa_notarize, "_XCRUN", None), "/usr/bin/xcrun")
        self.assertEqual(getattr(sa_notarize, "_SPCTL", None), "/usr/sbin/spctl")

    def test_parse_json_object_catches_recursion_error(self) -> None:
        with mock.patch.object(
            sa_notarize.json, "loads", side_effect=RecursionError("too deep")
        ):
            self.assertIsNone(sa_notarize._parse_json_object("{}"))

    def test_read_regular_and_hash_enforces_size_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "release.zip"
            big.write_bytes(b"x" * 32)
            with (
                mock.patch.object(sa_notarize, "_MAX_ARCHIVE_BYTES", 16),
                self.assertRaisesRegex(OSError, "exceeds 16 bytes"),
            ):
                sa_notarize._read_regular_and_hash(big)

    def test_resolve_work_dir_terminates_when_no_ancestor_exists(self) -> None:
        with (
            mock.patch.object(sa_notarize.os.path, "lexists", return_value=False),
            mock.patch.object(
                sa_notarize,
                "require_signable_folder",
                side_effect=sa_notarize.Refused("root"),
            ) as check_mock,
            self.assertRaises(sa_notarize.Refused),
        ):
            sa_notarize._resolve_work_dir(Path("/nonexistent/a/b"), Path("/opt/fake"))
        root_passed = check_mock.call_args.args[0]
        self.assertEqual(root_passed.parent, root_passed)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
