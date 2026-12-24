"""Tests for cs_errors: each error's exit code and its place in the hierarchy."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_errors  # noqa: E402 - import follows the sys.path bootstrap above


class ExitCodeTests(unittest.TestCase):
    def test_each_error_carries_its_exit_code(self) -> None:
        expected = {
            cs_errors.CamsplitError: 1,
            cs_errors.UsageError: 2,
            cs_errors.MissingToolError: 2,
            cs_errors.InputError: 2,
            cs_errors.InputChangedError: 1,
            cs_errors.ProcessError: 1,
            cs_errors.ServiceError: 1,
        }
        for cls, code in expected.items():
            with self.subTest(cls=cls.__name__):
                self.assertEqual(cls("x").exit_code, code)
                self.assertTrue(issubclass(cls, cs_errors.CamsplitError))

    def test_input_changed_is_an_input_error_exiting_1(self) -> None:
        error = cs_errors.InputChangedError("input changed")
        self.assertIsInstance(error, cs_errors.InputError)
        self.assertEqual(error.exit_code, 1)

    def test_a_service_error_is_a_process_error(self) -> None:
        self.assertTrue(issubclass(cs_errors.ServiceError, cs_errors.ProcessError))


if __name__ == "__main__":
    unittest.main()
