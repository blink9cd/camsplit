"""The `keep` command: its parser, options, and runner.

Copies chosen clips, categorized folders, or run outputs out of a work area into a
destination folder without overwriting, then writes `.scratch-done` at the work area root
unless `--no-retire` is given.
"""

from __future__ import annotations

import argparse
import functools
import sys
from pathlib import Path
from typing import Final

import cs_commands
import cs_keep
from cs_names import printable

HELP: Final = (
    "copy chosen work outputs into a destination folder and retire the work area"
)
DESCRIPTION: Final = (
    "Copy one or more chosen clip, categorized, or run files or folders out of a "
    "camsplit work area into a destination folder, preserving their relative paths "
    "under --work. Refuses before writing anything if any target file already exists "
    "or if any source escapes --work or follows a symlink."
)
EPILOG: Final = (
    "Prerequisites: none beyond Python. On success, writes .scratch-done at --work's "
    "root so the work area may be retired once idle; pass --no-retire to skip writing "
    "the marker."
)


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `keep` to `commands`."""
    keep_parser = commands.add_parser(
        "keep",
        help=HELP,
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )
    keep_parser.add_argument(
        "--work",
        type=Path,
        required=True,
        metavar="DIR",
        help="root of the camsplit work area",
    )
    keep_parser.add_argument(
        "--from",
        dest="sources",
        type=Path,
        action="append",
        required=True,
        metavar="PATH",
        help="chosen file or folder inside --work to keep; repeat for more",
    )
    keep_parser.add_argument(
        "--dest",
        type=Path,
        required=True,
        metavar="DIR",
        help="destination folder where keepers are copied",
    )
    keep_parser.add_argument(
        "--no-retire",
        action="store_true",
        default=False,
        help="copy keepers without writing .scratch-done at --work's root",
    )
    keep_parser.set_defaults(
        handler=functools.partial(run_keep, tool_version=tool_version)
    )


def run_keep(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `keep`: copy chosen files, retire unless --no-retire, and report on stdout."""
    del tool_version
    outcome = cs_keep.keep(
        args.work,
        args.sources,
        args.dest,
        retire=not args.no_retire,
    )
    for item in outcome.copied:
        print(
            f"OK {printable(item.relpath.as_posix())} -> {printable(str(item.target))}",
            file=sys.stdout,
        )
    print(f"-> {printable(str(outcome.dest))}", file=sys.stdout)
    if outcome.marker is not None:
        print(f"retired {printable(str(outcome.marker))}", file=sys.stdout)
    return 0
