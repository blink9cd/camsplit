"""The dock's job commands: `run`, `show`, `report`, `review`, `doctor`, and `setup-models`.

    run --item <tape> [settings argv...]     split, optional clean, then categorize the tape
    show --item <tape> [settings argv...]    reveal its last run's dated clips
    report --item <tape> [settings argv...]  open its last run's report
    review --item <tape> [settings argv...]  open its last run's browser boundary review
    doctor [settings argv...]                preflight diagnostics
    setup-models [settings argv...]          download and verify local models

The settings argv is what the Dock app's Settings window holds, passed through whole;
cd_route splits it between camsplit's commands, reading their options from
camsplit's own parser. `show`, `report`, and `review` use only its work folder; `doctor` and
`setup-models` read the work folder and model settings. The camsplit run is the one two
folders above this file, by the interpreter running this one.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: The camsplit project this dock belongs to, and its entry file.
_PROJECT: Final = Path(__file__).resolve().parents[2]
CAMSPLIT_PY: Final = _PROJECT / "camsplit.py"
# camsplit's modules live in its src/, and camsplit.py beside it; inserted
# unconditionally, as camsplit.py inserts its own src/: a repeated entry costs nothing.
sys.path[:0] = [str(_PROJECT / "src"), str(_PROJECT)]

import camsplit  # noqa: E402 - import follows the sys.path bootstrap above
import cd_doctor  # noqa: E402 - beside this file
import cd_job  # noqa: E402 - beside this file
import cd_open  # noqa: E402 - beside this file
import cd_route  # noqa: E402 - beside this file
import cd_setup_models  # noqa: E402 - beside this file
import cd_stages  # noqa: E402 - beside this file
import cs_commands  # noqa: E402 - camsplit's src/, inserted above
import stdio_utf8  # noqa: E402 - on sys.path once camsplit is imported

#: Standalone stage subcommands taking one tape.
STAGE_COMMANDS: Final = (
    "analyze",
    "cut",
    "clean",
    "categorize",
    "replan",
    "compare",
    "compare-audio",
    "keep",
)
#: The subcommands taking one tape, and the global subcommands taking no tape.
ITEM_COMMANDS: Final = ("run", "show", "report", "review", *STAGE_COMMANDS)
GLOBAL_COMMANDS: Final = ("doctor", "setup-models", "library")
COMMANDS: Final = (*ITEM_COMMANDS, *GLOBAL_COMMANDS)
#: The one option of the dock's own, and how many parts lead the argv: the
#: subcommand, `--item`, and its value.
ITEM_OPTION: Final = "--item"
HEAD_PARTS: Final = 3
EPILOG: Final = (
    "Prerequisites: camsplit's own (ffmpeg, ffprobe, and what categorize reads with),"
    " and a work folder that exists and is writable, passed as --work in the settings"
    " argv. Every other setting is a camsplit split or categorize option, routed to the"
    " command that takes it. Exit codes: 0 done, 1 failed, 2 a usage problem, 130"
    " stopped."
)


def build_parser() -> argparse.ArgumentParser:
    """The command line: one subcommand per action, with --item on per-tape actions."""
    parser = argparse.ArgumentParser(
        description="Run camsplit on one tape for the Dock app, or open its results.",
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    # Each name spelled out as a literal so static CLI-doc checks can read it.
    add_command(commands, "run")
    add_command(commands, "show")
    add_command(commands, "report")
    add_command(commands, "review")
    add_command(commands, "analyze")
    add_command(commands, "cut")
    add_command(commands, "clean")
    add_command(commands, "categorize")
    add_command(commands, "replan")
    add_command(commands, "compare")
    add_command(commands, "compare-audio")
    add_command(commands, "keep")
    add_global_command(commands, "doctor")
    add_global_command(commands, "setup-models")
    add_global_command(commands, "library")
    return parser


def add_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser], name: str
) -> argparse.ArgumentParser:
    """Register the per-tape subcommand *name* on *commands*, with its required --item."""
    command = commands.add_parser(
        name,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
        allow_abbrev=False,
    )
    # Spelled out as a literal so static CLI-doc checks can read it.
    command.add_argument(
        "--item", required=True, type=Path, help="the tape this action is for"
    )
    return command


def add_global_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser], name: str
) -> argparse.ArgumentParser:
    """Register the global subcommand *name* on *commands* (takes no --item)."""
    return commands.add_parser(
        name,
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
        allow_abbrev=False,
    )


def _head_length(argv: Sequence[str]) -> int:
    """How many leading parts of *argv* are the dock's own.

    For global commands, only the subcommand name leads (unless ``--help`` follows).
    For per-tape commands, the subcommand and ``--item <tape>`` lead.
    The rest is the settings argv, never scanned by argparse: a value such as `-hi` or
    `--item=x` must reach camsplit whole, not print help or replace the item.
    """
    if argv and argv[0] in GLOBAL_COMMANDS:
        return 2 if len(argv) > 1 and argv[1] in ("-h", "--help") else 1
    joined = len(argv) > 1 and argv[1].startswith(f"{ITEM_OPTION}=")
    return HEAD_PARTS - 1 if joined else HEAD_PARTS


def _extract_option(parts: Sequence[str], option: str) -> str | None:
    """Return the last value for ``--option=value`` in routed *parts*, or None."""
    prefix = f"{option}="
    found: str | None = None
    for part in parts:
        if part.startswith(prefix):
            found = part.removeprefix(prefix)
    return found


def _optional_mode(
    parts: Sequence[str], require_flag: str, off_flag: str
) -> cd_doctor.OptionalMode:
    """Resolve `auto`/`require`/`off` mode from routed categorize flags."""
    if off_flag in parts:
        return "off"
    if require_flag in parts:
        return "require"
    return "auto"


def _global_defaults(routed: cd_route.Routed) -> dict[str, object]:
    """Extract server-pinned work/model/clean/categorize/keep defaults from *routed*."""
    cat = routed.categorize
    defaults: dict[str, object] = {
        "keep_retire": routed.keep_retire,
        "clean_mode": routed.clean if routed.clean is not None else "off",
    }
    if routed.work is not None:
        defaults["work"] = str(routed.work)
    if routed.keep_dest is not None:
        defaults["keep_dest"] = str(routed.keep_dest)
    for key, opt in (
        ("whisper_model", "--whisper-model"),
        ("vad_model", "--vad-model"),
        ("ollama_models", "--ollama-models"),
        ("caption_model", "--caption-model"),
        ("language", "--language"),
    ):
        found = _extract_option(cat, opt)
        if found is not None:
            defaults[key] = found
    tx = _optional_mode(cat, "--transcript", "--no-transcript")
    if tx != "auto":
        defaults["transcript"] = tx
    sc = _optional_mode(cat, "--scene", "--no-scene")
    if sc != "auto":
        defaults["scene"] = sc
    if "--link" in cat:
        defaults["link"] = True
    if "--resume" in cat:
        defaults["resume"] = True
    conf_raw = _extract_option(cat, "--min-confidence")
    if conf_raw is not None:
        try:
            conf_val = float(conf_raw)
        except ValueError:
            conf_val = math.nan
        if math.isfinite(conf_val) and 0.0 < conf_val <= 1.0:
            defaults["min_confidence"] = conf_val
    for key, opt, is_int in (
        ("deinterlace", "--deinterlace", False),
        ("denoise", "--denoise", False),
        ("preset", "--preset", False),
        ("band_lines", "--band-lines", True),
        ("chroma_shift", "--chroma-shift", True),
        ("crf", "--crf", True),
    ):
        val = _extract_option(routed.clean_args, opt)
        if val is not None:
            if is_int:
                try:
                    num = int(val)
                except ValueError:
                    continue
                if num >= 0:
                    defaults[key] = num
            else:
                defaults[key] = val
    return defaults


def _run_global(command: str, routed: cd_route.Routed) -> int:
    """Dispatch `doctor` or `setup-models` using settings extracted from *routed*."""
    cat = routed.categorize
    whisper_raw = _extract_option(cat, "--whisper-model")
    vad_raw = _extract_option(cat, "--vad-model")
    ollama_raw = _extract_option(cat, "--ollama-models")
    caption_raw = _extract_option(cat, "--caption-model")
    caption = (
        caption_raw if caption_raw is not None else cd_doctor.DEFAULT_CAPTION_MODEL
    )
    if command == "doctor":
        code, checks = cd_doctor.run_doctor(
            work=routed.work,
            whisper_model=Path(whisper_raw) if whisper_raw is not None else None,
            vad_model=Path(vad_raw) if vad_raw is not None else None,
            ollama_models=Path(ollama_raw) if ollama_raw is not None else None,
            caption_model=caption,
            transcript_mode=_optional_mode(cat, "--transcript", "--no-transcript"),
            scene_mode=_optional_mode(cat, "--scene", "--no-scene"),
        )
        print(cd_doctor.format_global_record(checks), file=sys.stdout, flush=True)
        return code
    code, results = cd_setup_models.run_setup_models(
        whisper_model=Path(whisper_raw) if whisper_raw is not None else None,
        vad_model=Path(vad_raw) if vad_raw is not None else None,
        ollama_models=Path(ollama_raw) if ollama_raw is not None else None,
        caption_model=caption,
    )
    print(cd_setup_models.format_global_record(results), file=sys.stdout, flush=True)
    return code


def main(
    argv: Sequence[str],
    *,
    camsplit_py: Path = CAMSPLIT_PY,
    python: str = sys.executable,
    opener: cd_open.Opener = cd_open.system_opener,
) -> int:
    """Run one subcommand; return its exit code.

    The subcommand (and `--item <tape>` for per-tape actions) leads; every part after
    that is the settings argv, handed to cd_route as it is.
    *camsplit_py*, *python*, and *opener* are seams the tests replace.
    """
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    head = _head_length(argv)
    args = build_parser().parse_args(argv[:head])
    split, categorize = cd_route.command_tables(camsplit.build_parser())
    try:
        routed = cd_route.route(argv[head:], split, categorize)
    except cd_route.UsageError as error:
        print(error, file=sys.stderr)
        return cd_job.USAGE
    if args.command in GLOBAL_COMMANDS:
        if args.command == "library":
            if routed.work is None:
                print("work folder: not set", file=sys.stderr)
                return cd_job.USAGE
            return cd_open.library(
                routed.work,
                opener,
                global_defaults=_global_defaults(routed),
            )
        return _run_global(args.command, routed)
    if args.command == "run":
        return cd_job.run_job(args.item, routed, camsplit_py, python)
    if args.command in STAGE_COMMANDS:
        return cd_stages.run_stage(
            args.command, args.item, routed, camsplit_py, python, opener
        )
    if routed.work is None:
        print("work folder: not set", file=sys.stderr)
        return cd_job.USAGE
    if args.command == "review":
        return cd_open.review(
            routed.work,
            args.item,
            opener,
            global_defaults=_global_defaults(routed),
        )
    actions = {
        "show": cd_open.show,
        "report": cd_open.report,
    }
    return actions[args.command](routed.work, args.item, opener)


if __name__ == "__main__":  # pragma: no cover - the command line's direct entry point
    sys.exit(main(sys.argv[1:]))
