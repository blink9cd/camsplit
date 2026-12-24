"""Split the dock's settings argv between camsplit's `split` and `categorize`.

The Dock app hands every setting the owner set as one flat argv, in declaration order.
Each camsplit option belongs to exactly one of the two commands, so the argv is walked
left to right and each option, with its value when it takes one, goes to the command
that owns it, joined as one `--option=value` part. `--work` is taken out, since the
runner passes it to both and checks it first. The option tables are read from
camsplit's own parser, so they never restate it.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

#: The options the runner supplies itself: never a setting of either command.
APP_SUPPLIED: Final = frozenset(
    {
        "--input",
        "--input-dir",
        "--recursive",
        "--work",
        "--clips-dir",
        "--plan",
        "--splits",
        "--progress-lines",
    }
)
#: The work folder's option, the one setting both commands get.
WORK_OPTION: Final = "--work"
#: The dock's own option enabling `camsplit clean` between `split` and `categorize`.
CLEAN_OPTION: Final = "--dock-clean"
CLEAN_MODES: Final = frozenset({"video", "video+audio"})
#: The two commands the job runs, in the order the tables are returned.
COMMANDS: Final = ("split", "categorize")


class UsageError(ValueError):
    """The settings argv holds an option neither command takes, or lacks a value."""


class Routed(NamedTuple):
    """The work folder, each command's settings argv, and optional clean mode."""

    work: Path | None
    split: list[str]
    categorize: list[str]
    clean: str | None = None


def option_table(parser: argparse.ArgumentParser) -> dict[str, int]:
    """Each option string of *parser*, help and app-supplied ones left out, to 0 or 1.

    The number is its value count: an action taking no argument (a `store_true` or `store_const` flag) counts 0; every
    other counts 1, its value being the next argv part.
    """
    table: dict[str, int] = {}
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        for option in action.option_strings:
            if option not in APP_SUPPLIED:
                table[option] = 0 if action.nargs == 0 else 1
    return table


def command_tables(
    parser: argparse.ArgumentParser,
) -> tuple[dict[str, int], dict[str, int]]:
    """The option tables of *parser*'s `split` and `categorize` subcommands."""
    [commands] = [
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    ]
    split, categorize = (option_table(commands.choices[name]) for name in COMMANDS)
    return split, categorize


def _value(argv: Sequence[str], index: int) -> str:
    """The part after `argv[index]`, taken whole; UsageError when there is none."""
    if index + 1 >= len(argv):
        raise UsageError(f"setting argv: {argv[index]} needs a value")
    return argv[index + 1]


def _owner(
    option: str, split: Mapping[str, int], categorize: Mapping[str, int]
) -> tuple[str, int]:
    """The command that owns *option*, and its value count; UsageError unless exactly one."""
    owners = [
        (name, table[option])
        for name, table in zip(COMMANDS, (split, categorize), strict=True)
        if option in table
    ]
    if not owners:
        raise UsageError(f"setting argv: {option} is no option of either command")
    if len(owners) > 1:
        raise UsageError(f"setting argv: {option} is an option of both commands")
    return owners[0]


def route(
    argv: Sequence[str], split: Mapping[str, int], categorize: Mapping[str, int]
) -> Routed:
    """Walk *argv* left to right, giving each option and its value to its command.

    A value is the next part whatever it looks like, and it goes on as one
    `--option=value` part: argparse takes everything after the `=` as the value, so a
    value starting with `-` is never read as an option by camsplit either. Raises
    UsageError on an unknown option or a missing value.
    """
    work: Path | None = None
    clean: str | None = None
    parts: dict[str, list[str]] = {name: [] for name in COMMANDS}
    index = 0
    while index < len(argv):
        option = argv[index]
        if option == WORK_OPTION:
            work = Path(_value(argv, index))
            index += 2
            continue
        if option == CLEAN_OPTION:
            mode = _value(argv, index)
            if mode not in CLEAN_MODES:
                raise UsageError(f"setting argv: unknown clean mode {mode!r}")
            clean = mode
            index += 2
            continue
        name, count = _owner(option, split, categorize)
        parts[name].append(f"{option}={_value(argv, index)}" if count else option)
        index += 1 + count
    return Routed(work, parts["split"], parts["categorize"], clean)
