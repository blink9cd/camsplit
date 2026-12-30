"""The command runners `camsplit.py` dispatches to, and the commands' help text.

`camsplit.py` keeps every option (each literal there, where a reader finds them);
`add_command` makes each command's parser with its help, description, and epilog from
COMMAND_TEXT, and each runner here takes the parsed options and returns the exit code. A
runner over several tapes checks every program and work folder before any tape is read,
then prints one `OK` or `FAIL` line per tape and goes on past a failure.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import re
import sys
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypedDict

import cs_analyze
import cs_area
import cs_clean
import cs_clean_run
import cs_clip_txt
import cs_cut
import cs_discover
import cs_evaluate
import cs_names
import cs_plan
import cs_proc
import cs_progress
import cs_recipe
import cs_replan
import cs_resume
import cs_synth
import cs_synth_write
from cs_command_help import (
    ANALYZE_EPILOG as ANALYZE_EPILOG,
    COMMAND_TEXT as COMMAND_TEXT,
    CUT_EPILOG as CUT_EPILOG,
    EPILOG as EPILOG,
    EVALUATE_EPILOG as EVALUATE_EPILOG,
    HEIGHT_HELP as HEIGHT_HELP,
    RECIPE_HELP as RECIPE_HELP,
    REPLAN_EPILOG as REPLAN_EPILOG,
    SEED_HELP as SEED_HELP,
    SPLIT_EPILOG as SPLIT_EPILOG,
    SYNTH_EPILOG as SYNTH_EPILOG,
    WIDTH_HELP as WIDTH_HELP,
    CommandText as CommandText,
)
from cs_decide import DecideConfig
from cs_errors import CamsplitError
from cs_junk import JunkConfig


if TYPE_CHECKING:
    from _typeshed import DataclassInstance

#: The default ArgumentDefaultsHelpFormatter appends to an option's help, its value
#: (group 2) running to the closing parenthesis that ends the text.
_DEFAULT_TAIL = re.compile(r"(\(default: )(.*\))$", re.DOTALL)
#: What a space inside a default is held as while the help is wrapped.
_HELD_SPACE = "\0"


class HelpFormatter(argparse.ArgumentDefaultsHelpFormatter):
    """Show each optional argument's default, but never a required option's.

    Before Python 3.13, ArgumentDefaultsHelpFormatter stamps a misleading
    ``(default: None)`` on a required option; returning its help unchanged avoids that
    on every interpreter.
    """

    def _get_help_string(self, action: argparse.Action) -> str | None:
        """The help text, with the default appended only for an optional argument."""
        if action.required:
            return action.help
        return super()._get_help_string(action)

    def _split_lines(self, text: str, width: int) -> list[str]:
        """Wrap *text* at spaces only, and never inside its default, so a path is whole.

        argparse's own wrap breaks at hyphens and inside long words; a path with no
        space (a Linux data dir) then reads back broken when copied from ``--help``,
        and macOS's data folder holds a space ("Application Support"). Each space of the
        trailing ``(default: ...)`` value is held as a NUL, which help text never
        holds, while the rest is wrapped. A word longer than *width* overruns the line.
        """
        tail = _DEFAULT_TAIL.search(text)
        if tail is not None:
            value = tail.group(2).replace(" ", _HELD_SPACE)
            text = f"{text[: tail.start(2)]}{value}"
        lines = textwrap.wrap(
            " ".join(text.split()),
            width,
            break_on_hyphens=False,
            break_long_words=False,
        )
        return [line.replace(_HELD_SPACE, " ") for line in lines]


class OptionShape(TypedDict):
    """The metavar and type a run of `camsplit.py` options shares, passed as ** keywords."""

    metavar: str
    type: Callable[[str], float]


#: The shape of every decide threshold in seconds, of every junk threshold (and the
#: flash rule's hold bound), and of every decide threshold that is a share.
SECONDS: Final[OptionShape] = {"metavar": "SECONDS", "type": float}
VALUE: Final[OptionShape] = {"metavar": "VALUE", "type": float}
SHARE: Final[OptionShape] = {"metavar": "SHARE", "type": float}

#: The prefixes on the threshold options' destinations, so a field name never collides.
DECIDE_DEST, JUNK_DEST = "decide_", "junk_"
#: The encode options' destinations are the EncodeSettings field names themselves.
ENCODE_DEST = ""
#: What each command needs on PATH, checked before any tape is read.
ANALYZE_TOOLS = ("ffmpeg", "ffprobe", "tesseract")
CUT_TOOLS = ("ffmpeg", "ffprobe")
EVALUATE_TOOLS = ("ffmpeg", "ffprobe")


def add_command[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], name: str
) -> P:
    """Add the command `name` with its COMMAND_TEXT; the caller adds its options."""
    text = COMMAND_TEXT[name]
    return commands.add_parser(
        name,
        help=text.help,
        description=text.description,
        epilog=text.epilog,
        formatter_class=HelpFormatter,
    )


#: One tape's work, given the tape, its work folder, settings, stages, and optional slug:
#: returns the folder it produced and how many clips its plan holds.
type TapeStep = Callable[
    [Path, Path, cs_analyze.AnalyzeSettings, cs_analyze.Stages, str | None],
    tuple[Path, int],
]


def _config_from[T: DataclassInstance](
    cls: type[T], args: argparse.Namespace, dest: str
) -> T:
    """Build the dataclass `cls` from its options, each at `dest` + field name."""
    values = {
        item.name: getattr(args, dest + item.name) for item in dataclasses.fields(cls)
    }
    return cls(**values)


def settings_from(args: argparse.Namespace) -> cs_analyze.AnalyzeSettings:
    """The AnalyzeSettings the parsed analyze options name."""
    return cs_analyze.AnalyzeSettings(
        decide=_config_from(DecideConfig, args, DECIDE_DEST),
        junk=_config_from(JunkConfig, args, JUNK_DEST),
        cut_detector=args.cut_detector,
        cut_threshold=args.cut_threshold,
        cut_pair_threshold=args.cut_pair_threshold,
        keep_clock_scratch=bool(getattr(args, "keep_clock_scratch", False)),
    )


def seed(text: str) -> int:
    """`synth --seed`'s value: a whole number of 0 or more, else an argparse error."""
    try:
        value = int(text)
    except ValueError:
        value = -1
    if value < 0:
        raise argparse.ArgumentTypeError(
            f"must be a non-negative integer, not {text!r}"
        )
    return value


def encode_from(args: argparse.Namespace) -> cs_cut.EncodeSettings:
    """The EncodeSettings the parsed encode options name."""
    return _config_from(cs_cut.EncodeSettings, args, ENCODE_DEST)


def _safe(value: object) -> str:
    """`value` with control, format, line-separator, and surrogate characters escaped."""
    return cs_clip_txt.escape_controls(cs_names.printable(str(value)))


def dispatch(args: argparse.Namespace) -> int:
    """Run the parsed command: its cross-option check, then its handler.

    A command whose options argparse cannot check alone (evaluate's --hand-dir and
    --truth) sets a `validate` default, which exits 2 through its parser. A
    CamsplitError from the handler is printed to stderr and mapped to its exit code.
    """
    validate = getattr(args, "validate", None)
    if validate is not None:
        validate(args)
    try:
        code: int = args.handler(args)
    except CamsplitError as exc:
        print(f"camsplit: {_safe(exc)}", file=sys.stderr)
        return exc.exit_code
    return code


def _require(tools: Sequence[str]) -> None:
    """Look every program up on PATH; MissingToolError names the first one missing."""
    for tool in tools:
        cs_proc.require_tool(tool)


def _report_one(tape: Path, step: Callable[[], tuple[Path, int]]) -> bool:
    """Run one tape's step, print its OK or FAIL line, and return whether it passed.

    The line is the command's result, so it goes to stdout, named explicitly: these
    runners are camsplit.py's output layer, called only from its main().
    """
    try:
        out, clips = step()
    except CamsplitError as exc:
        print(f"FAIL {_safe(tape)}: {_safe(exc)}", file=sys.stdout)
        return False
    print(f"OK {_safe(tape)} -> {_safe(out)} ({clips} clips)", file=sys.stdout)
    return True


def _clip_count(run: Path) -> int:
    """How many clips the plan in the run folder `run` holds."""
    return len(cs_plan.load_plan(run / cs_analyze.PLAN_NAME).clips)


def _each_tape(
    args: argparse.Namespace,
    step: TapeStep,
    *,
    need_cut: bool = False,
    need_clean: bool = False,
) -> int:
    """Discover tapes, check work folders, then run `step` on each; 0 if all passed, else 1."""
    items = cs_discover.collect_tapes(args.input, args.input_dir, recursive=args.recursive)  # fmt: skip
    roots = cs_discover.work_roots_for(items, args.input_dir, args.work)
    settings = settings_from(args)
    stages = cs_analyze.default_stages(settings)
    pairs = [(i.path, i.slug, r) for i, r in zip(items, roots, strict=True)]

    def _go(t: Path, r: Path, s: str) -> bool:
        return _report_one(t, functools.partial(step, t, r, settings, stages, s))

    return cs_resume.run_batch(
        pairs,
        resume=bool(getattr(args, "resume", False)),
        need_cut=need_cut,
        need_clean=need_clean,
        run_one=_go,
        safe=_safe,
    )


def _analyze_one(
    tape: Path,
    work: Path,
    settings: cs_analyze.AnalyzeSettings,
    stages: cs_analyze.Stages,
    slug: str | None = None,
    *,
    tool_version: str,
    progress: cs_progress.Announce = cs_progress.silent,
) -> tuple[Path, int]:
    """Analyze one tape, announcing its steps; return its run folder and clip count."""
    run = cs_analyze.analyze_tape(
        tape, work, settings, stages, tool_version=tool_version,
        progress=progress, slug=slug,
    )  # fmt: skip
    return run, _clip_count(run)


def _split_one(
    tape: Path, work: Path, settings: cs_analyze.AnalyzeSettings,
    stages: cs_analyze.Stages, slug: str | None = None, *, tool_version: str,
    enc: cs_cut.EncodeSettings, progress: Callable[[], cs_progress.Announce],
    on_clip: cs_progress.OnClip | None = None, clean: bool = True,
) -> tuple[Path, int]:  # fmt: skip
    """Analyze one tape, cut it by the new plan, and optionally clean the clips."""
    announce = progress()
    run, count = _analyze_one(
        tape, work, settings, stages, slug,
        tool_version=tool_version, progress=announce,
    )  # fmt: skip
    announce()
    clips = cs_cut.cut_tape(tape, run / cs_analyze.PLAN_NAME, enc, on_clip=on_clip)
    if clean and count > 0:
        clean_settings = cs_clean.CleanSettings(
            crf=enc.crf, preset=enc.preset, audio_bitrate=enc.audio_bitrate
        )
        return cs_clean_run.clean_or_raise(clips, clean_settings, tool_version=tool_version), count  # fmt: skip
    return clips, count


def run_analyze(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `analyze`: check tools and work folders, then analyze each tape in turn.

    Returns 0 when every tape passed and 1 when any failed; a usage problem or a missing
    tool raises before any tape is read. `tool_version` is recorded in each plan.
    """
    _require(ANALYZE_TOOLS)
    return _each_tape(args, functools.partial(_analyze_one, tool_version=tool_version))


def run_split(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `split`: analyze each tape, cut it by the plan, and clean the clips.

    Cleaning runs by default (video and audio) unless `--no-clean` is given or the
    plan has zero clips. The exit codes and the per-tape lines are analyze's; an OK
    line names the clean folder (or clips folder with `--no-clean` / zero clips). With
    --progress-lines each tape prints `tape: step <n> of 8` and
    `cut: clip <n> of <total>` before its own line.
    """
    _require(ANALYZE_TOOLS)
    counter = functools.partial(
        cs_progress.step_counter, "tape", "step", cs_progress.SPLIT_STEPS,
        cs_progress.print_flushed,
    )  # fmt: skip
    progress = counter if args.progress_lines else lambda: cs_progress.silent
    on_clip = cs_progress.print_cut_progress if args.progress_lines else None
    step = functools.partial(
        _split_one, tool_version=tool_version, enc=encode_from(args),
        progress=progress, on_clip=on_clip, clean=not args.no_clean,
    )  # fmt: skip
    return _each_tape(args, step, need_cut=True, need_clean=not args.no_clean)


def run_replan(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `replan`: decide again from a signals file and print the new run folder.

    An unreadable or malformed signals file, or a refused work folder, raises before
    any folder is made. `tool_version` is recorded in the plan.
    """
    decide = _config_from(DecideConfig, args, DECIDE_DEST)
    run = cs_replan.replan(args.signals, args.work, decide, tool_version=tool_version)
    # The run folder is the command's result: stdout, as _report_one explains.
    print(cs_names.printable(str(run)), file=sys.stdout)
    return 0


def run_cut(args: argparse.Namespace) -> int:
    """Handle `cut`: cut one tape by its plan and print the clips folder.

    A missing program, or a plan inside an input folder, raises before anything is read.
    """
    _require(CUT_TOOLS)
    cs_area.check_output_allowed(args.plan.parent, [args.input])
    # The clips folder is the command's result: stdout, as _report_one explains.
    print(
        cs_names.printable(
            str(cs_cut.cut_tape(args.input, args.plan, encode_from(args)))
        ),
        file=sys.stdout,
    )
    return 0


def run_synth(args: argparse.Namespace) -> int:
    """Handle `synth`: parse the recipe, write the tape, print its path."""
    recipe = (
        cs_synth.DEFAULT_RECIPE
        if args.recipe is None
        else cs_recipe.parse_recipe(args.recipe)
    )
    out = cs_synth_write.write_tape(
        args.out, recipe, width=args.width, height=args.height, seed=args.seed
    )
    # The tape's path is the command's result: stdout, as _report_one explains.
    print(cs_names.printable(str(out)), file=sys.stdout)
    return 0


def run_evaluate(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `evaluate`: score the plan by the hand clips, the list, or both; print, write.

    A missing program, or a plan folder inside the tape's, the hand clips', or the list's
    folder, raises before anything is read. Returns 1 when the gating recall (the list's
    when --truth is given, else the hand clips') is below --min-recall, else 0;
    `tool_version` is recorded in the result.
    """
    _require(EVALUATE_TOOLS)
    clips = [] if args.hand_dir is None else cs_evaluate.hand_clips(args.hand_dir)
    truth = [] if args.truth is None else [args.truth]
    cs_area.check_output_allowed(args.plan.parent, [args.input, *clips, *truth])
    evaluation = cs_evaluate.evaluate(
        args.input, args.plan, args.tolerance,
        hand_dir=args.hand_dir, truth_path=args.truth,
    )  # fmt: skip
    doc = cs_evaluate.result_doc(
        evaluation, tape=args.input, plan=args.plan, tolerance=args.tolerance,
        min_recall=args.min_recall, tool_version=tool_version,
    )  # fmt: skip
    out = cs_evaluate.publish_result(args.plan.parent, doc)
    # The summary is the command's result: stdout, as _report_one explains.
    for line in cs_evaluate.summary_lines(evaluation):
        print(cs_names.printable(line), file=sys.stdout)
    print(f"wrote {cs_names.printable(str(out))}", file=sys.stdout)
    return 0 if evaluation.recall >= args.min_recall else 1


def require_a_reference(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Exit 2 through `parser` unless --hand-dir, --truth, or both were given."""
    if args.hand_dir is None and args.truth is None:
        parser.error("give --hand-dir, --truth, or both")
