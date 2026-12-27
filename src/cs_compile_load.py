"""Categorized-folder loading, validation, filtering, and grouping for `camsplit compile`.

Reads `<categorized-dir>/categorize.json` with `<categorized-dir>/notes/rename_map.json`
fallback via bounded ``O_NOFOLLOW`` reads, rejects path traversal, control characters, and
symlinks, skips unapproved or flagged clips, extracts real summaries from `.txt` sidecars,
sorts clips strictly chronologically by ``(day, time or "00:00", tape, start)``, and
groups them into day/month/year units.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, Literal

import cs_categorize_names
import cs_clip_txt
import cs_names
import cs_plan
from cs_categorize_types import Scene, TitleRead
from cs_errors import InputError, UsageError

type GroupKind = Literal["day", "month", "year"]

#: Canonical order in which compilation granularities are emitted.
GROUP_ORDER: Final[tuple[GroupKind, ...]] = ("day", "month", "year")
#: Default `--group` specification: day and year on by default, month opt-in.
DEFAULT_GROUP_SPEC: Final = "day+year"
_GROUP_SUBDIRS: Final[dict[GroupKind, str]] = {
    "day": "by_day",
    "month": "by_month",
    "year": "by_year",
}
_YEAR_RE: Final = re.compile(r"^\d{4}$")
_MONTH_RE: Final = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_DAY_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_SUMMARY_LEN: Final = 80
#: Byte caps for bounded O_NOFOLLOW JSON and sidecar reads.
_MAX_CATEGORIZE_BYTES = 64 << 20
_MAX_RENAME_MAP_BYTES = 16 << 20
_MAX_SIDECAR_BYTES = 256 << 10
_CONTROL_CHARS: Final = ("\n", "\r", "\x00")


@dataclass(frozen=True)
class CompileClip:
    """One dated, validated clip ready to be grouped and compiled."""

    path: Path
    relpath: str
    day: str
    time: str
    tape: str
    start: float
    summary: str


@dataclass(frozen=True)
class SkippedClip:
    """A clip from categorize.json excluded from compilation with its reason."""

    label: str
    reason: str


@dataclass(frozen=True)
class CompileUnit:
    """One compilation target (a day, month, or year) and its ordered clips."""

    kind: GroupKind
    key: str
    output: Path
    clips: tuple[CompileClip, ...]


def parse_group_spec(text: str) -> tuple[GroupKind, ...]:
    """Parse `--group` (`day`, `month`, `year`, `day+year`, `all`, or `+`/`,` list)."""
    tokens = [part.strip() for part in re.split(r"[+,]", text) if part.strip()]
    if not tokens:
        raise ValueError("group specification cannot be empty")
    chosen: set[GroupKind] = set()
    for token in tokens:
        if token == "all":
            chosen.update(GROUP_ORDER)
        elif token in GROUP_ORDER:
            chosen.add(token)  # type: ignore[arg-type]
        else:
            raise ValueError(
                f"unknown group {token!r}; expected day, month, year, day+year, or all"
            )
    return tuple(kind for kind in GROUP_ORDER if kind in chosen)


def validate_year(text: str) -> str:
    """Validate a ``YYYY`` year filter."""
    if not _YEAR_RE.fullmatch(text):
        raise ValueError(f"invalid year {text!r}; expected YYYY")
    return text


def validate_month(text: str) -> str:
    """Validate a ``YYYY-MM`` month filter."""
    if not _MONTH_RE.fullmatch(text):
        raise ValueError(f"invalid month {text!r}; expected YYYY-MM")
    return text


def validate_day(text: str) -> str:
    """Validate a ``YYYY-MM-DD`` calendar day filter."""
    if not _DAY_RE.fullmatch(text):
        raise ValueError(f"invalid day {text!r}; expected YYYY-MM-DD")
    dt.date.fromisoformat(text)
    return text


def refuse_symlink(path: Path) -> None:
    """Raise UsageError when `path` is a symlink."""
    if path.is_symlink():
        raise UsageError(f"refusing to write through symlink: {path}")


def check_output_tree(root: Path, target: Path) -> None:
    """Refuse any symlink at `root` or any component between `root` and `target`."""
    refuse_symlink(root)
    rel_parts = target.relative_to(root).parts
    for depth in range(1, len(rel_parts) + 1):
        refuse_symlink(root.joinpath(*rel_parts[:depth]))


def _safe_child(root: Path, rel: str) -> Path:
    """Resolve `rel` strictly inside `root`, rejecting control chars, traversal, and symlinks."""
    if any(ch in rel for ch in _CONTROL_CHARS):
        raise UsageError(f"clip path contains control characters: {rel!r}")
    candidate = Path(rel)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise UsageError(f"clip path escapes categorized folder: {rel}")
    abs_path = Path(os.path.abspath(root / candidate))
    if abs_path == root or not abs_path.is_relative_to(root):
        raise UsageError(f"clip path escapes categorized folder: {rel}")
    rel_parts = abs_path.relative_to(root).parts
    for depth in range(1, len(rel_parts) + 1):
        if root.joinpath(*rel_parts[:depth]).is_symlink():
            raise UsageError(f"clip path traverses or points to a symlink: {rel}")
    return abs_path


def _read_json_bounded(path: Path, *, max_bytes: int) -> object:
    """Read and parse JSON from a regular, non-symlink file capped at `max_bytes`."""
    try:
        raw = cs_plan.read_regular_bytes(path, max_bytes=max_bytes)
        return json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read {path}: {cs_names.error_text(exc)}") from exc


def _load_rename_map(root: Path) -> dict[str, str]:
    """Load `<root>/notes/rename_map.json` when present; return empty mapping otherwise."""
    map_path = root / "notes" / "rename_map.json"
    if not os.path.lexists(map_path):
        return {}
    _safe_child(root, "notes/rename_map.json")
    raw = _read_json_bounded(map_path, max_bytes=_MAX_RENAME_MAP_BYTES)
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


def _parse_sidecar_summary(text: str) -> str:
    """Extract the condensed summary from a 6-line clip `.txt` sidecar, or empty string."""
    desc = cs_clip_txt.extract_description_lines(text)
    if desc is None:
        return ""
    title_line, scene_line, _transcript_line = desc
    scene_val = scene_line[cs_clip_txt.LABEL_WIDTH :]
    scene_obj: Scene | None = None
    if scene_val.startswith(cs_clip_txt.SCENE_PREFIX):
        end_idx = scene_val.find("] ")
        if end_idx != -1:
            scene_obj = Scene(text=scene_val[end_idx + 2 :].strip(), status="made")
    title_val = title_line[cs_clip_txt.LABEL_WIDTH :]
    title_obj: TitleRead | None = None
    prefix = f"{cs_clip_txt.TITLE_PREFIX} "
    if title_val.startswith(prefix):
        lines = tuple(
            part.strip()
            for part in title_val[len(prefix) :].split(" / ")
            if part.strip()
        )
        if lines:
            title_obj = TitleRead(lines=lines, status="read")
    return cs_categorize_names.pick_summary(scene_obj, title_obj)


def _sidecar_summary(root: Path, relpath: str) -> str:
    """Read a clip's `.txt` sidecar beside the clip or under `notes/`, bounded with O_NOFOLLOW."""
    posix_rel = PurePosixPath(relpath.replace("\\", "/"))
    candidates = (
        cs_categorize_names.sidecar_path(root, posix_rel, separate_notes=False),
        cs_categorize_names.sidecar_path(root, posix_rel, separate_notes=True),
    )
    for cand in candidates:
        try:
            check_output_tree(root, cand)
            raw = cs_plan.read_regular_bytes(cand, max_bytes=_MAX_SIDECAR_BYTES)
            summary = _parse_sidecar_summary(raw.decode("utf-8"))
        except (UsageError, OSError, UnicodeDecodeError, ValueError):
            continue
        if summary:
            return " ".join(summary.split())[:_MAX_SUMMARY_LEN]
    return ""


def _clip_summary(
    row: dict[str, object], root: Path, relpath: str, fallback_stem: str
) -> str:
    """Extract a clean single-line chapter label from row metadata or `.txt` sidecar."""
    raw_summary = row.get("summary")
    if isinstance(raw_summary, str) and raw_summary.strip():
        return " ".join(raw_summary.split())[:_MAX_SUMMARY_LEN]
    scene = row.get("scene")
    if isinstance(scene, dict) and scene.get("status") in ("ok", "made"):
        detail = scene.get("detail")
        if isinstance(detail, str) and detail.strip():
            return " ".join(detail.split())[:_MAX_SUMMARY_LEN]
    sidecar = _sidecar_summary(root, relpath)
    if sidecar:
        return sidecar
    return fallback_stem


def _resolve_clip_path(
    root: Path, destination: str, rename_map: dict[str, str]
) -> tuple[Path, str]:
    """Locate `destination` inside `root`, falling back to `rename_map` if renamed."""
    primary = _safe_child(root, destination)
    if primary.is_file():
        return primary, destination
    mapped = rename_map.get(destination) or rename_map.get(Path(destination).name)
    if mapped is not None:
        alt = _safe_child(root, mapped)
        if alt.is_file():
            return alt, mapped
    raise InputError(f"clip file not found: {destination}")


def _flag_skip_reason(raw_flags: object) -> str | None:
    """Return a skip reason when `raw_flags` is non-empty or malformed, else None."""
    if raw_flags is None:
        return None
    if not isinstance(raw_flags, list):
        return "invalid flags"
    if not raw_flags:
        return None
    return f"flagged ({', '.join(str(flag) for flag in raw_flags)})"


def load_categorized_clips(
    categorized_dir: Path,
) -> tuple[list[CompileClip], list[SkippedClip]]:
    """Load, validate, and chronologically sort dated clips from `categorized_dir`."""
    if categorized_dir.is_symlink():
        raise UsageError(f"{categorized_dir} is a symlink; pass the real folder")
    if not categorized_dir.is_dir():
        raise InputError(f"{categorized_dir} is not a folder")
    root = categorized_dir.resolve()
    cat_path = _safe_child(root, "categorize.json")
    if not cat_path.is_file():
        raise InputError(f"missing categorize.json in {categorized_dir}")
    doc = _read_json_bounded(cat_path, max_bytes=_MAX_CATEGORIZE_BYTES)
    rows = doc.get("clips") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise InputError(
            f"invalid categorize.json in {categorized_dir}: missing clips list"
        )

    rename_map = _load_rename_map(root)
    clips: list[CompileClip] = []
    skipped: list[SkippedClip] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        dest = row.get("destination")
        label = str(dest or row.get("source") or "unknown")
        if row.get("ok") is not True:
            skipped.append(SkippedClip(label, "categorize failed"))
            continue
        flag_reason = _flag_skip_reason(row.get("flags"))
        if flag_reason is not None:
            skipped.append(SkippedClip(label, flag_reason))
            continue
        vote = row.get("vote")
        day = vote.get("day") if isinstance(vote, dict) else None
        if not isinstance(day, str) or not day:
            skipped.append(SkippedClip(label, "undated"))
            continue
        try:
            validate_day(day)
        except ValueError as exc:
            raise InputError(f"invalid date {day!r} for clip {label}") from exc
        if not isinstance(dest, str) or not dest:
            skipped.append(SkippedClip(label, "missing destination"))
            continue
        resolved, relpath = _resolve_clip_path(root, dest, rename_map)
        raw_time = vote.get("time") if isinstance(vote, dict) else None
        time_str = raw_time if isinstance(raw_time, str) and raw_time else "00:00"
        tape = str(row.get("tape") or "")
        raw_start = row.get("start")
        start = (
            float(raw_start)
            if isinstance(raw_start, int | float) and not isinstance(raw_start, bool)
            else 0.0
        )
        clips.append(
            CompileClip(
                path=resolved,
                relpath=relpath,
                day=day,
                time=time_str,
                tape=tape,
                start=start,
                summary=_clip_summary(row, root, relpath, resolved.stem),
            )
        )
    clips.sort(key=lambda c: (c.day, c.time, c.tape, c.start))
    return clips, skipped


def filter_clips(
    clips: Sequence[CompileClip],
    *,
    years: Sequence[str] = (),
    months: Sequence[str] = (),
    days: Sequence[str] = (),
) -> list[CompileClip]:
    """Filter `clips` by optional repeatable year, month, and day filters."""
    year_set = set(years)
    month_set = set(months)
    day_set = set(days)
    out: list[CompileClip] = []
    for clip in clips:
        if year_set and clip.day[:4] not in year_set:
            continue
        if month_set and clip.day[:7] not in month_set:
            continue
        if day_set and clip.day not in day_set:
            continue
        out.append(clip)
    return out


def build_units(
    clips: Sequence[CompileClip], groups: Sequence[GroupKind], out_dir: Path
) -> list[CompileUnit]:
    """Group sorted `clips` into ordered day, month, and/or year compilation units."""
    units: list[CompileUnit] = []
    for kind in groups:
        buckets: dict[str, list[CompileClip]] = {}
        for clip in clips:
            key = (
                clip.day
                if kind == "day"
                else clip.day[:7]
                if kind == "month"
                else clip.day[:4]
            )
            buckets.setdefault(key, []).append(clip)
        subdir = out_dir / _GROUP_SUBDIRS[kind]
        for key in sorted(buckets):
            units.append(
                CompileUnit(
                    kind=kind,
                    key=key,
                    output=subdir / f"{key}.mp4",
                    clips=tuple(buckets[key]),
                )
            )
    return units
