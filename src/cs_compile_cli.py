"""The `compile` command: its parser, options, and runner.

Builds day-long, month-long, and year-long MP4 compilations from a categorized clips
folder, with optional date title cards, corner-date overlays, and chapter metadata.
"""

from __future__ import annotations

import argparse
import functools
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

import cs_clean
import cs_commands
import cs_compile
import cs_cut
import cs_proc
from cs_compile import CompileSettings, CompileUnitResult
from cs_names import printable

#: External binaries required on PATH before compiling.
TOOLS: Final = ("ffmpeg", "ffprobe")
HELP: Final = "compile categorized clips into day, month, and year MP4 videos"
DESCRIPTION: Final = (
    "Compile dated clips from a categorized folder into chronological day-long, "
    "month-long, and/or year-long MP4 videos with optional date title cards, "
    "corner-date overlays, and embedded chapter markers. Undated clips are skipped "
    "and reported in compile.json."
)
EPILOG: Final = (
    "Prerequisites: ffmpeg (with libx264 and aac) and ffprobe on PATH; compile "
    "exits 2 if either is missing. Reads <categorized-dir>/categorize.json (with "
    "notes/rename_map.json fallback) and writes outputs into --out-dir (default "
    "<categorized-dir>/compilations) alongside compile.json. Exits 1 if any unit fails."
)


def _cli_type[T](parser_fn: Callable[[str], T]) -> Callable[[str], T]:
    """Adapt a ValueError-raising validator into an argparse ArgumentTypeError type."""

    def _parse(text: str) -> T:
        try:
            return parser_fn(text)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    return _parse


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `compile` to `commands`; `tool_version` is recorded in compile.json."""
    parser = commands.add_parser(
        "compile",
        help=HELP,
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )
    parser.add_argument(
        "--categorized-dir",
        type=Path,
        required=True,
        metavar="DIR",
        help="categorized output folder holding categorize.json and dated clips",
    )
    parser.add_argument(
        "--group",
        type=_cli_type(cs_compile.parse_group_spec),
        default=cs_compile.DEFAULT_GROUP_SPEC,
        metavar="SPEC",
        help="compilations to emit: day, month, year, day+year, or all",
    )
    parser.add_argument(
        "--year",
        dest="years",
        type=_cli_type(cs_compile.validate_year),
        action="append",
        default=[],
        metavar="YYYY",
        help="include only clips from this year; repeat for multiple",
    )
    parser.add_argument(
        "--month",
        dest="months",
        type=_cli_type(cs_compile.validate_month),
        action="append",
        default=[],
        metavar="YYYY-MM",
        help="include only clips from this month; repeat for multiple",
    )
    parser.add_argument(
        "--day",
        dest="days",
        type=_cli_type(cs_compile.validate_day),
        action="append",
        default=[],
        metavar="YYYY-MM-DD",
        help="include only clips from this calendar day; repeat for multiple",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="destination folder (defaults to <categorized-dir>/compilations)",
    )
    parser.add_argument(
        "--overlay",
        choices=cs_compile.OVERLAY_MODES,
        default="date-card",
        help="date presentation: 2s date-card on day changes, 3s corner-date, or none",
    )
    parser.add_argument(
        "--no-chapters",
        action="store_true",
        default=False,
        help="omit embedded MP4 chapter markers",
    )
    parser.add_argument(
        "--normalize",
        choices=cs_compile.NORMALIZE_MODES,
        default="auto",
        help="stream handling: auto (copy only if identical and overlay=none), reencode, or copy",
    )
    parser.add_argument(
        "--crf",
        metavar="CRF",
        default=cs_cut.DEFAULT_CRF,
        type=cs_clean.whole_number_option(cs_cut.CRF_MIN, cs_cut.CRF_MAX),
        help=f"x264 quality, {cs_cut.CRF_MIN} to {cs_cut.CRF_MAX}: lower is better",
    )
    parser.add_argument(
        "--preset",
        choices=cs_cut.X264_PRESETS,
        metavar="PRESET",
        default="medium",
        help="x264 speed preset, ultrafast to placebo",
    )
    parser.add_argument(
        "--audio-bitrate",
        type=cs_cut.bitrate,
        default="192k",
        metavar="RATE",
        help="AAC audio bitrate for normalized outputs (e.g. 192k)",
    )
    parser.set_defaults(
        handler=functools.partial(run_compile, tool_version=tool_version)
    )


def settings_from(args: argparse.Namespace) -> CompileSettings:
    """Build CompileSettings from parsed CLI arguments."""
    groups = (
        args.group
        if isinstance(args.group, tuple)
        else cs_compile.parse_group_spec(str(args.group))
    )
    return CompileSettings(
        groups=groups,
        years=tuple(args.years),
        months=tuple(args.months),
        days=tuple(args.days),
        overlay=args.overlay,
        chapters=not args.no_chapters,
        normalize=args.normalize,
        crf=args.crf,
        preset=args.preset,
        audio_bitrate=args.audio_bitrate,
    )


def _print_result(result: CompileUnitResult) -> None:
    """Print one compilation unit's OK or FAIL line to stdout."""
    label = f"{result.kind} {printable(result.key)}"
    if not result.ok:
        print(f"FAIL {label}: {printable(result.reason or '')}", file=sys.stdout)
        return
    print(
        f"OK {label} ({result.mode_used}) -> {printable(str(result.output))}",
        file=sys.stdout,
    )


def run_compile(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `compile`: check tools, run compilations, print summary, and return 0/1."""
    for tool in TOOLS:
        cs_proc.require_tool(tool)
    outcome = cs_compile.compile_categorized(
        args.categorized_dir,
        settings_from(args),
        out_dir=args.out_dir,
        tool_version=tool_version,
        report=_print_result,
    )
    for skipped in outcome.skipped:
        print(
            f"SKIP {printable(skipped.label)}: {printable(skipped.reason)}",
            file=sys.stdout,
        )
    print(f"-> {printable(str(outcome.out_dir))}", file=sys.stdout)
    return 0 if all(u.ok for u in outcome.units) else 1
