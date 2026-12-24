"""dk_ask: the question a large drop raises, and what counts as a yes."""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its libraries on sys.path
import dk_ask  # noqa: E402 - on sys.path once _dk_seams is imported


class ConfirmTest(unittest.TestCase):
    """confirm is True only when the dialog ran and Queue was chosen."""

    def test_exit_zero_is_a_yes_and_anything_else_a_no(self) -> None:
        for code, answer in ((0, True), (1, False), (-9, False)):
            with self.subTest(code=code):
                self.assertIs(
                    dk_ask.confirm("Tool", "Queue 60 files?", lambda _argv: code),
                    answer,
                )

    def test_a_dialog_that_cannot_run_is_a_no(self) -> None:
        for error in (
            FileNotFoundError("osascript"),
            ValueError("NUL"),
            subprocess.TimeoutExpired("osascript", 1),
        ):

            def fail(_argv: Sequence[str], error: Exception = error) -> int:
                raise error

            with self.subTest(error=error):
                self.assertFalse(dk_ask.confirm("Tool", "Queue 60 files?", fail))

    def test_the_default_answer_is_no(self) -> None:
        self.assertFalse(dk_ask.confirm("Tool", "Queue?", dk_ask.decline))

    def test_the_words_are_argv_items_never_script(self) -> None:
        hostile = '" & (do shell script "x") & "\n-e'
        argv = dk_ask.dialog_argv(hostile, hostile)
        cleaned = hostile.replace("\n", "")
        self.assertEqual(argv[-3:], ["--", cleaned, cleaned])
        self.assertNotIn("do shell script", "".join(argv[:-2]))

    def test_no_answer_in_time_is_a_no_and_so_is_the_return_key(self) -> None:
        script = "\n".join(dk_ask.dialog_argv("Tool", "Queue?"))
        self.assertIn(f"giving up after {dk_ask.ANSWER_SECONDS}", script)
        self.assertIn("if gave up of answer then error number -128", script)
        self.assertIn('default button "Cancel" cancel button "Cancel"', script)
        self.assertGreater(dk_ask.TIMEOUT_S, dk_ask.ANSWER_SECONDS)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
