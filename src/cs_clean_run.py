"""One clean run over a clips folder: checks first, then each clip cleaned, then the record.

`clean_clips` checks everything before any write: the clips folder, that it holds a
clip, that the folder beside it may be written, and every clip's fingerprint. It then
claims a new `clean` folder beside the clips folder (`clean-2` when that is taken) and
cleans each clip in name order: probe it, measure it with idet, choose whether to
deinterlace it, run the chain into a part file clean created exclusively, probe the
result against the source, confirm the source unchanged, and publish the result under
the clip's own name through cs_publish, which never overwrites. Every pass reads the
clip as mp4, whatever its content says, under cs_probe's demuxer whitelist. A clip that
fails, camsplit's own errors and an OSError alike (a full disk, a refused permission),
is recorded with a one-line reason naming files only, never a folder, its part file
removed while it is still clean's, and the next one runs. clean.json is written last,
and every clip is confirmed unchanged on every way out.

Every ffmpeg call runs under run_clean's memory bound, and every ffprobe read of a clip
or its cleaned part under cs_compare_parts.run_compare's: it is the same command line as
compare's clip probe. The entry point assumes ffmpeg and ffprobe are on PATH unless a
test passes its own runner and prober.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cs_area
import cs_clean
import cs_compare
import cs_compare_parts
import cs_names
import cs_poster
import cs_probe
import cs_proc
from cs_clean import CleanSettings, Deinterlace
from cs_clean_record import CleanRun, ClipResult, Skipped, clean_json
from cs_compare import IdetCounts
from cs_errors import InputChangedError, InputError, ProcessError, UsageError
from cs_publish import publish_bytes, publish_file
from cs_types import ProbeFacts

type Prober = Callable[[Path], ProbeFacts]
type Report = Callable[[ClipResult], None]


class PosterAttacher(Protocol):
    """Callback that attaches a poster frame to a cleaned part file."""

    def __call__(
        self, ffmpeg: str, clip: Path, duration: float, /, *, runner: cs_proc.Runner
    ) -> bool:
        """Attach a poster frame to `clip` and return True on success."""
        ...  # pragma: no cover - protocol signature only


#: The memory one clean ffmpeg call's process tree may use: far over what it needs, so
#: only a runaway trips it. Measured on ffmpeg 9 over a 20 s 720x480 clip with the full
#: chain (bwdif, the band, the chroma shift, hqdn3d): the encode at x264 medium with the
#: audio copied peaked at 176 MiB plainly and 245 MiB under guard malloc, at veryslow
#: with --audio's chain 277 / 398 MiB; the idet pass at 42 / 92 MiB. A clip larger than
#: standard definition costs more; the bound leaves room for that without having been
#: measured there.
CLEAN_MEMORY_LIMIT = 4 << 30


@dataclass(frozen=True)
class _Job:
    """What every clip of one run shares: the programs, the settings, and the folder."""

    ffmpeg: str
    ffprobe: str
    settings: CleanSettings
    folder: Path
    runner: cs_proc.Runner
    prober: Prober
    poster: PosterAttacher


@dataclass
class _Progress:
    """What one clip has learned so far, so a failure records as much as is known."""

    idet: IdetCounts | None = None
    deinterlace: Deinterlace | None = None
    chain: str | None = None


def run_clean(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run one clean ffmpeg call as cs_proc.run does, under its memory bound."""
    return cs_proc.run_bounded(argv, timeout, memory_limit=CLEAN_MEMORY_LIMIT)


#: The runners that start the real programs, so are given each program's path on PATH.
_REAL_RUNNERS: tuple[cs_proc.Runner, ...] = (cs_proc.run, run_clean)


def probe_clip(
    path: Path, *, runner: cs_proc.Runner = cs_compare_parts.run_compare
) -> ProbeFacts:
    """How clean probes a clip and its cleaned part: as CLIP_DEMUXER, never as its content.

    By default through compare's runner, whose bound and stress test cover this very
    command line (compare's clip probe forces the same demuxer).
    """
    return cs_probe.probe(
        path, runner=runner, demuxer=cs_clean.CLIP_DEMUXER,
        ffprobe=cs_compare_parts.program("ffprobe", runner),
    )  # fmt: skip


def _ignore(_result: ClipResult) -> None:
    """The default report: nothing."""


def find_clips(clips_dir: Path) -> tuple[list[Path], list[Skipped]]:
    """The clips in `clips_dir` in name order, and every other entry with its reason.

    InputError when `clips_dir` is not a folder or holds no clip.
    """
    if not clips_dir.is_dir():
        raise InputError(f"{clips_dir} is not a folder of clips")
    clips: list[Path] = []
    skipped: list[Skipped] = []
    try:
        entries = sorted(clips_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise InputError(f"cannot read {clips_dir}: {exc}") from exc
    for entry in entries:
        reason = cs_clean.skip_reason(entry)
        if reason is None:
            clips.append(entry)
        else:
            skipped.append(Skipped(entry.name, reason))
    if not clips:
        raise InputError(f"{clips_dir} holds no {cs_clean.CLIP_SUFFIX} clip")
    return clips, skipped


def _program(name: str, runner: cs_proc.Runner) -> str:
    """The program `name` to run: its absolute path for a real runner, else its name."""
    return cs_proc.require_tool(name) if runner in _REAL_RUNNERS else name


def _no_poster(
    _ffmpeg: str, _clip: Path, _duration: float, *, runner: cs_proc.Runner
) -> bool:
    """No-op poster attacher used when a test passes a fake ffmpeg runner."""
    return False


def _default_poster(runner: cs_proc.Runner) -> PosterAttacher:
    """Attach a real poster for real runners, and skip under fake unit-test runners."""
    return cs_poster.attach_poster if runner in _REAL_RUNNERS else _no_poster


def _make_part(part: Path) -> None:
    """Create `part` empty and exclusively, so ffmpeg's `-y` can only overwrite ours."""
    try:
        part.open("xb").close()
    except FileExistsError as exc:
        raise ProcessError(
            f"{part.name} is taken by another program; it is left as it is"
        ) from exc


def _publish(part: Path, final: Path) -> None:
    """Publish the finished `part` as `final`; UsageError if another program took it."""
    try:
        publish_file(part, final)
    except FileExistsError as exc:
        raise UsageError(
            f"{final.name} already exists; an output is never overwritten"
        ) from exc


def _publish_record(final: Path, payload: bytes) -> None:
    """Publish clean.json's bytes; UsageError if another program took the name."""
    try:
        publish_bytes(final, payload)
    except FileExistsError as exc:
        raise UsageError(
            f"{final} already exists; an output is never overwritten"
        ) from exc


def _measure(job: _Job, clip: Path, facts: ProbeFacts, seen: _Progress) -> None:
    """Read the clip's idet counts, choose its deinterlace, and build its chain."""
    argv = cs_clean.idet_argv(job.ffmpeg, clip)
    stderr = job.runner(argv, cs_clean.run_timeout(facts.duration)).stderr
    seen.idet = cs_compare.parse_idet(stderr)
    seen.deinterlace = cs_clean.choose_deinterlace(job.settings.deinterlace, seen.idet)
    seen.chain = cs_clean.filter_chain(job.settings, seen.deinterlace, fps=facts.fps)


def _encode(
    job: _Job, clip: Path, facts: ProbeFacts, chain: str, before: cs_area.InputPrint
) -> None:
    """Clean `clip` into its part, check the result and the source, then publish it."""
    part = job.folder / cs_clean.part_name(clip.name)
    _make_part(part)
    owned = True
    try:
        argv = cs_clean.encode_argv(job.ffmpeg, clip, chain, job.settings, part)
        job.runner(argv, cs_clean.run_timeout(facts.duration))
        cs_clean.check_cleaned(facts, job.prober(part), audio=job.settings.audio)
        job.poster(job.ffmpeg, part, facts.duration, runner=job.runner)
        cs_area.confirm_unchanged(clip, before)
        # publish_file removes the part on every route, so from here the name may be
        # another program's: clean stops owning it before the handover.
        owned = False
        _publish(part, job.folder / clip.name)
    finally:
        if owned:
            # Ours: created exclusively above and not yet handed on.
            part.unlink(missing_ok=True)


def os_error_reason(exc: OSError) -> str:
    """An OSError as `<file name>: <what went wrong>`, the folder left out; else its words."""
    raw_name = exc.filename
    if isinstance(raw_name, bytes):
        name: str | None = raw_name.decode("utf-8", "surrogateescape")
    elif isinstance(raw_name, str):
        name = raw_name
    else:
        name = None
    if name is None or exc.strerror is None:
        return cs_names.error_text(exc)
    return f"{Path(name).name}: {exc.strerror}"


def _failed(job: _Job, clip: Path, seen: _Progress, message: str) -> ClipResult:
    """The clip's FAIL result: `message` as one line naming files, never a folder.

    ffmpeg and ffprobe name each file in full, so the clips folder, the clean folder,
    and the folder holding both are cut out as the line is chosen.
    """
    folders = (clip.parent, job.folder, clip.parent.parent)
    reason = cs_compare.failure_reason(message, (job.ffmpeg, job.ffprobe), folders)
    return ClipResult(clip.name, seen.idet, seen.deinterlace, seen.chain, reason)


def _clean_one(job: _Job, clip: Path, before: cs_area.InputPrint) -> ClipResult:
    """Clean one clip; a failure is its result, not the run's."""
    seen = _Progress()
    try:
        facts = job.prober(clip)
        cs_clean.check_rate(facts)
        cs_clean.check_band_fits(job.settings, facts)
        _measure(job, clip, facts, seen)
        assert seen.chain is not None  # set by _measure
        _encode(job, clip, facts, seen.chain, before)
    except (ProcessError, InputError, UsageError) as exc:
        return _failed(job, clip, seen, str(exc))
    except OSError as exc:
        # A full disk or a refused permission fails this clip, not the whole run.
        return _failed(job, clip, seen, os_error_reason(exc))
    return ClipResult(clip.name, seen.idet, seen.deinterlace, seen.chain, None)


def _check_start(
    clips_dir: Path,
) -> tuple[list[Path], list[Skipped], list[cs_area.InputPrint]]:
    """Every check before any write: the folder, its clips, the target, the fingerprints."""
    clips, skipped = find_clips(clips_dir)
    cs_area.check_output_allowed(clips_dir.parent / cs_clean.CLEAN_STEM, clips)
    prints = [cs_area.fingerprint_input(clip) for clip in clips]
    return clips, skipped, prints


def _confirm_all(clips: Sequence[Path], prints: Sequence[cs_area.InputPrint]) -> None:
    """InputChangedError naming the first clip that changed since it was fingerprinted."""
    for clip, before in zip(clips, prints, strict=True):
        cs_area.confirm_unchanged(clip, before)


def _raise_if_changed(
    clips: Sequence[Path], prints: Sequence[cs_area.InputPrint], exc: Exception
) -> None:
    """While `exc` propagates: InputChangedError from it if any clip changed meanwhile."""
    try:
        _confirm_all(clips, prints)
    except InputChangedError as changed:
        raise changed from exc


def clean_clips(
    clips_dir: Path,
    settings: CleanSettings,
    *,
    tool_version: str,
    runner: cs_proc.Runner = run_clean,
    prober: Prober = probe_clip,
    report: Report = _ignore,
    poster: PosterAttacher | None = None,
) -> tuple[Path, CleanRun]:
    """Clean every clip in `clips_dir`; return the new folder and the run's record.

    Each result is handed to `report` as it is made. Every clip is fingerprinted before
    any write and checked on every way out: InputChangedError, after clean.json is
    written, when one changed during the run, and chained from the error that stopped a
    run that failed.
    """
    # Absolute, so the folder beside it is a real sibling even for `.`; links kept.
    clips_dir = Path(os.path.abspath(clips_dir))
    clips, skipped, prints = _check_start(clips_dir)
    try:
        folder = cs_area.claim_first_free(
            lambda: cs_area.next_free(clips_dir.parent, cs_clean.CLEAN_STEM), Path.mkdir
        )
        job = _Job(
            _program("ffmpeg", runner), _program("ffprobe", runner),
            settings, folder, runner, prober,
            _default_poster(runner) if poster is None else poster,
        )  # fmt: skip
        results: list[ClipResult] = []
        for clip, before in zip(clips, prints, strict=True):
            results.append(_clean_one(job, clip, before))
            report(results[-1])
        run = CleanRun(
            tool_version, clips_dir.name, settings, tuple(results), tuple(skipped)
        )
        _publish_record(folder / cs_clean.RECORD_NAME, clean_json(run))
    except Exception as exc:
        _raise_if_changed(clips, prints, exc)
        raise
    _confirm_all(clips, prints)
    return folder, run


def clean_or_raise(
    clips_dir: Path, settings: CleanSettings, *, tool_version: str
) -> Path:
    """Clean every clip in `clips_dir` and return the folder; ProcessError on clip failure."""
    folder, run = clean_clips(clips_dir, settings, tool_version=tool_version)
    failed = [r for r in run.results if not r.ok]
    if failed:
        raise ProcessError(
            f"clean failed on {len(failed)} of {len(run.results)} clip(s): "
            f"{failed[0].reason}"
        )
    return folder
