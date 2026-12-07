"""`compare --audio`'s run: a clip's excerpt of sound, unfiltered and after each variant.

compare_audio_clip probes the clip's first audio stream for its rate and channels,
renders the excerpt's audio unfiltered (after the baseline, if any) as the original, then
for each variant times the baseline (if any) then its filter, renders it, and checks the
file is written and as long as the original, within cs_compare_audio's tolerance, so the
two players stay in step. Every file is a WAV at the clip's own rate and channels,
capped by `-fs`, and one that reached its cap (cut, or decoded past it) is refused.
A variant whose ffmpeg fails, whose file is left empty or reached its cap, or whose length moved, is
recorded FAIL with a one-line reason, its part file removed, and the next one runs. A failed
original stops the run. Each file's levels are then read by volumedetect, for the page
to show under its player; a level pass that fails, or reads no level, fails nothing:
those levels are None, and the page says `levels not read`.

It keeps the picture run's rules (cs_compare_cli), by the same code in cs_compare_parts:
each output is written into a part file made exclusively and published, never
overwriting, into a new `compare` folder under the clip's work folder; the clip is only
read, fingerprinted first and confirmed unchanged on every way out.

Every ffmpeg and ffprobe call runs under cs_compare_parts.run_compare_audio's memory
bound, and the clip probe under run_compare's. The entry point assumes ffmpeg and
ffprobe are on PATH unless a test passes its own runner and prober.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cs_area
import cs_compare
import cs_compare_audio
import cs_compare_audio_page
import cs_compare_parts
import cs_names
import cs_proc
from cs_compare import CompareSettings
from cs_compare_audio import AudioExcerpt, AudioFacts, AudioResult, AudioRun, Levels
from cs_compare_variants import RESERVED_NAME, Variant
from cs_errors import InputError, ProcessError, UsageError
from cs_types import ProbeFacts

#: The shortest timing pass a speed is worked out from, as the picture run's: a pass
#: the clock could not see still gives a finite speed.
MIN_ELAPSED_S = 0.001
#: What check_written calls the original's file and a variant's, when ffmpeg left one empty.
ORIGINAL_LABEL, FILTERED_LABEL = "original audio", "filtered audio"

type Prober = Callable[[Path], ProbeFacts]
type Clock = Callable[[], float]
type Report = Callable[[AudioResult], None]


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
    excerpt: AudioExcerpt
    folder: Path
    runner: cs_proc.Runner
    clock: Clock

    @property
    def timeout(self) -> float:
        """The bound on any one pass over the excerpt, as the picture run's."""
        return cs_compare.run_timeout(self.excerpt.seconds)

    def final(self, name: str) -> Path:
        """Where the audio of the variant `name` (or the original) is published."""
        return (
            self.folder / cs_compare_audio.AUDIO_DIR / cs_compare_audio.audio_name(name)
        )

    def relative(self, path: Path) -> str:
        """`path` relative to the compare folder, with forward slashes, for the page."""
        return path.relative_to(self.folder).as_posix()


def _ignore(_result: AudioResult) -> None:
    """The default report: nothing."""


def _reason(job: _Job, exc: Exception) -> str:
    """A variant's failure as one line naming files, never the folders they sit in.

    The picture run's way: ffmpeg names each file in full, so the clip's folder, as given
    and made absolute, and the compare folder are cut out as the line is chosen.
    """
    folders = (job.clip.parent, Path(os.path.abspath(job.clip)).parent, job.folder)
    return cs_compare.failure_reason(
        cs_names.error_text(exc), (job.ffmpeg, job.ffprobe), folders
    )


def _duration(job: _Job, audio: Path) -> float | None:
    """The length ffprobe reads for `audio`, or None when it reads none."""
    argv = cs_compare_audio.duration_probe_argv(job.ffprobe, audio)
    return cs_compare_audio.parse_duration(job.runner(argv, job.timeout).stdout)


def _levels(job: _Job, audio: Path) -> Levels | None:
    """The levels volumedetect reads in `audio`; None when its pass fails or reads none.

    Levels only caption a player, so a level pass never fails the file it measures.
    """
    argv = cs_compare_audio.levels_argv(job.ffmpeg, audio)
    try:
        stderr = job.runner(argv, job.timeout).stderr
    except ProcessError:
        return None
    return cs_compare_audio.parse_levels(stderr)


def _original(job: _Job) -> tuple[float, Levels | None]:
    """Render, measure, and publish the original; its length and levels.

    Any failure stops the run, as a failed unfiltered still stops the picture run, and
    an excerpt that decodes to no audio, or to more than its length or its size cap, is
    a UsageError. A level pass that fails, or reads none, gives None levels and stops
    nothing.
    """
    final = job.final(RESERVED_NAME)
    parts = cs_compare_parts.make_parts([final])
    pending = list(parts)
    argv = cs_compare_audio.original_audio_argv(
        job.ffmpeg, job.clip, job.excerpt, parts[0]
    )
    try:
        job.runner(argv, job.timeout)
        cs_compare_parts.check_written(parts, [ORIGINAL_LABEL])
        cs_compare_audio.check_original_size(
            parts[0].stat().st_size, cs_compare_audio.wav_cap(job.excerpt), job.excerpt
        )
        seconds = cs_compare_audio.original_seconds(
            _duration(job, parts[0]), job.excerpt
        )
        levels = _levels(job, parts[0])
        cs_compare_parts.publish_parts(parts, [final], pending, [])
    finally:
        cs_compare_parts.remove_parts(pending)
    return seconds, levels


def _unclaim(folder: Path) -> None:
    """Remove `folder`'s empty `audio/`, then `folder` itself, when each is empty.

    Each rmdir stands alone: rmdir never deletes a file, so a folder another program has
    written into fails it, and is not compare's to remove.
    """
    try:
        (folder / cs_compare_audio.AUDIO_DIR).rmdir()
    except OSError:
        # Not empty, or already gone: another program's file in it is left alone.
        pass
    try:
        folder.rmdir()
    except OSError:
        # Not empty, or already gone, as above: compare removes only what it left empty.
        pass


def _original_or_unclaim(job: _Job) -> tuple[float, Levels | None]:
    """_original's result; the claimed folder is removed when _original refuses the clip.

    Every refusal there, an excerpt holding no audio and one decoding to more than its
    length or its size cap, is found only by rendering, after the folder is claimed. _original has removed its
    part by then, so the empty folder left is taken back before the UsageError goes on
    as it was.
    """
    try:
        return _original(job)
    except UsageError:
        _unclaim(job.folder)
        raise


def _render(job: _Job, variant: Variant, original: float) -> None:
    """Render the variant into its part, check it, and publish it.

    ProcessError when ffmpeg fails, leaves the file empty, or writes it up to its size
    cap, or the file's length is not the `original`'s within the tolerance; the part is
    removed on every way out.
    """
    final = job.final(variant.name)
    parts = cs_compare_parts.make_parts([final])
    pending = list(parts)
    argv = cs_compare_audio.audio_render_argv(
        job.ffmpeg, job.clip, job.excerpt, variant, parts[0]
    )
    try:
        job.runner(argv, job.timeout)
        cs_compare_parts.check_written(parts, [FILTERED_LABEL])
        cs_compare_audio.check_filtered_size(
            parts[0].stat().st_size, cs_compare_audio.wav_cap(job.excerpt)
        )
        cs_compare_audio.check_duration(_duration(job, parts[0]), original)
        cs_compare_parts.publish_parts(parts, [final], pending, [])
    finally:
        cs_compare_parts.remove_parts(pending)


def _run_variant(job: _Job, variant: Variant, original: float) -> AudioResult:
    """Time, render, and measure one variant; a failure is its result, not the run's.

    The speed is the `original`'s measured length over the timing pass, since a sound
    that ends inside the excerpt is shorter than the excerpt. The level pass comes after
    the file is published and fails nothing: a pass that fails, or reads none, leaves
    the variant OK with None levels.
    """
    try:
        began = job.clock()
        argv = cs_compare_audio.audio_timing_argv(
            job.ffmpeg, job.clip, job.excerpt, variant
        )
        job.runner(argv, job.timeout)
        elapsed = job.clock() - began
        _render(job, variant, original)
    except (ProcessError, InputError, UsageError, OSError) as exc:
        # A full disk or a refused permission fails this variant, not the whole run, so
        # compare.json is still written, as in a picture run.
        return AudioResult(variant, _reason(job, exc), None, None, None, None)
    final = job.final(variant.name)
    speed = original / max(elapsed, MIN_ELAPSED_S)
    return AudioResult(
        variant, None, elapsed, speed, job.relative(final), _levels(job, final)
    )


def _measure(
    ffprobe: str, clip: Path, settings: CompareSettings, seams: _Seams
) -> tuple[AudioExcerpt, AudioFacts]:
    """The excerpt as compared, and the clip's audio streams; no writes.

    UsageError when the clip has no audio stream, or the excerpt starts past its end.
    """
    facts = seams.prober(clip)
    argv = cs_compare_audio.audio_probe_argv(ffprobe, clip)
    # The excerpt is not known until the stream is, and is never longer than asked for.
    stdout = seams.runner(argv, cs_compare.run_timeout(settings.seconds)).stdout
    audio = cs_compare_audio.parse_audio_probe(stdout)
    if audio is None:
        raise UsageError(f"{clip.name} has no audio stream to compare")
    excerpt = cs_compare_audio.audio_excerpt_of(
        facts, audio, settings.start, settings.seconds, settings.baseline
    )
    return excerpt, audio


def _compare(
    clip: Path, root: Path, settings: CompareSettings, tool_version: str, seams: _Seams
) -> tuple[Path, tuple[AudioResult, ...]]:
    """compare_audio_clip's run, from the probe to the pages, while the clip is fingerprinted."""
    ffmpeg = cs_compare_parts.program("ffmpeg", seams.runner)
    ffprobe = cs_compare_parts.program("ffprobe", seams.runner)
    excerpt, audio = _measure(ffprobe, clip, settings, seams)
    cs_compare_audio.check_audio_bytes(excerpt, len(settings.variants))
    folder = cs_compare_parts.claim_folder(root, clip, (cs_compare_audio.AUDIO_DIR,))
    job = _Job(ffmpeg, ffprobe, clip, excerpt, folder, seams.runner, seams.clock)
    seconds, levels = _original_or_unclaim(job)
    results: list[AudioResult] = []
    for variant in settings.variants:
        results.append(_run_variant(job, variant, seconds))
        seams.report(results[-1])
    run = AudioRun(
        tool_version, clip.name, excerpt, audio.streams,
        job.relative(job.final(RESERVED_NAME)), seconds, levels, tuple(results),
    )  # fmt: skip
    cs_compare_parts.publish_page(
        folder / cs_compare.JSON_NAME, cs_compare_audio_page.audio_json(run)
    )
    cs_compare_parts.publish_page(
        folder / cs_compare.HTML_NAME, cs_compare_audio_page.audio_html(run)
    )
    return folder, run.results


def compare_audio_clip(
    clip: Path,
    work: Path | None,
    settings: CompareSettings,
    *,
    tool_version: str,
    runner: cs_proc.Runner = cs_compare_parts.run_compare_audio,
    prober: Prober = cs_compare_parts.probe_clip,
    clock: Clock = time.monotonic,
    report: Report = _ignore,
) -> tuple[Path, tuple[AudioResult, ...]]:
    """Compare every audio variant on the excerpt of `clip`; the folder and the results.

    `settings.stills` is ignored. Everything is checked before any write: the work
    folder (`work`, or the one beside the clip's inputs folder), the clip, its audio
    stream, and the excerpt. Each result is handed to `report` as it is made. The clip
    is fingerprinted first and checked on every way out: InputChangedError, after the
    pages are written, when it changed during the run, and chained from the error that
    stopped a run that failed.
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
