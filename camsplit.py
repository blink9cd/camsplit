"""camsplit: split a long home-video tape into standalone clips at every camera stop.

Offline: every program it runs (ffmpeg, ffprobe, tesseract, whisper-cli) and every library
it uses works on this machine alone. Commands: ``synth``, ``analyze``, ``replan``,
``reclock``, ``cut``, ``split``, ``evaluate``, ``categorize``, ``recategorize``,
``compile``, ``compare``, ``clean``, and ``keep``. The first six non-stage commands
(``synth``, ``analyze``, ``replan``, ``cut``, ``split``, ``evaluate``) register through
``register_<command>`` below (with help, runners, and dispatch in src/cs_commands.py);
``categorize`` registers through src/cs_categorize_cli.py, and ``compare``, ``clean``,
``compile``, ``keep``, ``recategorize``, and ``reclock`` through
src/cs_stage_commands.py.

Exit codes: 0 success; 1 a run failed (a program it ran failed or timed out, an input changed
during the run, or ``evaluate`` found the recall below ``--min-recall``); 2 a usage
error, a missing tool, or an unusable input.
"""

from __future__ import annotations

import argparse
import functools
import sys
from collections.abc import Sequence
from pathlib import Path

__version__ = "0.6.0"

# This project's modules live in src/, which is not what a script's sys.path[0] points
# at (that is this file's own directory). Inserted unconditionally: the suites insert
# the same directory before importing this module, and a repeated entry costs nothing.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

# Puts the shared UTF-8 stdio policy library on sys.path (cs_stdio_path says how).
import cs_stdio_path  # noqa: E402, F401 - imported for that side effect, before stdio_utf8
import cs_categorize_cli  # noqa: E402 - import follows the sys.path bootstrap above
import cs_commands  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cut  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_discover  # noqa: E402 - import follows the sys.path bootstrap above
import cs_evaluate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_options  # noqa: E402 - import follows the sys.path bootstrap above
import cs_progress  # noqa: E402 - import follows the sys.path bootstrap above
import cs_stage_commands  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above
from cs_commands import HelpFormatter  # noqa: E402 - same bootstrap
from cs_commands import HEIGHT_HELP, RECIPE_HELP, SEED_HELP, WIDTH_HELP, seed  # noqa: E402

# The subparsers action each register_<command> adds its command to.
type Commands = argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]


def build_parser() -> argparse.ArgumentParser:
    """The whole command line: --version and one subparser per command.

    The program name is argparse's default, argv[0]'s file name, so usage and the
    epilog stay true whatever the entry file is called.
    """
    parser = stdio_utf8.EscapingArgumentParser(
        description="Split a long home-video tape into standalone clips.",
        epilog=cs_commands.EPILOG,
        formatter_class=HelpFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    # Each command is added here through its register_<command>(commands).
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    register_synth(commands)
    register_analyze(commands)
    register_replan(commands)
    register_cut(commands)
    register_split(commands)
    register_evaluate(commands)
    cs_categorize_cli.register(commands, tool_version=__version__)
    cs_stage_commands.register_stage_commands(commands, tool_version=__version__)
    return parser


def register_synth(commands: Commands) -> None:
    """Add `synth`: write a synthetic test tape and its ground truth."""
    synth = cs_commands.add_command(commands, "synth")
    synth.add_argument(
        "--out", type=Path, required=True, help="the tape to write (.mp4)"
    )
    synth.add_argument("--recipe", default=None, help=RECIPE_HELP)
    synth.add_argument("--width", type=int, default=720, help=WIDTH_HELP)
    synth.add_argument("--height", type=int, default=480, help=HEIGHT_HELP)
    synth.add_argument("--seed", type=seed, default=7, help=SEED_HELP)
    synth.set_defaults(handler=cs_commands.run_synth)


def register_analyze(commands: Commands) -> None:
    """Add `analyze`: find every recording boundary and write a plan and report per tape."""
    analyze = cs_commands.add_command(commands, "analyze")
    _add_analyze_options(analyze)
    analyze.set_defaults(
        handler=functools.partial(cs_commands.run_analyze, tool_version=__version__),
        validate=functools.partial(cs_discover.require_an_input, analyze),
    )


def _add_analyze_options(parser: argparse.ArgumentParser) -> None:
    """The options analyze and split share: the tapes, the work folder, the thresholds."""
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        default=[],
        help="a tape to analyze; repeat for more",
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        action="append",
        default=[],
        metavar="DIR",
        help="a folder of tapes to analyze; repeat for more",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        default=False,
        help="descend into subfolders of each --input-dir",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="skip any tape that already has a completed run in the work folder",
    )
    parser.add_argument(
        "--keep-clock-scratch",
        action="store_true",
        default=False,
        help="keep raw per-frame stamp crops in .scratch/clock instead of using a "
        "local temp folder (saves gigabytes on ExFAT drives when off)",
    )
    parser.add_argument(
        "--work",
        type=Path,
        default=None,
        help="the work folder; omitted, the work folder for the tape's area or --input-dir",
    )
    parser.add_argument(
        "--cut-detector",
        choices=sorted(cs_cuts.DETECTORS),
        default=cs_cuts.DEFAULT_DETECTOR,
        help="the hard-cut detector",
    )
    parser.add_argument(
        "--cut-threshold",
        type=cs_cuts.positive,
        metavar="RATIO",
        default=cs_cuts.DEFAULT_CUT_THRESHOLD,
        help="the cut detector's sensitivity: lower finds more cuts, and more false ones",
    )
    parser.add_argument(
        "--cut-pair-threshold",
        type=cs_cuts.positive,
        metavar="RATIO",
        default=cs_cuts.DEFAULT_PAIR_THRESHOLD,
        help="the pairs detector's sensitivity to a change split over two frames",
    )
    cs_options.add_decide_options(parser)
    cs_options.add_junk_options(parser)


def register_replan(commands: Commands) -> None:
    """Add `replan`: decide again from a run's signals.json, without the tape."""
    replan = cs_commands.add_command(commands, "replan")
    replan.add_argument(
        "--signals", type=Path, required=True, help="the signals.json to decide from"
    )
    replan.add_argument(
        "--work", type=Path, required=True, help="the work folder to write the run to"
    )
    cs_options.add_decide_options(replan)
    replan.set_defaults(
        handler=functools.partial(cs_commands.run_replan, tool_version=__version__)
    )


# Each destination is its EncodeSettings field's name, which cs_commands.encode_from
# reads back, so a field with no option here fails the commands suite.
def _add_encode_options(parser: argparse.ArgumentParser) -> None:
    """One option per EncodeSettings field, defaulting to its default."""
    e = cs_cut.EncodeSettings()
    group = parser.add_argument_group("encoding")
    group.add_argument(
        "--crf",
        type=int,
        choices=range(cs_cut.CRF_MIN, cs_cut.CRF_MAX + 1),
        metavar="CRF",
        default=e.crf,
        help="x264 quality, 0 to 51: lower is better and larger",
    )
    group.add_argument(
        "--preset",
        choices=cs_cut.X264_PRESETS,
        metavar="PRESET",
        default=e.preset,
        help="x264 speed preset, ultrafast to placebo: slower packs smaller",
    )
    group.add_argument(
        "--audio-bitrate",
        type=cs_cut.bitrate,
        metavar="RATE",
        default=e.audio_bitrate,
        help="the AAC audio bitrate, in kilobits per second",
    )


def register_cut(commands: Commands) -> None:
    """Add `cut`: encode one clip per recording a plan names, and list them."""
    cut = cs_commands.add_command(commands, "cut")
    cut.add_argument(
        "--input", type=Path, required=True, help="the tape the plan was made for"
    )
    cut.add_argument(
        "--plan",
        type=Path,
        required=True,
        help="the plan.json to cut by; the clips are written beside it",
    )
    _add_encode_options(cut)
    cut.set_defaults(handler=cs_commands.run_cut)


def register_split(commands: Commands) -> None:
    """Add `split`: analyze each tape, cut it by the plan just written, and clean."""
    split = cs_commands.add_command(commands, "split")
    _add_analyze_options(split)
    _add_encode_options(split)
    split.add_argument(
        "--no-clean",
        action="store_true",
        default=False,
        help="skip cleaning the cut clips after cut",
    )
    cs_progress.add_option(split)
    split.set_defaults(
        handler=functools.partial(cs_commands.run_split, tool_version=__version__),
        validate=functools.partial(cs_discover.require_an_input, split),
    )


def register_evaluate(commands: Commands) -> None:
    """Add `evaluate`: score a plan against hand-made clips of its tape."""
    evaluate = cs_commands.add_command(commands, "evaluate")
    evaluate.add_argument(
        "--input", type=Path, required=True, help="the tape the plan was made for"
    )
    evaluate.add_argument(
        "--hand-dir",
        type=Path,
        metavar="DIR",
        help="the folder of hand-made clips of the tape, taken in natural name order",
    )
    evaluate.add_argument(
        "--truth",
        type=Path,
        metavar="FILE",
        help="a reviewed boundary list for the tape (<tape stem>.boundaries.json)",
    )
    evaluate.add_argument(
        "--plan",
        type=Path,
        required=True,
        help="the plan.json to score; the result is written beside it",
    )
    evaluate.add_argument(
        "--tolerance",
        type=cs_evaluate.nonnegative,
        metavar="SECONDS",
        default=cs_evaluate.DEFAULT_TOLERANCE_S,
        help="seconds a boundary may lie outside a hand cut or a list entry and still match it",
    )
    evaluate.add_argument(
        "--min-recall",
        type=cs_evaluate.fraction,
        metavar="SHARE",
        default=cs_evaluate.DEFAULT_MIN_RECALL,
        help="exit 1 when the recall (the list's with --truth) is below this",
    )
    evaluate.set_defaults(
        handler=functools.partial(cs_commands.run_evaluate, tool_version=__version__),
        validate=functools.partial(cs_commands.require_a_reference, evaluate),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse argv and run the chosen command."""
    # First, before anything is printed (stdio_utf8.md).
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser()
    return cs_commands.dispatch(parser.parse_args(argv))


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
