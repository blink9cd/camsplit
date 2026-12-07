"""The `compare` command: its parser, its runner, and one run over a clip's excerpt.

`compare_clip` measures the excerpt's interlacing with idet, which also counts the frames
it decodes to, and with a --baseline measures the picture after it (cs_compare_baseline),
takes the unfiltered stills, then for each variant times the baseline (if any) then its
filter, and renders, in one decode, the side-by-side video and the filtered stills. A variant
whose ffmpeg fails, leaves an output unwritten, or whose filter changed the picture's size
or frame count, is recorded FAIL with a one-line reason, its part files removed, and the
next one runs. Each output is written into a part file compare created exclusively, so
the only files it ever removes are its own, and published by cs_publish, which never
overwrites, into a new `compare` folder (`compare-2` when that is taken) under the clip's
work folder. The clip is only read: fingerprinted first and confirmed unchanged on every
way out, a failing one included.

The entry point assumes ffmpeg and ffprobe are on PATH unless a test passes its own
runner and prober.
"""

from __future__ import annotations

import argparse
import functools
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cs_area
import cs_commands
import cs_compare
import cs_compare_audio_cli
import cs_compare_baseline
import cs_compare_page
import cs_compare_parts
import cs_compare_variants
import cs_names
import cs_proc
from cs_compare import CompareRun, CompareSettings, Excerpt, IdetCounts, VariantResult
from cs_compare_audio import AudioResult
from cs_compare_variants import Variant
from cs_errors import InputError, ProcessError, UsageError
from cs_types import ProbeFacts

#: What compare needs on PATH, checked before the clip is read.
TOOLS = ("ffmpeg", "ffprobe")
#: The shortest timing pass a speed is worked out from, so a pass the clock could not
#: see still gives a finite speed.
MIN_ELAPSED_S = 0.001
HELP = "render a clip's excerpt before and after each cleanup filter"
DESCRIPTION = (
    "Render an excerpt of a clip beside itself after each cleanup filter, as a "
    "side-by-side video and stills, and time each filter, so the cleanup filters can "
    "be chosen by eye. With --audio it renders the clip's sound instead, an audio "
    "player per filter, so the audio filters can be chosen by ear. The clip is only "
    "read; a failing filter is reported and the rest still run."
)
EPILOG = (
    "Prerequisites: ffmpeg and ffprobe on PATH, the ffmpeg built with libx264 for a "
    "picture run (an --audio run encodes no video); compare exits 2 naming a missing "
    "program. Everything goes to a new WORK/<slug>/compare folder "
    "(compare-2 when compare is taken): compare.html, compare.json, stills/, and "
    "videos/, or with --audio audio/ in place of both. Exits 1 when any filter "
    "failed or the clip changed during the run."
)
VARIANTS_HELP = (
    "a JSON list of {name, filter} objects, 1 to "
    f"{cs_compare_variants.MAX_VARIANTS}; omitted, the built-in list"
)
BASELINE_HELP = (
    "a filter chain, held to the variants' checks, that both sides of every "
    "comparison start from"
)
#: Said in both options' help, so neither is read without the other.
STILLS_IGNORED = "--stills is ignored under --audio"
AUDIO_HELP = (
    "compare the clip's first audio stream instead of its picture: an audio player "
    "per variant beside the original's. --variants and --baseline then hold audio "
    f"filters; {STILLS_IGNORED}"
)

type Prober = Callable[[Path], ProbeFacts]
type Clock = Callable[[], float]
type Report = Callable[[VariantResult], None]


@dataclass(frozen=True)
class _Seams:
    """What a test replaces: the runner, the clip's prober, the clock, and the report."""

    runner: cs_proc.Runner
    prober: Prober
    clock: Clock
    report: Report


@dataclass(frozen=True)
class _Job:
    """What every pass of one run shares: the programs, the clip, the excerpt, the folder."""

    ffmpeg: str
    ffprobe: str
    clip: Path
    excerpt: Excerpt
    picks: tuple[int, ...]
    folder: Path
    runner: cs_proc.Runner
    clock: Clock


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `compare`; `tool_version` is recorded in each compare.json."""
    compare = commands.add_parser(
        "compare", help=HELP, description=DESCRIPTION, epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )  # fmt: skip
    compare.add_argument(
        "--input", type=Path, required=True, help="the clip to compare"
    )
    compare.add_argument(
        "--work",
        type=Path,
        default=None,
        help="the work folder; omitted, the work folder beside the clip's inputs folder",
    )
    compare.add_argument(
        "--start", type=cs_compare.start_option, metavar="SECONDS",
        default=cs_compare.DEFAULT_START_S, help="where the excerpt starts in the clip",
    )  # fmt: skip
    compare.add_argument(
        "--seconds", type=cs_compare.seconds_option, metavar="SECONDS",
        default=cs_compare.DEFAULT_SECONDS,
        help=f"the excerpt's length, at most {cs_compare.MAX_SECONDS:g}; "
        "cut short at the clip's end",
    )  # fmt: skip
    compare.add_argument(
        "--stills", type=cs_compare.stills_option, metavar="COUNT",
        default=cs_compare.DEFAULT_STILLS,
        help=f"stills per filter, {cs_compare.MIN_STILLS} to {cs_compare.MAX_STILLS}, "
        f"spread evenly over the excerpt; {STILLS_IGNORED}",
    )  # fmt: skip
    compare.add_argument("--variants", metavar="JSON", default=None, help=VARIANTS_HELP)
    compare.add_argument(
        "--baseline", metavar="FILTERS", default=None, help=BASELINE_HELP
    )
    compare.add_argument("--audio", action="store_true", help=AUDIO_HELP)
    compare.set_defaults(
        handler=functools.partial(run_compare, tool_version=tool_version)
    )


def _print_result(result: VariantResult | AudioResult) -> None:
    """Print one variant's OK or FAIL line: the command's result, so stdout.

    The reason, which can quote a file name, is printed escaped, so it forges no line.
    """
    if result.ok:
        print(
            f"OK {result.variant.name} ({result.realtime:.2f}x real time)",
            file=sys.stdout,
        )
    else:
        reason = cs_names.printable(result.reason or "")
        print(f"FAIL {result.variant.name}: {reason}", file=sys.stdout)


def _settings(args: argparse.Namespace) -> CompareSettings:
    """The run's settings, the variants and baseline held to the run's kind of rules.

    Under --audio they are held to the audio rules, so a picture filter is refused, as
    an audio filter is without it.
    """
    rules = (
        cs_compare_variants.AUDIO_RULES
        if args.audio
        else cs_compare_variants.PICTURE_RULES
    )
    variants = (
        rules.defaults
        if args.variants is None
        else cs_compare_variants.parse_variants(args.variants, rules)
    )
    baseline = (
        None
        if args.baseline is None
        else cs_compare_variants.parse_baseline(args.baseline, rules)
    )
    return CompareSettings(args.start, args.seconds, args.stills, variants, baseline)


def run_compare(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `compare`: check the tools, parse the variants and baseline, run, print.

    With --audio the run is cs_compare_audio_cli's. Returns 0 when every variant passed
    and 1 when any failed; an input that changed raises, and exits 1, after the pages
    are written.
    """
    for tool in TOOLS:
        cs_proc.require_tool(tool)
    settings = _settings(args)
    oks: list[bool]
    if args.audio:
        folder, sounds = cs_compare_audio_cli.compare_audio_clip(
            args.input, args.work, settings, tool_version=tool_version,
            report=_print_result,
        )  # fmt: skip
        oks = [r.ok for r in sounds]
    else:
        folder, results = compare_clip(
            args.input, args.work, settings, tool_version=tool_version,
            report=_print_result,
        )  # fmt: skip
        oks = [r.ok for r in results]
    print(f"-> {cs_names.printable(str(folder))}", file=sys.stdout)
    return 0 if all(oks) else 1


def _ignore(_result: VariantResult) -> None:
    """The default report: nothing."""


def _still_paths(job: _Job, name: str) -> list[Path]:
    """The final path of each of `name`'s stills, one per pick."""
    stills = job.folder / cs_compare.STILLS_DIR
    return [
        stills / cs_compare.still_name(name, i) for i in range(1, len(job.picks) + 1)
    ]


def _still_labels(job: _Job) -> list[str]:
    """What each still is, for a message naming one ffmpeg never wrote."""
    return [f"still of frame {pick}" for pick in job.picks]


def _relative(job: _Job, paths: Sequence[Path]) -> tuple[str, ...]:
    """Each path relative to the compare folder, with forward slashes, for the page."""
    return tuple(p.relative_to(job.folder).as_posix() for p in paths)


def _original_stills(job: _Job) -> tuple[str, ...]:
    """Take and publish the unfiltered stills; any failure stops the run."""
    finals = _still_paths(job, cs_compare_variants.RESERVED_NAME)
    parts = cs_compare_parts.make_parts(finals)
    pending = list(parts)
    argv = cs_compare.original_stills_argv(
        job.ffmpeg, job.clip, job.excerpt, job.picks, parts
    )
    try:
        job.runner(argv, cs_compare.run_timeout(job.excerpt.seconds))
        cs_compare_parts.check_written(parts, _still_labels(job))
        cs_compare_parts.publish_parts(parts, finals, pending, [])
    finally:
        cs_compare_parts.remove_parts(pending)
    return _relative(job, finals)


def _confirm_stack(job: _Job, video: Path) -> None:
    """ProcessError unless `video` is the excerpt twice over, side by side, in step."""
    argv = cs_compare.stack_probe_argv(job.ffprobe, video)
    stdout = job.runner(argv, cs_compare.run_timeout(job.excerpt.seconds)).stdout
    cs_compare.check_stack(cs_compare.parse_stack_probe(stdout), job.excerpt)


def _explain_size(job: _Job, variant: Variant) -> None:
    """After a failed render: ProcessError saying so if the filter changed the size.

    Called while the render's error is handled, so a size reason raised here carries it
    as its context; otherwise the render's own error is the one reported.
    """
    argv = cs_compare.size_probe_argv(job.ffmpeg, job.clip, job.excerpt, variant)
    try:
        stderr = job.runner(argv, cs_compare.run_timeout(job.excerpt.seconds)).stderr
    except ProcessError:
        # The probe failing too says nothing new: the render's error is reported.
        return
    reason = cs_compare.size_change(cs_compare.parse_output_size(stderr), job.excerpt)
    if reason is not None:
        raise ProcessError(reason)


def _render(
    job: _Job, variant: Variant, finals: Sequence[Path], published: list[Path]
) -> None:
    """Render the variant's stills and video into parts, confirm, and publish them.

    `finals` is each still then the video, the order they are published in, so a
    collision partway has published only stills; `published` records each one.
    """
    parts = cs_compare_parts.make_parts(finals)
    pending = list(parts)
    argv = cs_compare.render_argv(
        job.ffmpeg, job.clip, job.excerpt, variant, job.picks, parts[-1], parts[:-1]
    )
    try:
        try:
            job.runner(argv, cs_compare.run_timeout(job.excerpt.seconds))
        except ProcessError:
            _explain_size(job, variant)
            raise
        cs_compare_parts.check_written(
            parts, [*_still_labels(job), "side-by-side video"]
        )
        _confirm_stack(job, parts[-1])
        cs_compare_parts.publish_parts(parts, finals, pending, published)
    finally:
        cs_compare_parts.remove_parts(pending)


def _reason(job: _Job, exc: Exception) -> str:
    """A variant's failure as one line naming files, never the folders they sit in.

    ffmpeg names each file in full, so the clip's folder, as given and made absolute,
    and the compare folder are cut out as the line is chosen.
    """
    folders = (job.clip.parent, Path(os.path.abspath(job.clip)).parent, job.folder)
    return cs_compare.failure_reason(
        cs_names.error_text(exc), (job.ffmpeg, job.ffprobe), folders
    )


def _run_variant(job: _Job, variant: Variant) -> VariantResult:
    """Time and render one variant; a failure is its result, not the run's."""
    timeout = cs_compare.run_timeout(job.excerpt.seconds)
    video = job.folder / cs_compare.VIDEOS_DIR / cs_compare.video_name(variant.name)
    stills = _still_paths(job, variant.name)
    published: list[Path] = []
    try:
        began = job.clock()
        job.runner(
            cs_compare.timing_argv(job.ffmpeg, job.clip, job.excerpt, variant), timeout
        )
        elapsed = job.clock() - began
        _render(job, variant, [*stills, video], published)
    except (ProcessError, InputError, UsageError, OSError) as exc:
        # A full disk or a refused permission fails this variant, not the whole run, so
        # compare.json is still written. The video is published last, so whatever was
        # published is stills.
        return VariantResult(
            variant, _reason(job, exc), None, None, _relative(job, published), None
        )
    speed = job.excerpt.seconds / max(elapsed, MIN_ELAPSED_S)
    [video_rel] = _relative(job, [video])
    return VariantResult(
        variant, None, elapsed, speed, _relative(job, stills), video_rel
    )


def _measure(
    ffmpeg: str, clip: Path, settings: CompareSettings, seams: _Seams
) -> tuple[Excerpt, IdetCounts | None, IdetCounts | None]:
    """The excerpt as compared, the source's idet counts, and the baseline's; no writes.

    The excerpt's frames are those idet saw; with a baseline, its size and frames are
    the picture's after it, measured by a second pass.
    """
    excerpt = cs_compare.excerpt_of(
        seams.prober(clip), settings.start, settings.seconds
    )
    timeout = cs_compare.run_timeout(excerpt.seconds)
    argv = cs_compare.idet_argv(ffmpeg, clip, excerpt)
    idet = cs_compare.parse_idet(seams.runner(argv, timeout).stderr)
    excerpt = cs_compare.with_decoded_frames(excerpt, idet)
    if settings.baseline is None:
        return excerpt, idet, None
    argv = cs_compare_baseline.baseline_argv(ffmpeg, clip, excerpt, settings.baseline)
    stderr = seams.runner(argv, timeout).stderr
    based, after = cs_compare_baseline.apply_baseline(
        excerpt, settings.baseline, stderr
    )
    return based, idet, after


def _compare(
    clip: Path, root: Path, settings: CompareSettings, tool_version: str, seams: _Seams
) -> tuple[Path, tuple[VariantResult, ...]]:
    """compare_clip's run, from the probe to the pages, while the clip is fingerprinted."""
    ffmpeg = cs_compare_parts.program("ffmpeg", seams.runner)
    excerpt, idet, baseline_idet = _measure(ffmpeg, clip, settings, seams)
    picks = cs_compare.still_picks(settings.stills, excerpt.frames)
    folder = cs_compare_parts.claim_folder(
        root, clip, (cs_compare.STILLS_DIR, cs_compare.VIDEOS_DIR)
    )
    job = _Job(
        ffmpeg, cs_compare_parts.program("ffprobe", seams.runner),
        clip, excerpt, picks, folder, seams.runner, seams.clock,
    )  # fmt: skip
    originals = _original_stills(job)
    results: list[VariantResult] = []
    for variant in settings.variants:
        results.append(_run_variant(job, variant))
        seams.report(results[-1])
    run = CompareRun(
        tool_version, clip.name, excerpt, idet, picks, originals, tuple(results),
        baseline_idet,
    )  # fmt: skip
    cs_compare_parts.publish_page(
        folder / cs_compare.JSON_NAME, cs_compare_page.compare_json(run)
    )
    cs_compare_parts.publish_page(
        folder / cs_compare.HTML_NAME, cs_compare_page.compare_html(run)
    )
    return folder, run.results


def compare_clip(
    clip: Path,
    work: Path | None,
    settings: CompareSettings,
    *,
    tool_version: str,
    runner: cs_proc.Runner = cs_compare_parts.run_compare,
    prober: Prober = cs_compare_parts.probe_clip,
    clock: Clock = time.monotonic,
    report: Report = _ignore,
) -> tuple[Path, tuple[VariantResult, ...]]:
    """Compare every variant on the excerpt of `clip`; return the folder and the results.

    Everything is checked before any write: the work folder (`work`, or the one beside
    the clip's inputs folder), the clip, the excerpt, and the idet pass. Each result is
    handed to `report` as it is made. The clip is fingerprinted first and checked on
    every way out: InputChangedError, after the pages are written, when it changed
    during the run, and chained from the error that stopped a run that failed.
    """
    root = cs_area.work_root(clip, work)
    cs_area.refuse_a_file_as_work(root)
    cs_area.check_output_allowed(root, [clip])
    before = cs_area.fingerprint_input(clip)
    seams = _Seams(runner, prober, clock, report)
    try:
        folder, results = _compare(clip, root, settings, tool_version, seams)
    except Exception as exc:
        cs_compare_parts.raise_if_changed(clip, before, exc)
        raise
    cs_area.confirm_unchanged(clip, before)
    return folder, results
