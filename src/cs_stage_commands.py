"""The stage commands, each kept with its options in its own module, registered in one call.

`camsplit.py` sits near its file-length cap, so it imports this one module and makes one
call, however many stage commands there are: a new stage adds its register call here,
not there. Each command module's `register` adds its parser and options, so the options
stay beside the command that reads them.
"""

from __future__ import annotations

import argparse

import cs_clean_cli
import cs_compare_cli
import cs_compile_cli
import cs_keep_cli
import cs_recategorize_cli
import cs_reclock_cli


def register_stage_commands[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add every stage command; `tool_version` is recorded in each one's record."""
    cs_compare_cli.register(commands, tool_version=tool_version)
    cs_clean_cli.register(commands, tool_version=tool_version)
    cs_compile_cli.register(commands, tool_version=tool_version)
    cs_keep_cli.register(commands, tool_version=tool_version)
    cs_recategorize_cli.register(commands, tool_version=tool_version)
    cs_reclock_cli.register(commands, tool_version=tool_version)
