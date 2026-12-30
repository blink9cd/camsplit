"""The `reclock` command: its parser, options, and runner.

Re-runs only stamp location and clock reading on a tape whose `signals.json` already
exists, preserving junk, cuts, and per-frame scores, and writes a new `signals.json` and
`plan.json` into the next free `run-NN` folder under `--work`.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import sys
from pathlib import Path
from typing import Final

import cs_commands
import cs_names
import cs_options
import cs_proc
import cs_reclock
from cs_decide import DecideConfig

#: Programs `reclock` needs on PATH, checked before the tape is read.
TOOLS: Final = ("ffmpeg", "ffprobe", "tesseract")
HELP: Final = "re-run stamp location and clock reading on a tape's saved signals.json"
DESCRIPTION: Final = (
    "Re-run only the stamp-location and clock-reading stages on a tape whose "
    "signals.json already exists, preserving its saved junk, cuts, and frame scores, "
    "and write a new signals.json and plan.json into a new run folder. The tape is "
    "only read."
)
EPILOG: Final = (
    "Prerequisites: ffmpeg, ffprobe, and tesseract on PATH; reclock exits 2 naming a "
    "missing one before the tape is read. Results go to a new WORK/<slug>/run-NN "
    "folder: signals.json, plan.json, and .scratch/clock/clock.log (with raw stamp "
    "crops when --keep-clock-scratch is set), with no report.html."
)


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `reclock` to `commands`; `tool_version` is recorded in its outputs."""
    parser = commands.add_parser(
        "reclock",
        help=HELP,
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="the tape the signals file was made for",
    )
    parser.add_argument(
        "--signals",
        type=Path,
        required=True,
        help="the signals.json to preserve non-clock signals from",
    )
    parser.add_argument(
        "--work",
        type=Path,
        required=True,
        help="the work folder to write the run to",
    )
    parser.add_argument(
        "--keep-clock-scratch",
        action="store_true",
        default=False,
        help="keep raw per-frame stamp crops in .scratch/clock instead of using a "
        "local temp folder (saves gigabytes on exFAT drives when off)",
    )
    cs_options.add_decide_options(parser)
    parser.set_defaults(
        handler=functools.partial(run_reclock, tool_version=tool_version)
    )


def _decide_from(args: argparse.Namespace) -> DecideConfig:
    """Build DecideConfig from the parsed decide options."""
    values = {
        item.name: getattr(args, cs_commands.DECIDE_DEST + item.name)
        for item in dataclasses.fields(DecideConfig)
    }
    return DecideConfig(**values)


def run_reclock(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `reclock`: check tools, re-run locate and clock, and print the run folder."""
    for tool in TOOLS:
        cs_proc.require_tool(tool)
    run = cs_reclock.reclock(
        args.input,
        args.signals,
        args.work,
        _decide_from(args),
        cs_reclock.default_stages(),
        tool_version=tool_version,
        keep_clock_scratch=args.keep_clock_scratch,
    )
    print(cs_names.printable(str(run)), file=sys.stdout)
    return 0
