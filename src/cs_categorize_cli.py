"""The `categorize` command: its parser, and its runner, which prints one line per clip.

`register` adds the command and its options; `run_categorize` turns the parsed options
into a cs_categorize run and prints each clip's OK or FAIL line, then the total. Every
check, and the work itself, is cs_categorize's.
"""

from __future__ import annotations

import argparse
import functools
import re
import sys
from pathlib import Path

import cs_categorize
import cs_categorize_record
import cs_clip_txt
import cs_commands
import cs_names
from cs_categorize import Request
from cs_categorize_record import ClipRecord, Settings

HELP = "sort clips into dated and undated folders by their date stamp"
DESCRIPTION = (
    "Vote one camera date per clip from the date stamp readings inside it, flag a date "
    "that is implausible, and copy each clip into a new WORK/categorized/run-NN folder, "
    "under by_year/ when its date is trusted and undated/ when any flag is raised. A "
    "text file beside each copy holds the stamp's reading, any title overlay read from "
    "its frames, and a local Whisper transcript. The clips folders and every file beside "
    "their plans are only read."
)
EPILOG = (
    "Prerequisites: ffmpeg and tesseract on PATH, and whisper-cli with both model files "
    "unless --no-transcript is given; categorize exits 2 naming a missing one before any "
    "clip is read. Exits 1 when any clip failed or an input changed during the run."
)
MODELS_HELP = "camsplit never downloads one: name an existing file, or link it there"
#: The --language value that has Whisper detect the language itself.
AUTO_LANGUAGE = "auto"
#: A language code Whisper is told: two or three lowercase ASCII letters.
LANGUAGE_CODE = re.compile(r"[a-z]{2,3}")


def language_code(text: str) -> str:
    """`text` when it is `auto` or a two or three letter lowercase code; else a usage error."""
    if text == AUTO_LANGUAGE or LANGUAGE_CODE.fullmatch(text):
        return text
    raise argparse.ArgumentTypeError(
        f"must be {AUTO_LANGUAGE} or two or three lowercase letters, not {text!r}"
    )


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `categorize`; `tool_version` is recorded in each categorize.json."""
    command = commands.add_parser(
        "categorize", help=HELP, description=DESCRIPTION, epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )  # fmt: skip
    command.add_argument(
        "--clips-dir", type=Path, metavar="DIR", action="append", required=True,
        help="a folder of clips cut from one tape; give it again for each tape",
    )  # fmt: skip
    command.add_argument(
        "--plan", type=Path, metavar="FILE", default=None,
        help="the plan the clips were cut from, with signals.json beside it; only with "
        "one --clips-dir; omitted, plan.json in the clips folder's parent",
    )  # fmt: skip
    command.add_argument(
        "--splits", type=Path, metavar="FILE", default=None,
        help="the splits file naming each clip's span; only with one --clips-dir; "
        "omitted, found beside the plan",
    )  # fmt: skip
    command.add_argument(
        "--work", type=Path, metavar="DIR", default=None,
        help="the folder categorized/ is made in; omitted, the clips folder's nearest "
        "ancestor named work",
    )  # fmt: skip
    _add_judging_options(command)
    command.set_defaults(
        handler=functools.partial(run_categorize, tool_version=tool_version)
    )


def _add_judging_options(command: argparse.ArgumentParser) -> None:
    """The options deciding how each clip is judged, linked, and described."""
    command.add_argument(
        "--min-confidence", type=float, metavar="SHARE",
        default=cs_categorize_record.DEFAULT_MIN_CONFIDENCE,
        help="the share of a clip's stamp readings its date needs to be trusted, "
        "above 0 and at most 1",
    )  # fmt: skip
    command.add_argument(
        "--link", action="store_true",
        help="hard-link each clip instead of copying it (one volume only; never edit "
        "a linked clip in place, since that edits the original)",
    )  # fmt: skip
    command.add_argument(
        "--no-transcript", action="store_true",
        help="make no transcript, so whisper-cli and its models are not needed",
    )  # fmt: skip
    command.add_argument(
        "--whisper-model", type=Path, metavar="FILE",
        default=cs_categorize_record.default_model(),
        help=f"the Whisper model file; {MODELS_HELP}",
    )  # fmt: skip
    command.add_argument(
        "--vad-model", type=Path, metavar="FILE",
        default=cs_categorize_record.default_vad_model(),
        help="the voice activity model, which keeps tape hiss from being transcribed "
        f"as words; {MODELS_HELP}",
    )  # fmt: skip
    command.add_argument(
        "--language", metavar="CODE", type=language_code,
        default=cs_categorize_record.DEFAULT_LANGUAGE,
        help="the spoken language Whisper is told, as two or three lowercase letters; "
        f"{AUTO_LANGUAGE} detects it",
    )  # fmt: skip


def clip_line(record: ClipRecord) -> str:
    """One clip's OK line, where its copy went and its flags, or its FAIL line and why.

    A control or format character, a line separator, or a lone surrogate in a file name
    or a reason is shown as an escape, so none can drive the terminal or break the line.
    """
    name = _shown(record.source.name)
    if record.reason is not None:
        return f"FAIL {name}: {_shown(record.reason)}"
    flags = ", ".join(flag.value for flag in record.flags)
    shown = f" ({flags})" if flags else ""
    return f"OK {name} -> {_shown(str(record.destination))}{shown}"


def _shown(text: str) -> str:
    """`text` as cs_names.printable shows it, with any format character escaped too."""
    return cs_clip_txt.escape_controls(cs_names.printable(text))


def _print_line(record: ClipRecord) -> None:
    """Print one clip's line as soon as it is done: the command's result, so stdout."""
    print(clip_line(record), file=sys.stdout, flush=True)


def run_categorize(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `categorize`: run it, printing each clip's line as it is done, then the total.

    Returns 0 when every clip passed and 1 when any failed; a usage problem, a missing
    program or model, or an unreadable input raises before any write.
    """
    settings = Settings(
        min_confidence=args.min_confidence,
        link=args.link,
        transcript=not args.no_transcript,
        whisper_model=args.whisper_model,
        vad_model=args.vad_model,
        language=args.language,
    )
    request = Request(
        clips_dirs=tuple(args.clips_dir), plan=args.plan, splits=args.splits,
        work=args.work, settings=settings,
    )  # fmt: skip
    outcome = cs_categorize.categorize(
        request, tool_version=tool_version, report=_print_line
    )
    passed = sum(record.ok for record in outcome.records)
    failed = len(outcome.records) - passed
    print(
        f"{len(outcome.records)} clips: {passed} passed, {failed} failed "
        f"-> {outcome.run_dir}",
        file=sys.stdout,
    )
    return 0 if failed == 0 else 1
