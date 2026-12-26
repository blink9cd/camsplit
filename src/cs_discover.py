"""Folder and recursive tape discovery for ``analyze`` and ``split``.

Walks ``--input-dir`` folders in deterministic path order, matching ``VIDEO_SUFFIXES``
case-insensitively while skipping hidden entries, symlinked folders, symlinked files that
escape the root, ``.part`` files, and camsplit's own output folders (marked with
``.camsplit-work`` or carrying ``plan.json``, ``signals.json``, or ``splits.csv``).
Computes flat, single-segment slugs that stay unique across subfolders and multiple input
folders without breaking existing top-level run paths.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_area
import cs_evaluate
from cs_errors import InputError, UsageError

#: File names that identify a camsplit work root or run folder during discovery.
OWN_OUTPUT_ARTIFACTS: Final[frozenset[str]] = frozenset(
    {cs_area.WORK_MARKER, "plan.json", "signals.json", "splits.csv"}
)
#: In-progress suffix excluded even when paired with a video extension (e.g. ``.part.mp4``).
PART_SUFFIX: Final = ".part"
#: Length of the hex hash appended when two discovered tapes share a base slug.
_COLLISION_HEX_LEN: Final = 6


@dataclass(frozen=True)
class DiscoveredTape:
    """One tape to process, the ``--input-dir`` it came from (if any), and its slug."""

    path: Path
    source_dir: Path | None
    slug: str


def is_video_tape(path: Path) -> bool:
    """Whether `path` is a non-hidden, non-``.part`` regular video file."""
    if path.name.startswith("."):
        return False
    if any(suffix.lower() == PART_SUFFIX for suffix in path.suffixes):
        return False
    return path.suffix.lower() in cs_evaluate.VIDEO_SUFFIXES and path.is_file()


def _is_own_output_dir(folder: Path) -> bool:
    """Whether `folder` holds a camsplit work marker or run artifact."""
    return any(os.path.lexists(folder / name) for name in OWN_OUTPUT_ARTIFACTS)


def _list_dir(folder: Path, *, is_root: bool) -> list[Path] | None:
    """Return `folder`'s entries sorted by name; raise InputError for unreadable root."""
    try:
        return sorted(folder.iterdir(), key=lambda entry: entry.name)
    except OSError as exc:
        if is_root:
            raise InputError(f"cannot read {folder}: {exc.strerror or exc}") from exc
        return None


def _within_root(entry: Path, root_resolved: Path) -> bool:
    """Whether `entry` resolves to a non-hidden, non-output file inside `root_resolved`."""
    try:
        resolved = entry.resolve()
    except OSError:  # pragma: no cover - cyclic/unresolvable OS symlink error
        return False
    if not resolved.is_relative_to(root_resolved):
        return False
    rel = resolved.relative_to(root_resolved)
    if any(part.startswith(".") for part in rel.parts):
        return False
    parent = resolved.parent
    while parent != root_resolved and parent.is_relative_to(root_resolved):
        if _is_own_output_dir(parent):
            return False
        parent = parent.parent
    return True


# fuzz-target
def discover_tapes(root: Path, *, recursive: bool = False) -> list[Path]:
    """Return sorted video tapes under `root`, skipping hidden, symlinked-dir, and output trees.

    Raises UsageError when `root` is missing or not a directory, and InputError when `root`
    cannot be read. Unreadable subfolders during a recursive walk are skipped.
    """
    if not root.exists() or not root.is_dir():
        raise UsageError(
            f"{root} is not an existing folder: pass a folder to --input-dir"
        )
    if _is_own_output_dir(root):
        return []
    root_resolved = root.resolve()
    found: list[Path] = []
    stack: list[tuple[Path, bool]] = [(root, True)]
    while stack:
        current, is_root = stack.pop()
        entries = _list_dir(current, is_root=is_root)
        if entries is None:
            continue
        subdirs: list[Path] = []
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_symlink():
                if entry.is_dir():
                    continue
                if is_video_tape(entry) and _within_root(entry, root_resolved):
                    found.append(entry)
            elif entry.is_dir():
                if recursive and not _is_own_output_dir(entry):
                    subdirs.append(entry)
            elif is_video_tape(entry):
                found.append(entry)
        stack.extend((folder, False) for folder in reversed(subdirs))
    return sorted(found)


def _base_slug(path: Path, source_dir: Path | None) -> str:
    """Flat base slug: stem for explicit/top-level tapes, relative path for subfolder tapes."""
    if source_dir is None:
        return cs_area.slug(path.stem)
    rel = path.relative_to(source_dir)
    if len(rel.parts) == 1:
        return cs_area.slug(path.stem)
    return cs_area.slug(rel.with_suffix("").as_posix())


def _disambiguation_key(
    path: Path, source_dir: Path | None, rel_counts: Counter[str]
) -> str:
    """Stable key for hashing colliding slugs: relative POSIX path when unique, else resolved."""
    if source_dir is not None:
        rel_key = path.relative_to(source_dir).as_posix()
        if rel_counts[rel_key] == 1:
            return rel_key
    return path.resolve().as_posix()


def _resolve_collisions(
    raw: list[tuple[Path, Path | None, str]],
) -> list[DiscoveredTape]:
    """Append a deterministic short hash only to slugs shared by multiple items."""
    slug_counts = Counter(base for _, _, base in raw)
    rel_counts = Counter(
        path.relative_to(source_dir).as_posix()
        for path, source_dir, _ in raw
        if source_dir is not None
    )
    resolved: list[DiscoveredTape] = []
    for path, source_dir, base in raw:
        if slug_counts[base] > 1:
            key = _disambiguation_key(path, source_dir, rel_counts)
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[
                :_COLLISION_HEX_LEN
            ]
            final_slug = f"{base}_{digest}"
        else:
            final_slug = base
        resolved.append(
            DiscoveredTape(path=path, source_dir=source_dir, slug=final_slug)
        )
    return resolved


def collect_tapes(
    inputs: Sequence[Path],
    input_dirs: Sequence[Path],
    *,
    recursive: bool = False,
) -> list[DiscoveredTape]:
    """Expand `--input` and `--input-dir` into tapes with collision-free flat slugs.

    Raises UsageError when neither is given or when any `--input-dir` holds no video tapes.
    """
    if not inputs and not input_dirs:
        raise UsageError("give --input, --input-dir, or both")
    raw: list[tuple[Path, Path | None, str]] = [
        (tape, None, _base_slug(tape, None)) for tape in inputs
    ]
    for folder in input_dirs:
        tapes = discover_tapes(folder, recursive=recursive)
        if not tapes:
            raise UsageError(f"no video tapes found in {folder}")
        raw.extend((tape, folder, _base_slug(tape, folder)) for tape in tapes)
    return _resolve_collisions(raw)


def work_roots_for(
    items: Sequence[DiscoveredTape],
    input_dirs: Sequence[Path],
    explicit: Path | None,
) -> list[Path]:
    """Each tape's work folder, all checked against tapes and input dirs before any read."""
    roots = [
        cs_area.work_root(item.path, explicit, input_dir=item.source_dir)
        for item in items
    ]
    protected = [*(item.path for item in items), *input_dirs]
    for root in roots:
        cs_area.refuse_a_file_as_work(root)
        cs_area.check_output_allowed(root, protected)
    return roots


def require_an_input(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Exit 2 through `parser` unless --input or --input-dir was given, or --recursive misapplied."""
    if not args.input and not args.input_dir:
        parser.error("give --input, --input-dir, or both")
    if args.recursive and not args.input_dir:
        parser.error("--recursive requires --input-dir")
