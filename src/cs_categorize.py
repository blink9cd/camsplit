"""The `categorize` run: vote each clip's date, copy it into a dated or undated folder.

It validates everything before any write: the clips folders and the inputs beside each
plan, the work folder, the settings, the programs and models, and that the output is not
inside an input folder; then it fingerprints every input. It acts clip by clip, in tape
order: the copy (or hard link) is published into a new `categorized/run-NN` folder, the
title and transcript are read, and the text record is published beside the copy. A clip
fails alone, and the run goes on, when its copy or text record fails, no splits row names
it, a read fails, or a read's scratch folder cannot be removed; in the last two cases its
copy and text record are kept. It then confirms every input, records the run in
`categorize.json` noting any input that changed, and raises for one that did; an error
that stops the run early still has the inputs confirmed.

Nothing is overwritten: every file is created exclusively. Each read gets a fresh, empty
temporary folder outside the work area, removed on every way out of the read. The
programs must be on PATH; the title and transcript reads are seams a test replaces.
"""

from __future__ import annotations

import errno
import math
import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

import cs_area
import cs_categorize_inputs
import cs_clip_txt
import cs_cut
import cs_names
import cs_plan
import cs_proc
import cs_titles
import cs_transcribe
import cs_vote
from cs_categorize_record import ClipRecord, Settings, record_doc, tape_doc, tape_files
from cs_categorize_types import (
    ClipSource,
    DateVote,
    Flag,
    TapeInputs,
    TitleRead,
    Transcript,
)
from cs_errors import CamsplitError, InputChangedError, UsageError
from cs_publish import publish_bytes, publish_file

#: The folder under the work folder the run folders are made in, and the record's name.
CATEGORIZED_DIR, RECORD_NAME = "categorized", "categorize.json"
#: The names categorize looks programs up by, and the text record's suffix.
FFMPEG, TESSERACT, WHISPER = "ffmpeg", "tesseract", "whisper-cli"
TXT_SUFFIX = ".txt"
#: Why a clip no splits row names is not sorted.
UNMATCHED_REASON = (
    "no splits row names it, so its span is unknown; it is never guessed from its name"
)
#: The transcript of every clip when --no-transcript is given.
SKIPPED = Transcript("", "skipped", "--no-transcript")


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


class TitleReader(Protocol):
    """cs_titles.read_titles's shape."""

    def __call__(
        self, source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
    ) -> TitleRead:
        """The title lines read from the clip's frames."""
        ...


class Transcriber(Protocol):
    """cs_transcribe.transcribe's shape."""

    def __call__(
        self, clip: Path, *, duration: float, ffmpeg: str, whisper: str,
        model: Path, vad_model: Path, language: str, scratch: Path,
    ) -> Transcript:  # fmt: skip
        """The clip's transcript."""
        ...


@dataclass(frozen=True)
class Seams:
    """The reads a test replaces: titles from frames, and the transcript."""

    read_titles: TitleReader = cs_titles.read_titles
    transcribe: Transcriber = cs_transcribe.transcribe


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
class _Tools:
    """The programs' absolute paths; `whisper` is empty when no transcript is made."""

    ffmpeg: str
    tesseract: str
    whisper: str


@dataclass(frozen=True)
class _Job:
    """What every clip of one run shares."""

    run_dir: Path
    settings: Settings
    tools: _Tools
    seams: Seams
    report: Report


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
            folder, plan=request.plan, splits=request.splits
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
    """`explicit`, else the clips folder's nearest ancestor named work; UsageError if none."""
    if explicit is not None:
        return explicit.resolve()
    for parent in first.clips_dir.parents:
        if parent.name == cs_area.WORK_DIR_NAME:
            return parent
    raise UsageError(
        f"{first.clips_dir} is not under a folder named '{cs_area.WORK_DIR_NAME}': "
        "pass --work to name the folder categorize writes in"
    )


def _require_tools(settings: Settings) -> _Tools:
    """Every program's path, and both models when a transcript is made; else exit 2."""
    ffmpeg = cs_proc.require_tool(FFMPEG)
    tesseract = cs_proc.require_tool(TESSERACT)
    if not settings.transcript:
        return _Tools(ffmpeg, tesseract, "")
    whisper = cs_proc.require_tool(WHISPER)
    cs_transcribe.check_models(settings.whisper_model, settings.vad_model)
    return _Tools(ffmpeg, tesseract, whisper)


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


def _taken(path: Path) -> UsageError:
    """The error for a name another program holds: it is never written over."""
    return UsageError(f"{path} is taken; a file is never written over")


def _copy(source: Path, dest: Path) -> None:
    """Copy `source` into a part file created here, then publish it as `dest`."""
    part = cs_cut.part_path(dest)
    try:
        handle = part.open("xb")
    except FileExistsError as exc:
        # Not ours, so it is left as it is.
        raise _taken(part) from exc
    try:
        with handle, source.open("rb") as src:
            shutil.copyfileobj(src, handle)
    except BaseException:
        # The part is ours: the exclusive open above made it.
        part.unlink(missing_ok=True)
        raise
    try:
        publish_file(part, dest)
    except FileExistsError as exc:
        raise _taken(dest) from exc


def _link(source: Path, dest: Path) -> None:
    """Hard-link `source` as `dest`; a refused link says a copy needs no shared volume."""
    try:
        os.link(source, dest)
    except FileExistsError as exc:
        raise _taken(dest) from exc
    except OSError as exc:
        cross = " (another volume)" if exc.errno == errno.EXDEV else ""
        raise UsageError(
            f"cannot link {dest} to {source}{cross}: {exc.strerror or exc}; "
            "run without --link to copy instead, which needs no shared volume"
        ) from exc


def _in_scratch[T](
    read: Callable[[Path], T], failed: Callable[[str], T]
) -> tuple[T, str | None]:
    """`read` given a fresh, empty temporary folder, then why the folder stayed, if it did.

    Only making the folder and the read make a failed read. The folder is removed on
    every way out; an error removing it is returned for the clip to report, and never
    replaces an error the read raised.
    """
    try:
        holder = tempfile.TemporaryDirectory(prefix="camsplit-")
    except OSError as exc:
        return failed(cs_names.hide_machine(str(exc))), None
    left = None
    try:
        try:
            result = read(Path(holder.name))
        except OSError as exc:
            result = failed(cs_names.hide_machine(str(exc)))
    finally:
        try:
            holder.cleanup()
        except OSError as exc:
            left = cs_names.hide_machine(str(exc))
    return result, left


def _read_title(job: _Job, source: ClipSource) -> tuple[TitleRead, str | None]:
    """The clip's title lines, read in their own scratch folder, and any cleanup error."""
    return _in_scratch(
        lambda scratch: job.seams.read_titles(
            source, ffmpeg=job.tools.ffmpeg, tesseract=job.tools.tesseract,
            scratch=scratch,
        ),
        lambda detail: TitleRead((), "failed", detail),
    )  # fmt: skip


def _transcribe(job: _Job, source: ClipSource) -> tuple[Transcript, str | None]:
    """The clip's transcript, made in its own scratch folder, and any cleanup error.

    No transcript is made, and no folder, when none was asked for.
    """
    s = job.settings
    if not s.transcript:
        return SKIPPED, None
    return _in_scratch(
        lambda scratch: job.seams.transcribe(
            source.path, duration=source.duration, ffmpeg=job.tools.ffmpeg,
            whisper=job.tools.whisper, model=s.whisper_model, vad_model=s.vad_model,
            language=s.language, scratch=scratch,
        ),
        lambda detail: Transcript("", "failed", detail),
    )  # fmt: skip


def _publish_text(dest: Path, text: str) -> None:
    """Publish the clip's text record beside its copy."""
    txt = dest.with_suffix(TXT_SUFFIX)
    try:
        publish_bytes(txt, text.encode("utf-8"))
    except FileExistsError as exc:
        raise _taken(txt) from exc


def _read_failures(
    title: TitleRead, transcript: Transcript, cleanups: Sequence[str | None]
) -> str | None:
    """Why a clip's reads failed or left a scratch folder behind, or None.

    No title or no speech is no failure.
    """
    reasons = []
    if title.status == "failed":
        reasons.append(f"title not read: {title.detail}")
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
    transcript: Transcript | None = None
    reason: str | None = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        (_link if job.settings.link else _copy)(source.path, dest)
        title, title_cleanup = _read_title(job, source)
        transcript, speech_cleanup = _transcribe(job, source)
        _publish_text(
            dest, cs_clip_txt.render(source, vote, placement, title, transcript)
        )
        # The copy and its text are kept: a failed read fails the clip, not its files.
        reason = _read_failures(title, transcript, (title_cleanup, speech_cleanup))
    except (CamsplitError, OSError) as exc:
        reason = str(exc)
    return ClipRecord(
        source.path, source, placement.relpath, vote, flags, title, transcript, reason
    )


def _unmatched(path: Path) -> ClipRecord:
    """The record of a clip no splits row names."""
    return ClipRecord(path, None, None, None, (), None, None, UNMATCHED_REASON)


def _sort_tape(job: _Job, tape: TapeInputs, this_year: int) -> list[ClipRecord]:
    """Every clip of one tape, its flags judged against that tape's votes alone.

    Each record is handed to the job's report as soon as its clip is done.
    """
    votes = [cs_vote.vote(tape.readings, c.start, c.end) for c in tape.clips]
    records: list[ClipRecord] = []
    for i, clip in enumerate(tape.clips):
        flags = cs_vote.flags_for(
            votes, i, min_confidence=job.settings.min_confidence, this_year=this_year
        )
        records.append(_sort_clip(job, clip, votes[i], flags))
        job.report(records[-1])
    for path in tape.unmatched:
        records.append(_unmatched(path))
        job.report(records[-1])
    return records


# --- the run --------------------------------------------------------------------------


def _validate(
    request: Request,
) -> tuple[list[TapeInputs], Path, _Tools, dict[Path, cs_area.InputPrint]]:
    """Every check before any write; the tapes, work folder, programs, and fingerprints."""
    _check_settings(request)
    for folder in request.clips_dirs:
        cs_categorize_inputs.clip_files(folder)
    tapes = _load_tapes(request)
    work = _work_folder(request.work, tapes[0])
    for folder in (work, work / CATEGORIZED_DIR):
        cs_area.refuse_a_file_as_work(folder)
    tools = _require_tools(request.settings)
    files = [path for tape in tapes for path in tape_files(tape)]
    # The unmatched clips are in an input folder too, so a folder whose clips all went
    # unmatched is protected as well.
    protected = [p for tape in tapes for p in (*tape.unmatched, tape.clips_dir)]
    cs_area.check_output_allowed(work / CATEGORIZED_DIR, [*files, *protected])
    if request.settings.link:
        _refuse_link_across_volumes(work, tapes)
    prints = {path: cs_area.fingerprint_input(path) for path in files}
    return tapes, work, tools, prints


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
        raise _taken(path) from exc
    except OSError as exc:
        if changed:
            raise next(iter(changed.values())) from exc
        raise
    if changed:
        raise next(iter(changed.values()))


def categorize(
    request: Request,
    *,
    tool_version: str,
    this_year: int | None = None,
    seams: Seams = Seams(),
    report: Report = _ignore,
) -> Outcome:
    """Sort every clip of `request` into a new run folder; return it and each clip's record.

    Raises before any write for a usage error, a missing program or model, or an
    unreadable input. Each clip's record is handed to `report` as soon as it is done.
    An input that changed during the run raises InputChangedError, after the record,
    which says which inputs changed, is written. `this_year` is the latest plausible
    year, by default this one.
    """
    tapes, work, tools, prints = _validate(request)
    year = date.today().year if this_year is None else this_year
    run_dir = cs_area.new_run_dir(work / CATEGORIZED_DIR)
    job = _Job(run_dir, request.settings, tools, seams, report)
    records = _act(job, tapes, year, prints)
    changed = _changed_inputs(prints)
    inputs = [tape_doc(tape, prints, changed) for tape in tapes]
    doc = record_doc(tool_version, request.settings, year, inputs, records)
    _write_record(run_dir / RECORD_NAME, doc, changed)
    return Outcome(run_dir, tuple(records))
