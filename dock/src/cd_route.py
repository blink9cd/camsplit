"""Split the dock's settings argv between camsplit's `split`, `clean`, `categorize`, and `keep`.

The Dock app hands every setting the owner set as one flat argv, in declaration order.
Each camsplit option belongs to exactly one of the two commands, so the argv is walked
left to right and each option, with its value when it takes one, goes to the command
that owns it, joined as one `--option=value` part. `--work` is taken out, since the
runner passes it to both and checks it first. Dock-only options configure `clean`, `keep`,
and decoupled `resume` scope; Encoding `--crf` and `--preset` also forward into
`clean_args` so `clean` honors them.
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
        "--use-latest-signals",
        "--date-overrides",
        "--reset-years",
        "--clean-names",
        "--separate-notes",
        "--progress-lines",
        "--no-clean",
    }
)
#: The work folder's option, the one setting both commands get.
WORK_OPTION: Final = "--work"
#: The dock's own option configuring `camsplit clean` between `split` and `categorize`.
CLEAN_OPTION: Final = "--dock-clean"
CLEAN_MODES: Final = frozenset({"off", "video", "video+audio"})
DEFAULT_CLEAN_MODE: Final = "video+audio"
#: Dock-only options forwarded to `clean`, `keep`, or resume scoping.
CLEAN_DEINTERLACE_OPT: Final = "--dock-deinterlace"
CLEAN_BAND_LINES_OPT: Final = "--dock-band-lines"
CLEAN_CHROMA_SHIFT_OPT: Final = "--dock-chroma-shift"
CLEAN_DENOISE_OPT: Final = "--dock-denoise"
KEEP_DEST_OPT: Final = "--dock-keep-dest"
KEEP_NO_RETIRE_OPT: Final = "--dock-no-retire"
RESUME_SCOPE_OPT: Final = "--dock-resume-scope"
RESUME_SCOPES: Final = frozenset({"both", "split", "categorize"})
DOCK_OPTIONS: Final = frozenset(
    {
        WORK_OPTION,
        CLEAN_OPTION,
        CLEAN_DEINTERLACE_OPT,
        CLEAN_BAND_LINES_OPT,
        CLEAN_CHROMA_SHIFT_OPT,
        CLEAN_DENOISE_OPT,
        KEEP_DEST_OPT,
        KEEP_NO_RETIRE_OPT,
        RESUME_SCOPE_OPT,
    }
)
_CLEAN_VALUE_MAP: Final[dict[str, str]] = {
    CLEAN_DEINTERLACE_OPT: "--deinterlace",
    CLEAN_BAND_LINES_OPT: "--band-lines",
    CLEAN_CHROMA_SHIFT_OPT: "--chroma-shift",
    CLEAN_DENOISE_OPT: "--denoise",
}
_ENCODE_CLEAN_OPTS: Final = ("--crf", "--preset")
#: Flags accepted by both commands that the dock forwards to both when enabled.
SHARED_FLAGS: Final = frozenset({"--resume"})
#: The two commands the job runs, in the order the tables are returned.
COMMANDS: Final = ("split", "categorize")


class UsageError(ValueError):
    """The settings argv holds an option neither command takes, or lacks a value."""


class Routed(NamedTuple):
    """The work folder, command argvs, clean settings, keep target, and resume scope."""

    work: Path | None
    split: list[str]
    categorize: list[str]
    clean: str | None = DEFAULT_CLEAN_MODE
    clean_args: tuple[str, ...] = ()
    keep_dest: Path | None = None
    keep_retire: bool = True
    resume_scope: str = "both"


def option_table(parser: argparse.ArgumentParser) -> dict[str, int]:
    """Each option string of *parser*, help and app-supplied ones left out, to 0 or 1."""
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


def replan_options(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Option flags accepted by *parser*'s `replan` subcommand, excluding `--signals` and `--work`."""
    [commands] = [
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    ]
    return frozenset(option_table(commands.choices["replan"])) - {
        "--signals",
        "--work",
    }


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
    """Walk *argv* left to right, giving each option and its value to its command."""
    work: Path | None = None
    clean: str | None = DEFAULT_CLEAN_MODE
    clean_map: dict[str, str] = {}
    keep_dest: Path | None = None
    keep_retire = True
    resume_scope = "both"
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
            clean = None if mode == "off" else mode
            index += 2
            continue
        if option in _CLEAN_VALUE_MAP:
            clean_map[_CLEAN_VALUE_MAP[option]] = _value(argv, index)
            index += 2
            continue
        if option == KEEP_DEST_OPT:
            keep_dest = Path(_value(argv, index))
            index += 2
            continue
        if option == KEEP_NO_RETIRE_OPT:
            keep_retire = False
            index += 1
            continue
        if option == RESUME_SCOPE_OPT:
            scope = _value(argv, index)
            if scope not in RESUME_SCOPES:
                raise UsageError(f"setting argv: unknown resume scope {scope!r}")
            resume_scope = scope
            index += 2
            continue
        if option in SHARED_FLAGS:
            for target in COMMANDS:
                parts[target].append(option)
            index += 1
            continue
        name, count = _owner(option, split, categorize)
        if count:
            val = _value(argv, index)
            parts[name].append(f"{option}={val}")
            if option in _ENCODE_CLEAN_OPTS:
                clean_map[option] = val
        else:
            parts[name].append(option)
        index += 1 + count
    ordered_clean_keys = (
        "--deinterlace",
        "--band-lines",
        "--chroma-shift",
        "--denoise",
        "--crf",
        "--preset",
    )
    clean_args = tuple(
        f"{key}={clean_map[key]}" for key in ordered_clean_keys if key in clean_map
    )
    return Routed(
        work,
        parts["split"],
        parts["categorize"],
        clean,
        clean_args,
        keep_dest,
        keep_retire,
        resume_scope,
    )
