"""Tests for cs_stage_commands: each stage command is registered and routed to its runner.

Each command's own options are its own suite's to check, so a new option there never
breaks this one.
"""

from __future__ import annotations

import argparse
import functools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_clean_cli  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_cli  # noqa: E402 - same bootstrap
import cs_compile_cli  # noqa: E402 - same bootstrap
import cs_keep_cli  # noqa: E402 - same bootstrap
import cs_recategorize_cli  # noqa: E402 - same bootstrap
import cs_reclock_cli  # noqa: E402 - same bootstrap
import cs_stage_commands  # noqa: E402 - same bootstrap

#: Each stage command, and the runner it must hand its parsed options to.
RUNNERS = {
    "compare": cs_compare_cli.run_compare,
    "clean": cs_clean_cli.run_clean,
    "compile": cs_compile_cli.run_compile,
    "keep": cs_keep_cli.run_keep,
    "recategorize": cs_recategorize_cli.run_recategorize,
    "reclock": cs_reclock_cli.run_reclock,
}


def _registered(tool_version: str = "9.9.9") -> dict[str, argparse.ArgumentParser]:
    """The command parsers register_stage_commands adds to a fresh parser."""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    cs_stage_commands.register_stage_commands(commands, tool_version=tool_version)
    return dict(commands.choices)


class RegisterStageCommandsTests(unittest.TestCase):
    def test_every_stage_command_is_registered(self) -> None:
        self.assertEqual(set(_registered()), set(RUNNERS))

    def test_each_runs_its_runner_with_the_tool_version_it_was_given(self) -> None:
        registered = _registered("1.2.3")
        for name, runner in RUNNERS.items():
            with self.subTest(command=name):
                handler = registered[name].get_default("handler")
                self.assertIsInstance(handler, functools.partial)
                self.assertIs(handler.func, runner)
                self.assertEqual(handler.keywords, {"tool_version": "1.2.3"})


if __name__ == "__main__":
    unittest.main()
