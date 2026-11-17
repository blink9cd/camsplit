"""camsplit: split a long home-video tape into standalone clips at every camera stop.

Offline: every program it runs (ffmpeg, ffprobe, tesseract) and every library it uses
works on this machine alone. Commands: ``synth`` writes a synthetic test tape,
``analyze`` finds each tape's recordings and writes its signals, plan, and review page,
``replan`` decides again from a run's saved signals, ``cut``
encodes one clip per recording a plan names, ``split`` runs analyze then cut, and
``evaluate`` scores a plan against a hand-made split of the same tape, a
reviewed boundary list for it, or both. Each is added through a ``register_<command>``
function below, which adds its options; each command's help text, the runners behind
them and the dispatch are in src/cs_commands.py.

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

__version__ = "0.1.0"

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
import cs_evaluate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_stage_commands  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig  # noqa: E402 - import follows the bootstrap above
from cs_commands import SECONDS, SHARE, VALUE, HelpFormatter  # noqa: E402 - same bootstrap
from cs_commands import HEIGHT_HELP, RECIPE_HELP, SEED_HELP, WIDTH_HELP, seed  # noqa: E402
from cs_junk import JunkConfig  # noqa: E402 - import follows the bootstrap above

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


# Each threshold option is written out, not generated from the dataclass's fields, so a
# reader (or a tool reading the syntax tree) sees every option. The name is the field's
# without its _s suffix; cs_commands.settings_from reads them back by field name, so a
# field with no option here fails the commands suite. Only the metavar and type a run of
# options shares comes in as **SECONDS or **VALUE, so each call keeps its flag, default,
# and help literal.
def _add_decide_options(parser: argparse.ArgumentParser) -> None:
    """One option per DecideConfig field, defaulting to its default; its metavar is its unit."""
    d = DecideConfig()
    group = parser.add_argument_group("decision thresholds")
    group.add_argument(
        "--min-gap",
        dest="decide_min_gap_s",
        **SECONDS,
        default=d.min_gap_s,
        help="the shortest junk run between recordings that is a gap",
    )
    group.add_argument(
        "--jump-forward",
        dest="decide_jump_forward_s",
        **SECONDS,
        default=d.jump_forward_s,
        help="a forward clock jump past this marks a new recording",
    )
    group.add_argument(
        "--jump-backward",
        dest="decide_jump_backward_s",
        **SECONDS,
        default=d.jump_backward_s,
        help="a backward clock jump past this marks a new recording",
    )
    group.add_argument(
        "--clock-window",
        dest="decide_clock_window_s",
        **SECONDS,
        default=d.clock_window_s,
        help="how far either side of a cut its clock jump is looked for",
    )
    group.add_argument(
        "--stable-tolerance",
        dest="decide_stable_tolerance_s",
        **SECONDS,
        default=d.stable_tolerance_s,
        help="how far two readings may drift and still tick on together",
    )
    group.add_argument(
        "--edge-cap",
        dest="decide_edge_cap_s",
        **SECONDS,
        default=d.edge_cap_s,
        help="the most unstable picture trimmed off a clip's end",
    )
    group.add_argument(
        "--short-clip",
        dest="decide_short_clip_s",
        **SECONDS,
        default=d.short_clip_s,
        help="a clip shorter than this is flagged short",
    )
    group.add_argument(
        "--min-clip",
        dest="decide_min_clip_s",
        **SECONDS,
        default=d.min_clip_s,
        help="a clip shorter than this is dropped and listed in the report; 0 drops none",
    )
    group.add_argument(
        "--junk-edge",
        dest="decide_junk_edge_s",
        **SECONDS,
        default=d.junk_edge_s,
        help="a cut this close to a junk run is that run's own edge",
    )
    group.add_argument(
        "--min-stable-span",
        dest="decide_min_stable_span_s",
        **SECONDS,
        default=d.min_stable_span_s,
        help="a stable clock run shorter than this may be a misread",
    )
    group.add_argument(
        "--cut-merge",
        dest="decide_cut_merge_s",
        **SECONDS,
        default=d.cut_merge_s,
        help="cut candidates at most this far apart are one cut",
    )
    group.add_argument(
        "--day-vote",
        dest="decide_day_vote_s",
        **SECONDS,
        default=d.day_vote_s,
        help="the dates read this far either side of a reading vote on its date",
    )
    group.add_argument(
        "--fade-gap",
        dest="decide_fade_gap_s",
        **SECONDS,
        default=d.fade_gap_s,
        help="a black gap shorter than this that the clock ticks on through is a fade, "
        "not a gap; 0 turns it off",
    )
    group.add_argument(
        "--date-snap-floor",
        dest="decide_date_snap_floor",
        **SHARE,
        default=d.date_snap_floor,
        help="a share of the cut thresholds: a date boundary moves to the "
        "strongest change between its readings that reaches it; 0 keeps it midway",
    )
    group.add_argument(
        "--revert-window",
        dest="decide_revert_window_s",
        **SECONDS,
        default=d.revert_window_s,
        help="a date or clock stamp that changes back within this, with no cut or gap "
        "(nor, for a date, kept clock change) between, is a misread and both its "
        "boundaries are rejected; 0 turns it off",
    )
    group.add_argument(
        "--snow-stamp-readings",
        dest="decide_snow_stamp_readings",
        metavar="COUNT",
        type=int,
        default=d.snow_stamp_readings,
        help="a snow gap with at least this many dates read in it "
        "is picture, not a gap, unless the stamp changes across it; 0 turns it off",
    )
    group.add_argument(
        "--glitch-support",
        dest="decide_glitch_support_s",
        **SECONDS,
        default=d.glitch_support_s,
        help="a cut made only of junk runs under --min-gap is kept only with a "
        "detector's cut this near one of them; 0 keeps every one",
    )
    group.add_argument(
        "--flash-skip-share-max",
        dest="decide_flash_skip_share_max",
        **SHARE,
        default=d.flash_skip_share_max,
        help="a pairs cut only the single-frame rule gives, whose "
        "pair's skip score is under this share of its larger half, is a flash when the "
        "picture holds (--flash-hold-min); 0 turns the rule off",
    )
    group.add_argument(
        "--flash-hold-min",
        dest="decide_flash_hold_min",
        **VALUE,
        default=d.flash_hold_min,
        help="a correlation: such a cut is a flash, and dropped, when the "
        "frame 3 before it correlates over this with each of the 5 frames after that",
    )
    group.add_argument(
        "--motion-residual-max",
        dest="decide_motion_residual_max",
        **VALUE,
        default=d.motion_residual_max,
        help="a pairs cut whose flow-compensated step residual is at or below this is "
        "motion, not a camera stop, and is dropped; 0 or less turns the rule off",
    )
    group.add_argument(
        "--misread-digits",
        dest="decide_misread_digits",
        metavar="COUNT",
        type=int,
        default=d.misread_digits,
        help="a clock jump no cut claims whose reading after differs from the one "
        "before, carried on by the tape time within 1 s, in at least 1 and at most this "
        "many date, hour, and minute digits, at a minute rollover or a whole number of "
        "days off, is a misread and is rejected; 0 or less turns it off",
    )


def _add_junk_options(parser: argparse.ArgumentParser) -> None:
    """One option per JunkConfig field: luma and chroma on 0-255, loudness in dB."""
    j = JunkConfig()
    group = parser.add_argument_group("junk thresholds")
    group.add_argument(
        "--black-y-max",
        dest="junk_black_y_max",
        **VALUE,
        default=j.black_y_max,
        help="the highest mean luma a black field has",
    )
    group.add_argument(
        "--flat-std-max",
        dest="junk_flat_std_max",
        **VALUE,
        default=j.flat_std_max,
        help="the most luma spread a flat (generated) field has",
    )
    group.add_argument(
        "--blue-u-min",
        dest="junk_blue_u_min",
        **VALUE,
        default=j.blue_u_min,
        help="the least mean U chroma a blue field has",
    )
    group.add_argument(
        "--snow-noise-strong",
        dest="junk_snow_noise_strong",
        **VALUE,
        default=j.snow_noise_strong,
        help="noise at or past this is snow whatever the audio",
    )
    group.add_argument(
        "--snow-noise-weak",
        dest="junk_snow_noise_weak",
        **VALUE,
        default=j.snow_noise_weak,
        help="noise at or past this is snow when the audio is hiss",
    )
    group.add_argument(
        "--hiss-flatness-min",
        dest="junk_hiss_flatness_min",
        **VALUE,
        default=j.hiss_flatness_min,
        help="the least spectral flatness of tape hiss",
    )
    group.add_argument(
        "--hiss-rms-db-min",
        dest="junk_hiss_rms_db_min",
        **VALUE,
        default=j.hiss_rms_db_min,
        help="the least loudness of tape hiss, in dB",
    )
    group.add_argument(
        "--unstable-motion-min",
        dest="junk_unstable_motion_min",
        **VALUE,
        default=j.unstable_motion_min,
        help="frame-to-frame change at or past this is unstable picture",
    )


def register_analyze(commands: Commands) -> None:
    """Add `analyze`: find every recording boundary and write a plan and report per tape."""
    analyze = cs_commands.add_command(commands, "analyze")
    _add_analyze_options(analyze)
    analyze.set_defaults(
        handler=functools.partial(cs_commands.run_analyze, tool_version=__version__)
    )


def _add_analyze_options(parser: argparse.ArgumentParser) -> None:
    """The options analyze and split share: the tapes, the work folder, the thresholds."""
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        required=True,
        help="a tape to analyze; repeat for more",
    )
    parser.add_argument(
        "--work",
        type=Path,
        default=None,
        help="the work folder; omitted, the work folder beside the tape's inputs folder",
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
    _add_decide_options(parser)
    _add_junk_options(parser)


def register_replan(commands: Commands) -> None:
    """Add `replan`: decide again from a run's signals.json, without the tape."""
    replan = cs_commands.add_command(commands, "replan")
    replan.add_argument(
        "--signals", type=Path, required=True, help="the signals.json to decide from"
    )
    replan.add_argument(
        "--work", type=Path, required=True, help="the work folder to write the run to"
    )
    _add_decide_options(replan)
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
    """Add `split`: analyze each tape, then cut it by the plan just written."""
    split = cs_commands.add_command(commands, "split")
    _add_analyze_options(split)
    _add_encode_options(split)
    split.set_defaults(
        handler=functools.partial(cs_commands.run_split, tool_version=__version__)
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
