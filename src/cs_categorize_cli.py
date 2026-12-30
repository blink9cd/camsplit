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
import cs_progress
from cs_categorize import Request
from cs_categorize_record import ClipRecord, Settings

HELP = "sort clips into dated and undated folders by their date stamp"
DESCRIPTION = (
    "Vote one camera date per clip from the date stamp readings inside it, flag a date "
    "that is implausible, and copy each clip into a new WORK/categorized/run-NN folder, "
    "under by_year/ when its date is trusted and undated/ when any flag is raised. A "
    "text file beside each copy holds the stamp's reading, any title overlay read from "
    "its frames, a local Ollama scene caption, and a local Whisper transcript. The clips "
    "folders and every file beside their plans are only read."
)
EPILOG = (
    "Prerequisites: ffmpeg and tesseract on PATH. The transcript needs whisper-cli and "
    "both model files, and the scene caption needs Ollama on PATH and the caption model "
    "in the Ollama models folder. Without --transcript or --scene each is made when "
    "installed and otherwise left out, its reason in each text record; the --no- forms "
    "turn each off. categorize exits 2 naming a missing program, or one a --transcript "
    "or --scene requires, before any clip is read. Exits 1 when any clip failed or an "
    "input changed during the run."
)
MODELS_HELP = "categorize never downloads one: name an existing file, or link it there"
#: The --language value that has Whisper detect the language itself.
AUTO_LANGUAGE = "auto"
#: A language code Whisper is told: two or three lowercase ASCII letters.
LANGUAGE_CODE = re.compile(r"[a-z]{2,3}")
#: A name Ollama could hold: a letter or digit, then letters, digits, and . _ : / -.
CAPTION_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")


def language_code(text: str) -> str:
    """`text` when it is `auto` or a two or three letter lowercase code; else a usage error."""
    if text == AUTO_LANGUAGE or LANGUAGE_CODE.fullmatch(text):
        return text
    raise argparse.ArgumentTypeError(
        f"must be {AUTO_LANGUAGE} or two or three lowercase letters, not {text!r}"
    )


def model_name(text: str) -> str:
    """`text` when it could name an Ollama model; argparse's type error otherwise."""
    if not CAPTION_MODEL.fullmatch(text):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a model name: a letter or digit, then letters, digits, "
            "and . _ : / -, at most 200 characters"
        )
    return text


def reset_years_list(text: str) -> tuple[int, ...]:
    """Parse a comma-separated list of four-digit factory-reset years."""
    parts = [item.strip() for item in text.split(",")]
    if not parts or any(not re.fullmatch(r"\d{4}", item) for item in parts):
        raise argparse.ArgumentTypeError(
            "must be comma-separated 4-digit years (e.g. 1986 or 1986,1990), "
            f"not {text!r}"
        )
    return tuple(sorted({int(item) for item in parts}))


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
        "--use-latest-signals", action="store_true",
        help="read signals.json from the highest-numbered sibling run-NN folder "
        "beside the plan's run folder instead of the plan's own signals.json",
    )  # fmt: skip
    command.add_argument(
        "--date-overrides", type=Path, metavar="FILE", default=None,
        help="JSON file mapping clip file names to verified dates or undated, "
        "overriding the stamp vote",
    )  # fmt: skip
    command.add_argument(
        "--work", type=Path, metavar="DIR", default=None,
        help="the folder categorized/ is made in; omitted, the clips folder's nearest "
        "ancestor named work",
    )  # fmt: skip
    _add_judging_options(command)
    cs_progress.add_option(command)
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
        "--reset-years", type=reset_years_list, metavar="YEARS", default=(),
        help="comma-separated 4-digit years to flag as reset-clock (e.g. 1986 or "
        "1986,1990), in addition to any year seen with January 1 on a tape",
    )  # fmt: skip
    command.add_argument(
        "--link", action="store_true",
        help="hard-link each clip instead of copying it (one volume only; never edit "
        "a linked clip in place, since that edits the original)",
    )  # fmt: skip
    command.add_argument(
        "--resume", action="store_true",
        help="carry over clips that already passed in an earlier matching run instead "
        "of re-running OCR, scene captions, and transcription",
    )  # fmt: skip
    command.add_argument(
        "--clean-names", action="store_true",
        help="name output clips cleanly from date, short scene or title summary, and "
        "compact tape tag; falls back to date and tag when summaries are unavailable",
    )  # fmt: skip
    command.add_argument(
        "--separate-notes", action="store_true",
        help="write each clip's .txt sidecar into a mirrored notes/ folder instead of "
        "beside the video file",
    )  # fmt: skip
    _add_transcript_options(command)
    _add_scene_options(command)


def _add_transcript_options(command: argparse.ArgumentParser) -> None:
    """The options deciding whether each clip gets a transcript, and from which models."""
    need = command.add_mutually_exclusive_group()
    need.add_argument(
        "--transcript", dest="transcript", action="store_const", const="require",
        default="auto",
        help="require the transcript: exit 2 when whisper-cli or a model file is "
        "missing; with neither this nor --no-transcript, it is made when both are "
        "installed and skipped, its reason in each text record, when they are not",
    )  # fmt: skip
    need.add_argument(
        "--no-transcript", dest="transcript", action="store_const", const="off",
        default="auto",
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


def _add_scene_options(command: argparse.ArgumentParser) -> None:
    """The options deciding whether each clip gets a scene caption, and from which model."""
    need = command.add_mutually_exclusive_group()
    need.add_argument(
        "--scene", dest="scene", action="store_const", const="require",
        default="auto",
        help="require the scene caption: exit 2 when Ollama, its models folder, or the "
        "model is missing; with neither this nor --no-scene, it is made when they are "
        "installed and left out, its reason in each text record, when they are not",
    )  # fmt: skip
    need.add_argument(
        "--no-scene", dest="scene", action="store_const", const="off", default="auto",
        help="make no scene caption, so Ollama and its model are not needed",
    )  # fmt: skip
    command.add_argument(
        "--caption-model", type=model_name, metavar="NAME",
        default=cs_categorize_record.DEFAULT_CAPTION_MODEL,
        help="the local Ollama vision model that captions each clip; a model Ollama "
        "runs on its hosted service is refused",
    )  # fmt: skip
    command.add_argument(
        "--ollama-models", type=Path, metavar="DIR",
        default=cs_categorize_record.default_ollama_models(),
        help="the folder of Ollama models camsplit's own Ollama server reads; link "
        "it to the folder your models are in",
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


def _print_progress(n: int, total: int) -> None:
    """Print `clips: clip <n> of <total>` as a clip starts, flushed, for a progress bar."""
    cs_progress.print_flushed(cs_progress.clip_line(n, total))


def run_categorize(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `categorize`: run it, printing each clip's line as it is done, then the total.

    With --progress-lines each clip's line is preceded by its `clips: clip <n> of <N>`.
    Returns 0 when every clip passed and 1 when any failed; a usage problem, a missing
    program or model, or an unreadable input raises before any write.
    """
    settings = Settings(
        min_confidence=args.min_confidence,
        link=args.link,
        transcript=args.transcript,
        whisper_model=args.whisper_model,
        vad_model=args.vad_model,
        language=args.language,
        scene=args.scene,
        caption_model=args.caption_model,
        ollama_models=args.ollama_models,
        clean_names=args.clean_names,
        separate_notes=args.separate_notes,
        reset_years=args.reset_years,
    )
    request = Request(
        clips_dirs=tuple(args.clips_dir), plan=args.plan, splits=args.splits,
        work=args.work, settings=settings, resume=args.resume,
        use_latest_signals=args.use_latest_signals,
        date_overrides=args.date_overrides,
    )  # fmt: skip
    on_clip = _print_progress if args.progress_lines else None
    outcome = cs_categorize.categorize(
        request, tool_version=tool_version, report=_print_line, on_clip=on_clip
    )
    passed = sum(record.ok for record in outcome.records)
    failed = len(outcome.records) - passed
    print(
        f"{len(outcome.records)} clips: {passed} passed, {failed} failed "
        f"-> {cs_names.printable(str(outcome.run_dir))}",
        file=sys.stdout,
    )
    return 0 if failed == 0 else 1
