"""The `categorize` run: vote each clip's date, copy it into a dated or undated folder.

Validates everything before any write (clips folders, plan inputs, work folder, settings,
tools/models, and output separation), starts the scene service unless off, and then
fingerprints every input. Acts clip by clip in tape order, publishing each copy (or hard
link) and six-line text record into a new `categorized/run-NN` folder; a single clip's
failure does not stop the run. Stops the scene service on every exit, confirms all inputs
against their fingerprints, writes `categorize.json`, and raises if any input changed.
Nothing is overwritten; each read gets an isolated scratch folder.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

import cs_area
import cs_categorize_inputs
import cs_categorize_names
import cs_categorize_overrides
import cs_categorize_resume
import cs_clip_txt
import cs_names
import cs_plan
import cs_progress
import cs_scene
import cs_scratch
import cs_titles
import cs_transcribe
import cs_vote
from cs_categorize_place import in_scratch, place_clip, publish_text, taken
from cs_categorize_record import ClipRecord, Settings, record_doc, tape_doc, tape_files
from cs_categorize_tools import SceneJob, Tools, require_tools, scene_service
from cs_categorize_types import (
    ClipSource,
    DateVote,
    Flag,
    Scene,
    TapeInputs,
    TitleRead,
    Transcript,
)
from cs_errors import CamsplitError, InputChangedError, UsageError

#: The folder under the work folder the run folders are made in, and the record's name.
CATEGORIZED_DIR, RECORD_NAME = "categorized", "categorize.json"
#: Why a clip no splits row names is not sorted.
UNMATCHED_REASON = (
    "no splits row names it, so its span is unknown; it is never guessed from its name"
)


@dataclass(frozen=True)
class Request:
    """What to categorize: the clips folders, the inputs named for them, and the work folder.

    `plan` and `splits` may only be given with a single clips folder; None finds them.
    """

    clips_dirs: tuple[Path, ...]
    plan: Path | None = None
    splits: Path | None = None
    work: Path | None = None
    settings: Settings = field(default_factory=Settings)
    resume: bool = False
    use_latest_signals: bool = False
    date_overrides: Path | None = None


class TitleReader(Protocol):
    """cs_titles.read_titles's shape."""

    def __call__(
        self, source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
    ) -> TitleRead:
        """The title lines read from the clip's frames."""


class Transcriber(Protocol):
    """cs_transcribe.transcribe's shape."""

    def __call__(
        self, clip: Path, *, duration: float, ffmpeg: str, whisper: str,
        model: Path, vad_model: Path, language: str, scratch: Path,
    ) -> Transcript:  # fmt: skip
        """The clip's transcript."""


class Describer(Protocol):
    """cs_scene.describe's shape."""

    def __call__(
        self, source: ClipSource, *, ffmpeg: str, port: int, model: str, scratch: Path,
        hidden: Sequence[Path] = (),
    ) -> Scene:  # fmt: skip
        """The clip's scene caption, its reason naming no folder of `hidden`."""


class SceneOpener(Protocol):
    """cs_categorize_tools.scene_service's shape."""

    def __call__(self, settings: Settings) -> AbstractContextManager[SceneJob]:
        """The run's caption service, held open while the run's clips are read."""


@dataclass(frozen=True)
class Seams:
    """The reads a test replaces.

    Titles from frames, the scene caption and its server, and the transcript.
    """

    read_titles: TitleReader = cs_titles.read_titles
    transcribe: Transcriber = cs_transcribe.transcribe
    describe: Describer = cs_scene.describe
    open_scene: SceneOpener = scene_service


#: What is told of each clip as soon as it is done.
type Report = Callable[[ClipRecord], None]


def _ignore(_record: ClipRecord) -> None:
    """The default report: nothing."""


@dataclass(frozen=True)
class Outcome:
    """The run folder made, and each clip's record, in tape order."""

    run_dir: Path
    records: tuple[ClipRecord, ...]


@dataclass(frozen=True)
class _Job:
    """What every clip of one run shares."""

    run_dir: Path
    settings: Settings
    tools: Tools
    scene: SceneJob
    seams: Seams
    report: Report
    tick: cs_progress.Announce
    prior: Mapping[Path, cs_categorize_resume.PriorClip] = field(default_factory=dict)
    prints: Mapping[Path, cs_area.InputPrint] = field(default_factory=dict)
    overrides: Mapping[str, cs_categorize_overrides.DateOverride] = field(default_factory=dict)  # fmt: skip


# --- validate -------------------------------------------------------------------------


def _check_settings(request: Request) -> None:
    """UsageError for a setting no run can use, or --plan or --splits with many folders."""
    share = request.settings.min_confidence
    if not (math.isfinite(share) and 0 < share <= 1):
        raise UsageError(f"--min-confidence must be above 0 and at most 1, not {share}")
    if len(request.clips_dirs) > 1:
        for option, given in (("--plan", request.plan), ("--splits", request.splits)):
            if given is not None:
                raise UsageError(f"{option} may only be given with one --clips-dir")


def _load_tapes(request: Request) -> list[TapeInputs]:
    """Each clips folder's inputs; UsageError for two folders of one tape."""
    tapes = [
        cs_categorize_inputs.load_tape_inputs(
            folder,
            plan=request.plan,
            splits=request.splits,
            use_latest_signals=request.use_latest_signals,
        )
        for folder in request.clips_dirs
    ]
    seen: dict[str, Path] = {}
    for tape in tapes:
        slug = tape.clips[0].tape_slug if tape.clips else None
        if slug is None:
            continue
        if slug in seen:
            raise UsageError(
                f"{seen[slug]} and {tape.clips_dir} hold clips of the same tape, "
                f"{slug}, whose copies would take the same names; categorize them "
                "in separate runs"
            )
        seen[slug] = tape.clips_dir
    return tapes


def _work_folder(explicit: Path | None, first: TapeInputs) -> Path:
    """`explicit`, else the work area holding the clips folder; UsageError if none."""
    if explicit is not None:
        return explicit.resolve()
    parents = first.clips_dir.parents
    for index, parent in enumerate(parents):
        if parent.name == cs_area.WORK_DIR_NAME:
            if index > 0 and parents[index - 1].name.startswith(cs_scratch.AREA_PREFIX):
                return parents[index - 1]
            return parent
    raise UsageError(
        f"{first.clips_dir} is not under a folder named '{cs_area.WORK_DIR_NAME}': "
        "pass --work to name the folder categorize writes in"
    )


def _device(path: Path) -> int:
    """The volume `path` is on."""
    return path.stat().st_dev


def _refuse_link_across_volumes(work: Path, tapes: Sequence[TapeInputs]) -> None:
    """UsageError when --link is given and the run folder's volume is not every clip's.

    The run folder does not exist yet, so its nearest existing folder stands in for it.
    """
    existing = next(p for p in (work, *work.parents) if p.exists())
    target = _device(existing)
    for tape in tapes:
        if _device(tape.clips_dir) != target:
            raise UsageError(
                f"--link needs {tape.clips_dir} and {work} on one volume, and they are "
                "not; run without --link, since a copy needs no shared volume"
            )


# --- act ------------------------------------------------------------------------------


def _hidden(job: _Job, source: ClipSource) -> tuple[Path, Path]:
    """The folders no reason about `source` names: its own folder, and the run folder."""
    return (source.path.parent, job.run_dir)


def _read_title(job: _Job, source: ClipSource) -> tuple[TitleRead, str | None]:
    """The clip's title lines, read in their own scratch folder, and any cleanup error."""
    return in_scratch(
        lambda scratch: job.seams.read_titles(
            source, ffmpeg=job.tools.ffmpeg, tesseract=job.tools.tesseract,
            scratch=scratch,
        ),
        lambda detail: TitleRead((), "failed", detail),
        _hidden(job, source),
    )  # fmt: skip


def _describe(job: _Job, source: ClipSource) -> tuple[Scene, str | None]:
    """The clip's scene caption, made in its own scratch folder, and any cleanup error.

    No caption is asked for, and no folder made, when this run skips it.
    """
    scene = job.scene
    if scene.skip is not None:
        return scene.skip, None
    return in_scratch(
        lambda scratch: job.seams.describe(
            source, ffmpeg=job.tools.ffmpeg, port=scene.port, model=scene.model,
            scratch=scratch, hidden=scene.hidden,
        ),
        lambda detail: Scene("", "failed", detail, scene.model),
        _hidden(job, source),
    )  # fmt: skip


def _transcribe(job: _Job, source: ClipSource) -> tuple[Transcript, str | None]:
    """The clip's transcript, made in its own scratch folder, and any cleanup error.

    No transcript is made, and no folder, when this run skips it: turned off, or under
    `auto` with its program or a model not installed.
    """
    s = job.settings
    if job.tools.transcript_skip is not None:
        return job.tools.transcript_skip, None
    return in_scratch(
        lambda scratch: job.seams.transcribe(
            source.path, duration=source.duration, ffmpeg=job.tools.ffmpeg,
            whisper=job.tools.whisper, model=s.whisper_model, vad_model=s.vad_model,
            language=s.language, scratch=scratch,
        ),
        lambda detail: Transcript("", "failed", detail),
        _hidden(job, source),
    )  # fmt: skip


def _read_failures(
    title: TitleRead, scene: Scene, transcript: Transcript, cleanups: Sequence[str | None]
) -> str | None:  # fmt: skip
    """Why a clip's reads failed or left a scratch folder behind, or None."""
    reasons = []
    if title.status == "failed":
        reasons.append(f"title not read: {title.detail}")
    if scene.status == "failed":
        reasons.append(f"scene not made: {scene.detail}")
    if transcript.status == "failed":
        reasons.append(f"transcript not made: {transcript.detail}")
    reasons += [f"scratch not removed: {detail}" for detail in cleanups if detail]
    return "; ".join(reasons) or None


def _sort_clip(
    job: _Job, source: ClipSource, vote: DateVote, flags: tuple[Flag, ...]
) -> ClipRecord:
    """Place, copy, and describe one clip; a failure, a failed read too, is its reason."""
    placement = cs_vote.place(source, vote, flags)
    dest = job.run_dir.joinpath(*placement.relpath.parts)
    title: TitleRead | None = None
    scene: Scene | None = None
    transcript: Transcript | None = None
    reason: str | None = None
    try:
        if not job.settings.clean_names:
            place_clip(source.path, dest, link=job.settings.link)
        reused = cs_categorize_resume.reuse_clip(job.prior, source, vote, placement)
        if reused is not None:
            title, scene, transcript, text = reused
        else:
            title, tc = _read_title(job, source)
            scene, sc = _describe(job, source)
            transcript, spc = _transcribe(job, source)
            text = cs_clip_txt.render(source, vote, placement, title, transcript, scene)
            reason = _read_failures(title, scene, transcript, (tc, sc, spc))
        if job.settings.clean_names:
            placement = cs_categorize_names.clean_placement(
                source, vote, flags, scene, title
            )
            dest = job.run_dir.joinpath(*placement.relpath.parts)
            place_clip(source.path, dest, link=job.settings.link)
        txt = cs_categorize_names.sidecar_path(
            job.run_dir, placement.relpath, separate_notes=job.settings.separate_notes
        )
        publish_text(dest, text, txt_path=txt)
    except (CamsplitError, OSError) as exc:
        reason = cs_names.hide_machine(cs_names.error_text(exc), _hidden(job, source))
    return ClipRecord(
        source.path, source, placement.relpath, vote, flags, title, transcript, reason,
        scene,
    )  # fmt: skip


def _unmatched(path: Path) -> ClipRecord:
    """The record of a clip no splits row names."""
    return ClipRecord(path, None, None, None, (), None, None, UNMATCHED_REASON)


def _sort_tape(job: _Job, tape: TapeInputs, this_year: int) -> list[ClipRecord]:
    """Every clip of one tape, its flags judged against that tape's votes alone.

    Each record is handed to the job's report as soon as its clip is done, and the
    job's tick is called before each clip, an unmatched one too.
    """
    raw_votes = [cs_vote.vote(tape.readings, c.start, c.end, this_year=this_year) for c in tape.clips]  # fmt: skip
    votes = cs_categorize_overrides.apply_vote_overrides(tape.clips, raw_votes, job.overrides)  # fmt: skip
    records: list[ClipRecord] = []
    for i, clip in enumerate(tape.clips):
        job.tick()
        flags = cs_categorize_overrides.flags_for_clip(
            votes, i, min_confidence=job.settings.min_confidence, this_year=this_year
        )
        records.append(_sort_clip(job, clip, votes[i], flags))
        cs_categorize_resume.append_clip(job.run_dir, records[-1], source_print=job.prints.get(clip.path))  # fmt: skip
        job.report(records[-1])
    for path in tape.unmatched:
        job.tick()
        records.append(_unmatched(path))
        cs_categorize_resume.append_clip(job.run_dir, records[-1])
        job.report(records[-1])
    return records


# --- the run --------------------------------------------------------------------------


def _validate(
    request: Request,
) -> tuple[list[TapeInputs], Path, Tools, dict[str, cs_categorize_overrides.DateOverride]]:  # fmt: skip
    """Every check before any write and before the scene service starts.

    Returns the tapes, the work folder, the programs, and any loaded date overrides.
    """
    _check_settings(request)
    overrides = (
        cs_categorize_overrides.load_overrides(request.date_overrides)
        if request.date_overrides is not None
        else {}
    )
    for folder in request.clips_dirs:
        cs_categorize_inputs.clip_files(folder)
    tapes = _load_tapes(request)
    work = _work_folder(request.work, tapes[0])
    for folder in (work, work / CATEGORIZED_DIR):
        cs_area.refuse_a_file_as_work(folder)
    tools = require_tools(request.settings)
    files = [path for tape in tapes for path in tape_files(tape)]
    # The unmatched clips are in an input folder too, so a folder whose clips all went
    # unmatched is protected as well.
    protected = [p for tape in tapes for p in (*tape.unmatched, tape.clips_dir)]
    cs_area.check_output_allowed(work / CATEGORIZED_DIR, [*files, *protected])
    if request.settings.link:
        _refuse_link_across_volumes(work, tapes)
    return tapes, work, tools, overrides


def _fingerprints(tapes: Sequence[TapeInputs]) -> dict[Path, cs_area.InputPrint]:
    """Each input file's fingerprint, taken once the caption service is ready."""
    return {
        path: cs_area.fingerprint_input(path)
        for tape in tapes
        for path in tape_files(tape)
    }


def _changed_inputs(
    prints: dict[Path, cs_area.InputPrint],
) -> dict[Path, InputChangedError]:
    """Each input no longer as it was fingerprinted, and the error saying so."""
    changed: dict[Path, InputChangedError] = {}
    for path, before in prints.items():
        try:
            cs_area.confirm_unchanged(path, before)
        except InputChangedError as exc:
            changed[path] = exc
    return changed


def _act(
    job: _Job,
    tapes: Sequence[TapeInputs],
    year: int,
    prints: dict[Path, cs_area.InputPrint],
) -> list[ClipRecord]:
    """Sort every tape's clips; an unexpected error still has the inputs confirmed.

    An input found changed then raises, chained from the error that stopped the run.
    """
    try:
        return [record for tape in tapes for record in _sort_tape(job, tape, year)]
    except Exception as exc:
        changed = _changed_inputs(prints)
        if changed:
            raise next(iter(changed.values())) from exc
        raise


def _write_record(
    path: Path, doc: dict[str, object], changed: dict[Path, InputChangedError]
) -> None:
    """Write the record, then raise for a changed input; a failed write never hides one."""
    try:
        cs_plan.write_json_atomic(path, doc)
    except FileExistsError as exc:  # pragma: no cover - the run folder was just made
        raise taken(path) from exc
    except OSError as exc:
        if changed:
            raise next(iter(changed.values())) from exc
        raise
    if changed:
        raise next(iter(changed.values()))


def categorize(
    request: Request, *, tool_version: str, this_year: int | None = None,
    seams: Seams = Seams(), report: Report = _ignore,
    on_clip: cs_progress.OnClip | None = None,
) -> Outcome:  # fmt: skip
    """Sort every clip of `request` into a new run folder; return it and each clip's record.

    Raises before any write for a usage error, a missing program or model, or one
    `--transcript` or `--scene` requires, or an unreadable input. Each clip's record is
    handed to `report` as soon as it is done. An input that changed during the run
    raises InputChangedError, after the record, which says which inputs changed, is
    written; a caption server that cannot be stopped raises ServiceError after it too.
    `this_year` is the latest plausible year, by default this one. `on_clip` hears each
    clip's number, counted across tapes, and the run's total, before the clip starts.
    """
    tapes, work, tools, overrides = _validate(request)
    total = sum(len(t.clips) + len(t.unmatched) for t in tapes)
    tick = cs_progress.clip_counter(on_clip, total)
    year = date.today().year if this_year is None else this_year
    # The caption's server starts before any clip is read, so `--scene` with Ollama
    # missing refuses before the inputs are hashed. It is stopped once the record is
    # written, so a server that cannot be stopped never costs the run its record.
    with seams.open_scene(request.settings) as scene:
        prints = _fingerprints(tapes)
        prior = cs_categorize_resume.load_reusable(work / CATEGORIZED_DIR, request.settings, source_prints=prints, transcript_ready=tools.transcript_skip is None, scene_ready=scene.skip is None) if request.resume else {}  # fmt: skip
        run_dir = cs_area.new_run_dir(work / CATEGORIZED_DIR)
        cs_categorize_resume.append_meta(run_dir, request.settings)
        job = _Job(run_dir, request.settings, tools, scene, seams, report, tick, prior, prints, overrides)  # fmt: skip
        records = _act(job, tapes, year, prints)
        changed = _changed_inputs(prints)
        inputs = [tape_doc(tape, prints, changed) for tape in tapes]
        doc = record_doc(tool_version, request.settings, year, inputs, records)
        _write_record(run_dir / RECORD_NAME, doc, changed)
        cs_categorize_resume.clear_progress(run_dir)
    return Outcome(run_dir, tuple(records))
