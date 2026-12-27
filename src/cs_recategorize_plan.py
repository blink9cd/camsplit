"""Pure loading, shift-spec parsing, override resolution, and planning for `recategorize`.

Reads `categorize.json`, optional `notes/rename_map.json`, and existing `.txt` sidecars
without launching Whisper, Ollama, or Tesseract. Resolves flexible override keys (raw clip
filename, compact tape/clip tag, or current on-disk filename), applies year shifts,
re-evaluates flags and placements, and produces the library summary used by the Review App.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Final

import cs_categorize_names
import cs_categorize_overrides
import cs_clip_txt
import cs_plan
import cs_vote
from cs_categorize_overrides import DateOverride
from cs_categorize_resume import MAX_RESUME_BYTES, MAX_TXT_BYTES
from cs_categorize_types import ClipSource, DateVote, Flag, Placement, Scene, TitleRead
from cs_errors import InputError, UsageError

#: Maximum byte size read from `notes/rename_map.json` (4 MiB).
MAX_RENAME_MAP_BYTES: Final = 4 * 1024 * 1024
_TARGET_RANGE_RE: Final = re.compile(r"^(.+?)\s+[cC](\d+)\.\.[cC](\d+)$")
_TARGET_SINGLE_RE: Final = re.compile(r"^(.+?)\s+[cC](\d+)$")
_DELTA_RE: Final = re.compile(r"^[+-]?\d+$")
_CLIP_FROM_RE: Final = re.compile(r"\(from (.+?) at \d{2}:\d{2}:\d{2}\.\d{3} to ")
_SCENE_PREFIX_RE: Final = re.compile(
    r"^\[machine-generated, local Ollama ([^\]]+)\]\s*(.*)$"
)
_MIN_YEAR: Final = 1
_MAX_YEAR: Final = 9999


@dataclass(frozen=True)
class ShiftSpec:
    """One parsed `--shift` rule: a tape (or clip range within it) and signed year delta."""

    target_tape: str
    start_index: int | None
    end_index: int | None
    years: int


@dataclass(frozen=True)
class LoadedClip:
    """One `ok` clip reconstructed from `categorize.json`, `rename_map.json`, and its `.txt`."""

    row_index: int
    raw_key: str
    tag: str
    source: ClipSource
    current_relpath: PurePosixPath
    current_txt_path: Path | None
    prior_txt: str | None
    vote: DateVote
    flags: tuple[Flag, ...]
    scene: Scene | None
    title: TitleRead | None


@dataclass(frozen=True)
class LoadedRun:
    """Validated state of a categorized run folder before recategorization."""

    run_dir: Path
    raw_bytes: bytes
    doc: dict[str, object]
    clean_names: bool
    separate_notes: bool
    min_confidence: float
    this_year: int
    clips: tuple[LoadedClip, ...]


@dataclass(frozen=True)
class PlannedMove:
    """Before/after state of one clip after applying overrides and shifts."""

    clip: LoadedClip
    new_vote: DateVote
    new_flags: tuple[Flag, ...]
    new_placement: Placement
    changed: bool


def safe_relpath(raw: object, *, label: str = "destination") -> PurePosixPath:
    """Validate *raw* as a clean relative POSIX path inside the run folder."""
    if (
        not isinstance(raw, str)
        or not raw
        or any(c in raw for c in ("\x00", "\\", ":"))
    ):
        raise InputError(f"invalid {label} path in categorize.json: {raw!r}")
    rel = PurePosixPath(raw)
    if rel.is_absolute() or ".." in rel.parts or "." in rel.parts:
        raise InputError(f"unsafe {label} path in categorize.json: {raw!r}")
    return rel


def check_inside_dir(run_dir: Path, rel: PurePosixPath) -> Path:
    """Return `run_dir / rel`, raising InputError if any path component is a symlink or escapes."""
    real_root = Path(os.path.realpath(run_dir))
    cur = run_dir
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise InputError(f"refusing symlink inside categorized folder: {rel}")
    if not Path(os.path.realpath(cur)).is_relative_to(
        real_root
    ):  # pragma: no cover - defense in depth after symlink check
        raise InputError(f"path escapes categorized folder: {rel}")
    return cur


def parse_shift_spec(spec: str) -> ShiftSpec:
    """Parse `<tape>[ cN| cN..cM]:<+N|-N>` into a `ShiftSpec`, or raise UsageError."""
    if ":" not in spec:
        raise UsageError(f"invalid --shift {spec!r}: expected '<target>:<±years>'")
    target_part, delta_part = spec.rsplit(":", 1)
    target, delta_str = target_part.strip(), delta_part.strip()
    if not target or not _DELTA_RE.fullmatch(delta_str):
        raise UsageError(f"invalid --shift {spec!r}: expected '<target>:<±years>'")
    years = int(delta_str)
    range_match = _TARGET_RANGE_RE.fullmatch(target)
    if range_match is not None:
        tape, start, end = (
            range_match.group(1).strip(),
            int(range_match.group(2)),
            int(range_match.group(3)),
        )
        if start < 1 or end < start:
            raise UsageError(f"invalid clip range in --shift {spec!r}")
        return ShiftSpec(tape, start, end, years)
    single_match = _TARGET_SINGLE_RE.fullmatch(target)
    if single_match is not None:
        tape, idx = single_match.group(1).strip(), int(single_match.group(2))
        if idx < 1:
            raise UsageError(f"invalid clip index in --shift {spec!r}")
        return ShiftSpec(tape, idx, idx, years)
    return ShiftSpec(target, None, None, years)


def shift_day(day: date, years: int) -> date:
    """Shift *day* by *years*, clamping Feb 29 to Feb 28 in non-leap years."""
    new_year = day.year + years
    if not (_MIN_YEAR <= new_year <= _MAX_YEAR):
        raise UsageError(f"shifted year {new_year} is out of range (1..9999)")
    try:
        return date(new_year, day.month, day.day)
    except ValueError:
        return date(new_year, 2, 28)


def sidecar_relpath(rel: PurePosixPath, *, separate_notes: bool) -> PurePosixPath:
    """Relative path of a clip's `.txt` sidecar inside a run folder."""
    txt_rel = rel.with_suffix(".txt")
    return (
        PurePosixPath(cs_categorize_names.NOTES_DIR, *txt_rel.parts)
        if separate_notes
        else txt_rel
    )


def parse_overrides_mapping(raw: Mapping[str, object]) -> dict[str, DateOverride]:
    """Validate an in-memory overrides mapping using `cs_categorize_overrides` rules."""
    return {
        name: cs_categorize_overrides.parse_override_entry(name, entry)
        for name, entry in raw.items()
    }


def _read_rename_map(run_dir: Path) -> dict[str, PurePosixPath]:
    """Read optional `notes/rename_map.json` mapping old relpath -> current relpath."""
    rm_path = check_inside_dir(
        run_dir, PurePosixPath(cs_categorize_names.NOTES_DIR, "rename_map.json")
    )
    if not rm_path.exists():
        return {}
    try:
        text = cs_plan.read_regular_bytes(
            rm_path, max_bytes=MAX_RENAME_MAP_BYTES
        ).decode("utf-8")
        raw = json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read notes/rename_map.json: {exc}") from exc
    if not isinstance(raw, dict):
        raise InputError("notes/rename_map.json must be a JSON object")
    return {
        k: safe_relpath(v, label="rename_map")
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, str)
    }


def _parse_sidecar(
    txt: str, tape_slug: str
) -> tuple[str, TitleRead | None, Scene | None]:
    """Extract `(tape_name, title, scene)` from a 6-line clip `.txt` sidecar."""
    lines = txt.splitlines()
    match = _CLIP_FROM_RE.search(lines[0]) if lines else None
    tape_name = match.group(1) if match is not None else f"{tape_slug}.mp4"
    desc = cs_clip_txt.extract_description_lines(txt)
    if desc is None:
        return tape_name, None, None
    title_val = desc[0][cs_clip_txt.LABEL_WIDTH :].strip()
    scene_val = desc[1][cs_clip_txt.LABEL_WIDTH :].strip()
    title: TitleRead | None = None
    if title_val.startswith(cs_clip_txt.TITLE_PREFIX):
        body = title_val[len(cs_clip_txt.TITLE_PREFIX) :].strip()
        parts = tuple(p.strip() for p in body.split(" / ") if p.strip())
        title = TitleRead(parts, "read") if parts else None
    scene: Scene | None = None
    scene_match = _SCENE_PREFIX_RE.match(scene_val)
    if scene_match is not None:
        model, caption = scene_match.group(1).strip(), scene_match.group(2).strip()
        scene = Scene(caption, "made", "", model) if caption else None
    return tape_name, title, scene


def _find_sidecar(
    run_dir: Path, rel: PurePosixPath, *, separate_notes: bool
) -> tuple[Path | None, str | None]:
    """Locate and safely read a clip's `.txt` sidecar, checking notes/ and beside-clip."""
    for sep in (separate_notes, not separate_notes):
        path = check_inside_dir(run_dir, sidecar_relpath(rel, separate_notes=sep))
        if not path.exists():
            continue
        try:
            text = cs_plan.read_regular_bytes(path, max_bytes=MAX_TXT_BYTES).decode(
                "utf-8"
            )
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise InputError(f"cannot read sidecar {path.name}: {exc}") from exc
        return path, text
    return None, None


def _as_float(raw: object, default: float) -> float:
    """Return `float(raw)` for non-bool numbers, else *default*."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return default


def _parse_vote(raw: object) -> DateVote:
    """Reconstruct a `DateVote` from a clip's `vote` JSON object."""
    if not isinstance(raw, Mapping):
        return DateVote(None, None, 0.0, 0, 0, "")
    day_raw = raw.get("day")
    day_val: date | None = None
    if isinstance(day_raw, str):
        try:
            day_val = date.fromisoformat(day_raw)
        except ValueError as exc:
            raise InputError(
                f"invalid vote day in categorize.json: {day_raw!r}"
            ) from exc
    hhmm_raw = raw.get("time")
    hhmm = hhmm_raw if isinstance(hhmm_raw, str) else None
    share = _as_float(raw.get("share", 0.0), 0.0)
    voters = raw["voters"] if type(raw.get("voters")) is int else 0
    winners = raw["winners"] if type(raw.get("winners")) is int else 0
    is_override = raw.get("override") is True
    text = "override" if is_override else ""
    return DateVote(day_val, hhmm, share, voters, winners, text, override=is_override)


def _load_clip_row(
    categorized_dir: Path,
    row_idx: int,
    row: Mapping[str, object],
    rename_map: Mapping[str, PurePosixPath],
    *,
    separate_notes: bool,
) -> LoadedClip:
    """Build one `LoadedClip` from a validated `ok` row in `categorize.json`."""
    dest_rel = safe_relpath(row.get("destination"))
    mapped = rename_map.get(str(dest_rel))
    current_rel = (
        mapped
        if mapped is not None
        and not check_inside_dir(categorized_dir, dest_rel).exists()
        and check_inside_dir(categorized_dir, mapped).exists()
        else dest_rel
    )
    check_inside_dir(categorized_dir, current_rel)
    tape_slug = str(row.get("tape") or "")
    raw_idx = row.get("index")
    index = raw_idx if type(raw_idx) is int else 0
    start_val = _as_float(row.get("start"), 0.0)
    end_val = _as_float(row.get("end"), 0.0)
    raw_src = Path(str(row.get("source") or ""))
    txt_path, prior_txt = _find_sidecar(
        categorized_dir, current_rel, separate_notes=separate_notes
    )
    tape_name, title, scene = (
        _parse_sidecar(prior_txt, tape_slug)
        if prior_txt is not None
        else (f"{tape_slug}.mp4", None, None)
    )
    source = ClipSource(
        path=raw_src,
        tape_slug=tape_slug,
        tape_name=tape_name,
        index=index,
        start=start_val,
        end=end_val,
        stamp_box=None,
    )
    tag = f"{cs_categorize_names.compact_tape_tag(tape_slug)} c{index:02d}"
    raw_flags = row.get("flags")
    parsed_flags: list[Flag] = []
    for item in raw_flags if isinstance(raw_flags, list) else ():
        try:
            parsed_flags.append(Flag(item if isinstance(item, str) else ""))
        except ValueError as exc:
            raise InputError(f"invalid flag in categorize.json: {item!r}") from exc
    flags = tuple(parsed_flags)
    return LoadedClip(
        row_index=row_idx,
        raw_key=raw_src.name,
        tag=tag,
        source=source,
        current_relpath=current_rel,
        current_txt_path=txt_path,
        prior_txt=prior_txt,
        vote=_parse_vote(row.get("vote")),
        flags=flags,
        scene=scene,
        title=title,
    )


def load_run(categorized_dir: Path) -> LoadedRun:
    """Load and validate `categorized_dir/categorize.json` (+ `rename_map.json` + sidecars)."""
    if categorized_dir.is_symlink() or not categorized_dir.is_dir():
        raise InputError(
            f"{categorized_dir} must be an existing non-symlink categorized folder"
        )
    try:
        raw_bytes = cs_plan.read_regular_bytes(
            categorized_dir / "categorize.json", max_bytes=MAX_RESUME_BYTES
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read categorize.json: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("clips"), list):
        raise InputError("categorize.json is missing a valid 'clips' list")
    settings = doc.get("settings")
    if not isinstance(settings, Mapping):
        raise InputError("categorize.json is missing a valid 'settings' object")
    clean_names = bool(settings.get("clean_names", False))
    separate_notes = bool(settings.get("separate_notes", False))
    min_confidence = _as_float(settings.get("min_confidence", 0.8), 0.8)
    this_year_raw = settings.get("this_year", date.today().year)
    this_year = this_year_raw if type(this_year_raw) is int else date.today().year
    rename_map = _read_rename_map(categorized_dir)
    clips = tuple(
        _load_clip_row(
            categorized_dir, idx, row, rename_map, separate_notes=separate_notes
        )
        for idx, row in enumerate(doc["clips"])
        if isinstance(row, Mapping) and row.get("ok") is True
    )
    return LoadedRun(
        run_dir=categorized_dir,
        raw_bytes=raw_bytes,
        doc=doc,
        clean_names=clean_names,
        separate_notes=separate_notes,
        min_confidence=min_confidence,
        this_year=this_year,
        clips=clips,
    )


def _normalize_tag_key(key: str) -> str:
    """Normalize a compact tag key like `(T3-1 c31)` or `T3-1 c31`."""
    stripped = key.strip()
    if stripped.startswith("(") and stripped.endswith(")"):
        stripped = stripped[1:-1].strip()
    return " ".join(stripped.split()).lower()


def key_matches_clip(key: str, clip: LoadedClip) -> bool:
    """True when *key* matches *clip* by raw filename, on-disk filename, or compact tag."""
    if key in (clip.raw_key, clip.current_relpath.name):
        return True
    norm_key = _normalize_tag_key(key)
    short_tag = (
        f"{cs_categorize_names.compact_tape_tag(clip.source.tape_slug)} "
        f"c{clip.source.index}"
    )
    return norm_key in (_normalize_tag_key(clip.tag), _normalize_tag_key(short_tag))


def resolve_overrides(
    clips: Sequence[LoadedClip],
    overrides: Mapping[str, DateOverride],
    shifts: Sequence[ShiftSpec],
    *,
    warnings: list[str] | None = None,
) -> dict[str, DateOverride]:
    """Resolve *shifts* and *overrides* onto raw clip filenames (`clip.raw_key`)."""
    resolved: dict[str, DateOverride] = {}
    for spec in shifts:
        target_norm = spec.target_tape.lower()
        matched = 0
        undated_keys: list[str] = []
        for clip in clips:
            compact = cs_categorize_names.compact_tape_tag(clip.source.tape_slug)
            if (
                clip.source.tape_slug.lower() != target_norm
                and compact.lower() != target_norm
            ):
                continue
            if spec.start_index is not None and spec.end_index is not None:
                if not (spec.start_index <= clip.source.index <= spec.end_index):
                    continue
            matched += 1
            if clip.vote.day is not None:
                resolved[clip.raw_key] = DateOverride(
                    day=shift_day(clip.vote.day, spec.years),
                    hhmm=clip.vote.hhmm,
                    undated=False,
                )
            else:
                undated_keys.append(clip.raw_key)
        if matched == 0:
            raise UsageError(
                f"--shift target {spec.target_tape!r} matched no clips in categorize.json"
            )
        if undated_keys and warnings is not None:
            warnings.append(
                f"--shift {spec.target_tape!r} skipped {len(undated_keys)} undated "
                f"clip(s): {', '.join(undated_keys)}"
            )
    for key, entry in overrides.items():
        matches = [c for c in clips if key_matches_clip(key, c)]
        if not matches:
            raise InputError(f"override key {key!r} matched no clip in categorize.json")
        if len(matches) > 1:
            raise InputError(
                f"override key {key!r} matched multiple clips in categorize.json"
            )
        resolved[matches[0].raw_key] = entry
    return resolved


def plan_moves(
    run: LoadedRun, resolved_overrides: Mapping[str, DateOverride]
) -> tuple[PlannedMove, ...]:
    """Re-evaluate votes, flags, and placements per tape in tape order."""
    by_tape: dict[str, list[LoadedClip]] = {}
    for clip in run.clips:
        by_tape.setdefault(clip.source.tape_slug, []).append(clip)
    planned_by_row: dict[int, PlannedMove] = {}
    for tape_clips in by_tape.values():
        tape_clips.sort(key=lambda c: c.source.index)
        sources = [c.source for c in tape_clips]
        votes = [c.vote for c in tape_clips]
        new_votes = cs_categorize_overrides.apply_vote_overrides(
            sources, votes, resolved_overrides
        )
        for i, clip in enumerate(tape_clips):
            new_vote = new_votes[i]
            new_flags = cs_categorize_overrides.flags_for_clip(
                new_votes, i, min_confidence=run.min_confidence, this_year=run.this_year
            )
            placement = (
                cs_categorize_names.clean_placement(
                    clip.source, new_vote, new_flags, clip.scene, clip.title
                )
                if run.clean_names
                else cs_vote.place(clip.source, new_vote, new_flags)
            )
            changed = (
                placement.relpath != clip.current_relpath
                or new_vote != clip.vote
                or new_flags != clip.flags
            )
            planned_by_row[clip.row_index] = PlannedMove(
                clip, new_vote, new_flags, placement, changed
            )
    return tuple(planned_by_row[c.row_index] for c in run.clips)
