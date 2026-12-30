"""Pure loading, shift-spec parsing, override resolution, and planning for `recategorize`.

Reads `categorize.json`, optional `notes/rename_map.json`, and existing `.txt` sidecars
without launching Whisper, Ollama, or Tesseract. Resolves flexible override keys (raw clip
filename, compact tape/clip tag, or current on-disk filename), applies year shifts,
re-evaluates flags and placements, and produces the library summary used by the Review App.
"""

from __future__ import annotations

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
from cs_json_check import JsonCheck

#: Maximum byte size read from `notes/rename_map.json` (4 MiB).
MAX_RENAME_MAP_BYTES: Final = 4 * 1024 * 1024
_TARGET_RANGE_RE: Final = re.compile(r"^(.+?)\s+[cC](\d+)\.\.[cC](\d+)$")
_TARGET_SINGLE_RE: Final = re.compile(r"^(.+?)\s+[cC](\d+)$")
_DELTA_RE: Final = re.compile(r"^[+-]?\d+$")
_CLIP_FROM_RE: Final = re.compile(r"\(from (.+?) at \d{2}:\d{2}:\d{2}\.\d{3} to ")
_SCENE_PREFIX_RE: Final = re.compile(
    rf"^{re.escape(cs_clip_txt.SCENE_PREFIX)} ([^\]]+)\]\s*(.*)$"
)
_CAT_CHECK: Final = JsonCheck(
    "categorize.json", "categorize.json", "categorize.json field "
)
_RENAME_CHECK: Final = JsonCheck(
    "notes/rename_map.json", "notes/rename_map.json", "notes/rename_map.json field "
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
    reset_years: frozenset[int] = frozenset()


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
    if not isinstance(raw, str) or not raw:
        raise InputError(f"invalid {label} path in categorize.json: {raw!r}")
    if any(c in raw for c in ("\x00", "\\", ":")):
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
    if years == 0:
        raise UsageError(f"invalid --shift {spec!r}: year delta must be non-zero")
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
    if separate_notes:
        return PurePosixPath(cs_categorize_names.NOTES_DIR, *txt_rel.parts)
    return txt_rel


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
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read notes/rename_map.json: {exc}") from exc
    raw = _RENAME_CHECK.load_object(text, "root")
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


def _strict_bool(mapping: Mapping[str, object], key: str, default: bool) -> bool:
    """Return strict bool from *mapping[key]*, or *default* when absent."""
    return default if key not in mapping else _CAT_CHECK.as_bool(mapping[key], key)


def _strict_int(mapping: Mapping[str, object], key: str, default: int) -> int:
    """Return strict non-negative non-bool int from *mapping[key]*, or *default* when absent."""
    if key not in mapping:
        return default
    return _CAT_CHECK.as_int(mapping[key], key, minimum=0)


def _strict_float(mapping: Mapping[str, object], key: str, default: float) -> float:
    """Return strict finite non-bool float from *mapping[key]*, or *default* when absent."""
    return default if key not in mapping else _CAT_CHECK.as_number(mapping[key], key)


def _parse_vote(raw: object) -> DateVote:
    """Reconstruct a `DateVote` from a clip's `vote` JSON object."""
    if raw is None:
        return DateVote(None, None, 0.0, 0, 0, "")
    if not isinstance(raw, Mapping):
        raise InputError("categorize.json clip 'vote' must be an object")
    day_raw, day_val = raw.get("day"), None
    if day_raw is not None:
        if not isinstance(day_raw, str):
            raise InputError(f"invalid vote day in categorize.json: {day_raw!r}")
        try:
            day_val = date.fromisoformat(day_raw)
        except ValueError as exc:
            raise InputError(f"invalid vote day in categorize.json: {day_raw!r}") from exc  # fmt: skip
    hhmm_raw = raw.get("time")
    if hhmm_raw is not None and not isinstance(hhmm_raw, str):
        raise InputError("categorize.json vote 'time' must be a string or null")
    is_override = _strict_bool(raw, "override", False)
    return DateVote(
        day_val, hhmm_raw, _strict_float(raw, "share", 0.0),
        _strict_int(raw, "voters", 0), _strict_int(raw, "winners", 0),
        "override" if is_override else "", override=is_override,
    )  # fmt: skip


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
        mapped if mapped is not None and not check_inside_dir(categorized_dir, dest_rel).exists()
        and check_inside_dir(categorized_dir, mapped).exists() else dest_rel
    )  # fmt: skip
    check_inside_dir(categorized_dir, current_rel)
    tape_slug = str(row.get("tape") or "")
    index = _strict_int(row, "index", 0)
    start_val = _strict_float(row, "start", 0.0)
    end_val = _strict_float(row, "end", 0.0)
    if end_val < start_val:
        raise InputError(f"categorize.json clip end ({end_val}) < start ({start_val})")
    raw_src = Path(str(row.get("source") or ""))
    txt_path, prior_txt = _find_sidecar(categorized_dir, current_rel, separate_notes=separate_notes)  # fmt: skip
    tape_name, title, scene = (
        _parse_sidecar(prior_txt, tape_slug) if prior_txt is not None else (f"{tape_slug}.mp4", None, None)
    )  # fmt: skip
    source = ClipSource(
        path=raw_src, tape_slug=tape_slug, tape_name=tape_name,
        index=index, start=start_val, end=end_val, stamp_box=None,
    )  # fmt: skip
    tag = f"{cs_categorize_names.compact_tape_tag(tape_slug)} c{index:02d}"
    raw_flags = row.get("flags")
    if raw_flags is not None and not isinstance(raw_flags, list):
        raise InputError("categorize.json clip 'flags' must be a list of strings")
    parsed_flags: list[Flag] = []
    for item in raw_flags or ():
        if not isinstance(item, str):
            raise InputError(f"invalid flag in categorize.json: {item!r}")
        try:
            parsed_flags.append(Flag(item))
        except ValueError as exc:
            raise InputError(f"invalid flag in categorize.json: {item!r}") from exc
    return LoadedClip(
        row_idx, raw_src.name, tag, source, current_rel,
        txt_path, prior_txt, _parse_vote(row.get("vote")), tuple(parsed_flags), scene, title,
    )  # fmt: skip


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
        text = raw_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read categorize.json: {exc}") from exc
    doc = _CAT_CHECK.load_object(text, "root")
    raw_clips = doc.get("clips")
    if not isinstance(raw_clips, list):
        raise InputError("categorize.json is missing a valid 'clips' list")
    settings = doc.get("settings")
    if not isinstance(settings, Mapping):
        raise InputError("categorize.json is missing a valid 'settings' object")
    clean_names = _strict_bool(settings, "clean_names", False)
    separate_notes = _strict_bool(settings, "separate_notes", False)
    min_confidence = _strict_float(settings, "min_confidence", 0.8)
    this_year = _strict_int(settings, "this_year", date.today().year)
    raw_reset = settings.get("reset_years")
    if raw_reset is None:
        reset_years: frozenset[int] = frozenset()
    elif isinstance(raw_reset, list) and all(type(y) is int for y in raw_reset):
        reset_years = frozenset(raw_reset)
    else:
        raise InputError("categorize.json 'reset_years' must be a list of integers")
    rename_map = _read_rename_map(categorized_dir)
    clips = tuple(
        _load_clip_row(categorized_dir, idx, row, rename_map, separate_notes=separate_notes)
        for idx, row in enumerate(raw_clips)
        if isinstance(row, Mapping) and row.get("ok") is True
    )  # fmt: skip
    return LoadedRun(
        categorized_dir, raw_bytes, doc, clean_names, separate_notes,
        min_confidence, this_year, clips, reset_years,
    )  # fmt: skip


def _normalize_tag_key(key: str) -> str:
    """Normalize a compact tag key like `(T3-1 c31)` or `T3-1 c31`."""
    s = key.strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    return " ".join(s.split()).lower()


def key_matches_clip(key: str, clip: LoadedClip) -> bool:
    """True when *key* matches *clip* by raw filename, on-disk filename, or compact tag."""
    if key in (clip.raw_key, clip.current_relpath.name):
        return True
    compact = cs_categorize_names.compact_tape_tag(clip.source.tape_slug)
    short_tag = f"{compact} c{clip.source.index}"
    return _normalize_tag_key(key) in (
        _normalize_tag_key(clip.tag),
        _normalize_tag_key(short_tag),
    )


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
        reset_years = frozenset(run.reset_years) | cs_vote.tape_reset_years(new_votes)
        for i, clip in enumerate(tape_clips):
            new_vote = new_votes[i]
            new_flags = cs_categorize_overrides.flags_for_clip(
                new_votes,
                i,
                min_confidence=run.min_confidence,
                this_year=run.this_year,
                reset_years=reset_years,
                short_clip=clip.source.duration < cs_vote.SHORT_CLIP_MAX_S,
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
