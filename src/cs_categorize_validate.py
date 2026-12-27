"""Pre-run validation for `cs_categorize`: settings, inputs, work area, tools, and links.

Every check runs before any file is written or any caption service starts, so an
invalid option, missing tool/model, or refused output folder fails cleanly up front.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cs_area
import cs_categorize_inputs
import cs_categorize_names
import cs_categorize_overrides
import cs_scratch
from cs_categorize_record import Settings, tape_files
from cs_categorize_tools import Tools, require_tools
from cs_categorize_types import TapeInputs
from cs_errors import UsageError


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


def check_settings(request: Request) -> None:
    """UsageError for a setting no run can use, or --plan or --splits with many folders."""
    share = request.settings.min_confidence
    if not (math.isfinite(share) and 0 < share <= 1):
        raise UsageError(f"--min-confidence must be above 0 and at most 1, not {share}")
    if len(request.clips_dirs) > 1:
        for option, given in (("--plan", request.plan), ("--splits", request.splits)):
            if given is not None:
                raise UsageError(f"{option} may only be given with one --clips-dir")


def load_tapes(request: Request) -> list[TapeInputs]:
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


def work_folder(explicit: Path | None, first: TapeInputs) -> Path:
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


def refuse_link_across_volumes(
    work: Path, tapes: Sequence[TapeInputs], *, device: Callable[[Path], int]
) -> None:
    """UsageError when --link is given and the run folder's volume is not every clip's.

    The run folder does not exist yet, so its nearest existing folder stands in for it.
    """
    existing = next(p for p in (work, *work.parents) if p.exists())
    target = device(existing)
    for tape in tapes:
        if device(tape.clips_dir) != target:
            raise UsageError(
                f"--link needs {tape.clips_dir} and {work} on one volume, and they are "
                "not; run without --link, since a copy needs no shared volume"
            )


def resolve_tape_tags(tapes: Sequence[TapeInputs]) -> dict[str, str]:
    """Map each tape's slug to a unique compact tag, disambiguating collisions."""
    slugs = [tape.clips[0].tape_slug for tape in tapes if tape.clips]
    groups: dict[str, list[str]] = {}
    for slug in slugs:
        base = cs_categorize_names.compact_tape_tag(slug)
        groups.setdefault(base.casefold(), []).append(slug)
    used: set[str] = set()
    tags: dict[str, str] = {}
    for slug in slugs:
        base = cs_categorize_names.compact_tape_tag(slug)
        if len(groups[base.casefold()]) == 1 and base.casefold() not in used:
            tags[slug] = base
            used.add(base.casefold())
            continue
        suffix = 1
        while True:
            tag_suffix = f"-{suffix}"
            prefix = base[: cs_categorize_names.MAX_TAG_CHARS - len(tag_suffix)].rstrip(
                " .-_"
            )
            candidate = f"{prefix}{tag_suffix}"
            if candidate.casefold() not in used:
                tags[slug] = candidate
                used.add(candidate.casefold())
                break
            suffix += 1
    return tags


def validate(
    request: Request,
    *,
    categorized_dir: str,
    device: Callable[[Path], int],
) -> tuple[
    list[TapeInputs],
    Path,
    Tools,
    dict[str, cs_categorize_overrides.DateOverride],
    dict[str, str],
]:
    """Every check before any write and before the scene service starts.

    Returns the tapes, the work folder, the programs, loaded overrides, and tape tags.
    """
    check_settings(request)
    overrides = (
        cs_categorize_overrides.load_overrides(request.date_overrides)
        if request.date_overrides is not None
        else {}
    )
    for folder in request.clips_dirs:
        cs_categorize_inputs.clip_files(folder)
    tapes = load_tapes(request)
    tape_tags = resolve_tape_tags(tapes)
    work = work_folder(request.work, tapes[0])
    for folder in (work, work / categorized_dir):
        cs_area.refuse_a_file_as_work(folder)
    tools = require_tools(request.settings)
    files = [path for tape in tapes for path in tape_files(tape)]
    # The unmatched clips are in an input folder too, so a folder whose clips all went
    # unmatched is protected as well.
    protected = [p for tape in tapes for p in (*tape.unmatched, tape.clips_dir)]
    cs_area.check_output_allowed(work / categorized_dir, [*files, *protected])
    if request.settings.link:
        refuse_link_across_volumes(work, tapes, device=device)
    return tapes, work, tools, overrides, tape_tags
