"""The `recategorize` command: its parser, options, and runner.

Re-dates and reorganizes clips in an existing `categorized/run-NN` folder from verified
overrides or year shifts without re-running Whisper, Ollama, Tesseract, or `clean`.
"""

from __future__ import annotations

import argparse
import functools
import sys
from pathlib import Path
from typing import Final

import cs_categorize_overrides
import cs_commands
import cs_names
import cs_recategorize
from cs_errors import UsageError

HELP: Final = "re-date and reorganize clips in an existing categorized run folder"
DESCRIPTION: Final = (
    "Apply verified date overrides or year shifts to an existing categorized/run-NN "
    "folder without re-running Whisper, Ollama, Tesseract, or clean. Updates in place "
    "by default after saving an automatic backup of categorize.json, or writes a "
    "separate folder when --out-dir is given."
)
EPILOG: Final = (
    "Prerequisites: an existing categorized/run-NN folder containing categorize.json. "
    "Provide at least one of --overrides or --shift. Use --dry-run to preview old -> "
    "new paths without moving files or writing categorize.json."
)


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `recategorize` to `commands`."""
    parser = commands.add_parser(
        "recategorize",
        help=HELP,
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )
    parser.add_argument(
        "--categorized-dir",
        type=Path,
        required=True,
        help="existing categorized/run-NN folder containing categorize.json",
    )
    parser.add_argument(
        "--overrides",
        type=Path,
        default=None,
        help="JSON file mapping clip filenames, compact tags, or on-disk names to "
        "verified dates or undated",
    )
    parser.add_argument(
        "--shift",
        action="append",
        default=[],
        metavar="SPEC",
        help="shift a tape or clip range by signed years, e.g. 'T3-1 c28..c32:+8' "
        "(repeatable)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="write a separate categorized folder instead of updating in place",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="preview old -> new paths without moving files or writing categorize.json",
    )
    parser.set_defaults(
        handler=functools.partial(run_recategorize, tool_version=tool_version)
    )


def run_recategorize(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `recategorize`: load overrides, run engine, and print summary."""
    _ = tool_version
    if args.overrides is None and not args.shift:
        raise UsageError("provide at least one of --overrides or --shift")
    overrides = (
        cs_categorize_overrides.load_overrides(args.overrides)
        if args.overrides is not None
        else {}
    )
    outcome = cs_recategorize.recategorize(
        args.categorized_dir,
        overrides=overrides,
        shifts=args.shift,
        out_dir=args.out_dir,
        dry_run=args.dry_run,
    )
    prefix = "[dry-run] " if outcome.dry_run else ""
    for warning in outcome.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for change in outcome.changes:
        print(
            f"{prefix}{cs_names.printable(str(change.old_relpath))} -> "
            f"{cs_names.printable(str(change.new_relpath))}",
            file=sys.stdout,
        )
    print(
        f"{prefix}recategorized {outcome.changed_count} of {outcome.total_count} clips "
        f"in {cs_names.printable(str(outcome.target_dir))}",
        file=sys.stdout,
    )
    return 0
