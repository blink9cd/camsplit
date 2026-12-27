"""Post-watch recategorize and re-date engine for `camsplit recategorize`.

Applies verified date overrides and year shifts to an existing `categorized/run-NN`
folder without re-running Whisper, Ollama, Tesseract, or `clean`. In-place updates write
an atomic backup of `categorize.json`, move only changed `.mp4` and `.txt` files, rewrite
sidecar headers while preserving descriptions verbatim, prune empty year folders, keep
`categorize.json` synchronized with disk paths, and persist merged overrides to
`notes/overrides.json`.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

import cs_categorize_names
import cs_categorize_overrides
import cs_clip_txt
import cs_recategorize_plan
from cs_categorize_overrides import DateOverride
from cs_categorize_types import Scene, TitleRead, Transcript
from cs_errors import InputError, UsageError
from cs_recategorize_plan import LoadedRun, PlannedMove, ShiftSpec


@dataclass(frozen=True)
class ChangeRecord:
    """One clip's before/after summary returned by `recategorize`."""

    key: str
    tag: str
    old_relpath: PurePosixPath
    new_relpath: PurePosixPath
    old_day: str | None
    new_day: str | None
    old_flags: tuple[str, ...]
    new_flags: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        """Serialize as a JSON-friendly dictionary."""
        return {
            "key": self.key,
            "tag": self.tag,
            "old_relpath": str(self.old_relpath),
            "new_relpath": str(self.new_relpath),
            "old_day": self.old_day,
            "new_day": self.new_day,
            "old_flags": list(self.old_flags),
            "new_flags": list(self.new_flags),
        }


@dataclass(frozen=True)
class RecategorizeOutcome:
    """Summary of a `recategorize` dry-run or execution."""

    target_dir: Path
    dry_run: bool
    backup_path: Path | None
    changes: tuple[ChangeRecord, ...]
    total_count: int
    warnings: tuple[str, ...] = ()

    @property
    def changed_count(self) -> int:
        """Number of clips whose path, vote, or flags changed."""
        return len(self.changes)


def _write_atomic(target: Path, payload: bytes) -> None:
    """Atomically write *payload* to *target* via temp file + fsync + `os.replace`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cs-", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _unique_backup_path(run_dir: Path, folder: PurePosixPath, stem: str) -> Path:
    """Pick a non-existing backup path under *folder*, adding `-2`, `-3`, ... on ties."""
    candidate_rel = folder / f"{stem}.json"
    dest = cs_recategorize_plan.check_inside_dir(run_dir, candidate_rel)
    if not dest.exists():
        return dest
    suffix = 2
    while True:
        candidate_rel = folder / f"{stem}-{suffix}.json"
        dest = cs_recategorize_plan.check_inside_dir(run_dir, candidate_rel)
        if not dest.exists():
            return dest
        suffix += 1


def _backup_categorize_json(run_dir: Path, raw_bytes: bytes) -> Path:
    """Write an atomic backup of `categorize.json` before in-place mutations."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    notes_rel = PurePosixPath(cs_categorize_names.NOTES_DIR)
    notes_dir = cs_recategorize_plan.check_inside_dir(run_dir, notes_rel)
    if notes_dir.is_dir():
        dest = _unique_backup_path(run_dir, notes_rel, f"categorize.bak-{stamp}")
    else:
        plain = cs_recategorize_plan.check_inside_dir(
            run_dir, PurePosixPath("categorize.bak.json")
        )
        dest = (
            plain
            if not plain.exists()
            else _unique_backup_path(
                run_dir, PurePosixPath(), f"categorize.bak-{stamp}"
            )
        )
    _write_atomic(dest, raw_bytes)
    return dest


def _rewrite_sidecar_text(move: PlannedMove) -> str:
    """Rewrite lines 1-3 of the clip's `.txt` sidecar, or render a fresh 6-line record."""
    if move.clip.prior_txt is not None:
        rewritten = cs_clip_txt.rewrite_header(
            move.clip.prior_txt, move.clip.source, move.new_vote, move.new_placement
        )
        if rewritten is not None:
            return rewritten
    title = move.clip.title or TitleRead((), "none")
    scene = move.clip.scene or Scene("", "skipped", "recategorized")
    transcript = Transcript("", "skipped", "recategorized")
    return cs_clip_txt.render(
        move.clip.source, move.new_vote, move.new_placement, title, transcript, scene
    )


def _fold_rel(rel: PurePosixPath) -> str:
    """Case-folded POSIX relative path for APFS/exFAT collision checks."""
    return str(rel).casefold()


def _check_collisions(
    run_dir: Path, moves: Sequence[PlannedMove], *, in_place: bool
) -> None:
    """Refuse duplicate target paths or collisions with unrelated files on disk."""
    seen: set[str] = set()
    moving_sources = {
        _fold_rel(m.clip.current_relpath)
        for m in moves
        if m.changed and m.new_placement.relpath != m.clip.current_relpath
    }
    for move in moves:
        dest_rel = move.new_placement.relpath
        folded = _fold_rel(dest_rel)
        if folded in seen:
            raise UsageError(f"destination collision for {dest_rel}")
        seen.add(folded)
        if in_place and move.changed and dest_rel != move.clip.current_relpath:
            dest_path = cs_recategorize_plan.check_inside_dir(run_dir, dest_rel)
            if dest_path.exists() and folded not in moving_sources:
                raise UsageError(
                    f"destination {dest_rel} already exists on disk; refusing to overwrite"
                )


def _rollback_renames(done: Sequence[tuple[Path, Path]]) -> None:
    """Undo completed `(src, dst)` renames in reverse order, best-effort."""
    for src, dst in reversed(done):
        with contextlib.suppress(OSError):
            os.replace(dst, src)


def _new_stage_path(directory: Path) -> Path:
    """Reserve a unique temporary staging path in *directory*."""
    fd, name = tempfile.mkstemp(prefix=".cs-", suffix=".tmp", dir=directory)
    os.close(fd)
    return Path(name)


def _same_path(first: Path, second: Path) -> bool:
    """True when *first* and *second* point to the same inode or case-folded path."""
    if str(first.resolve()).casefold() == str(second.resolve()).casefold():
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:  # pragma: no cover - defensive on vanishing file
        return False


def _apply_in_place(
    run: LoadedRun, moves: Sequence[PlannedMove], updated_bytes: bytes
) -> None:
    """Move `.mp4` files, write sidecars, and commit `categorize.json` with rollback."""
    done: list[tuple[Path, Path]] = []
    staged: list[tuple[Path, Path]] = []
    old_txts_to_unlink: list[Path] = []
    new_txts_created: list[Path] = []
    overwritten_txts: list[tuple[Path, bytes]] = []
    written_txts: list[Path] = []
    pending_stage: Path | None = None
    try:
        # Phase 1: stage moving .mp4 files with unique temp names to avoid collisions.
        for move in moves:
            if not move.changed:
                continue
            old_rel, new_rel = move.clip.current_relpath, move.new_placement.relpath
            if old_rel == new_rel:
                continue
            old_mp4 = cs_recategorize_plan.check_inside_dir(run.run_dir, old_rel)
            new_mp4 = cs_recategorize_plan.check_inside_dir(run.run_dir, new_rel)
            if not old_mp4.is_file():
                raise InputError(f"clip file missing on disk: {old_rel}")
            pending_stage = _new_stage_path(old_mp4.parent)
            os.replace(old_mp4, pending_stage)
            done.append((old_mp4, pending_stage))
            staged.append((pending_stage, new_mp4))
            pending_stage = None
        # Phase 2: move staged .mp4 files to final destinations.
        for stage_mp4, new_mp4 in staged:
            new_mp4.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage_mp4, new_mp4)
            done.append((stage_mp4, new_mp4))
        # Phase 3: write `.txt` sidecars; defer unlinking old sidecars until JSON commits.
        for move in moves:
            if not move.changed:
                continue
            new_txt_rel = cs_recategorize_plan.sidecar_relpath(
                move.new_placement.relpath, separate_notes=run.separate_notes
            )
            new_txt = cs_recategorize_plan.check_inside_dir(run.run_dir, new_txt_rel)
            if new_txt.exists():
                overwritten_txts.append((new_txt, new_txt.read_bytes()))
            else:
                new_txts_created.append(new_txt)
            _write_atomic(new_txt, _rewrite_sidecar_text(move).encode("utf-8"))
            written_txts.append(new_txt)
            old_txt = move.clip.current_txt_path
            if old_txt is not None and old_txt.exists():
                old_txts_to_unlink.append(old_txt)
        _write_atomic(run.run_dir / "categorize.json", updated_bytes)
    except BaseException:
        if pending_stage is not None:
            pending_stage.unlink(missing_ok=True)
        for created in new_txts_created:
            created.unlink(missing_ok=True)
        for overwritten, prior_bytes in reversed(overwritten_txts):
            with contextlib.suppress(OSError):
                _write_atomic(overwritten, prior_bytes)
        _rollback_renames(done)
        raise
    for old_txt in old_txts_to_unlink:
        if not any(_same_path(old_txt, written) for written in written_txts):
            old_txt.unlink(missing_ok=True)
    _prune_empty_dirs(run.run_dir)


def _prune_empty_dirs(run_dir: Path) -> None:
    """Remove empty `by_year/<YYYY>`, `undated`, and mirrored `notes/` subdirectories."""
    notes_dir = run_dir / cs_categorize_names.NOTES_DIR
    prefixes = [run_dir, notes_dir] if not notes_dir.is_symlink() else [run_dir]
    for base in (p / "by_year" for p in prefixes):
        if base.is_dir() and not base.is_symlink():
            for child in list(base.iterdir()):
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and not any(child.iterdir())
                ):
                    child.rmdir()
            if not any(base.iterdir()):
                base.rmdir()
    for undated in (p / "undated" for p in prefixes):
        if undated.is_dir() and not undated.is_symlink() and not any(undated.iterdir()):
            undated.rmdir()


def _copy_to_out_dir(
    run: LoadedRun, moves: Sequence[PlannedMove], out_dir: Path
) -> None:
    """Populate a brand-new *out_dir* with all clips and updated sidecars."""
    if out_dir.is_symlink() or out_dir.exists():
        raise UsageError(
            f"output folder {out_dir} already exists; refusing to overwrite"
        )
    out_dir.mkdir(parents=True, exist_ok=False)
    try:
        for move in moves:
            old_mp4 = cs_recategorize_plan.check_inside_dir(
                run.run_dir, move.clip.current_relpath
            )
            if not old_mp4.is_file():
                raise InputError(
                    f"clip file missing on disk: {move.clip.current_relpath}"
                )
            new_mp4 = out_dir.joinpath(*move.new_placement.relpath.parts)
            new_mp4.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old_mp4, new_mp4)
            new_txt = cs_categorize_names.sidecar_path(
                out_dir,
                move.new_placement.relpath,
                separate_notes=run.separate_notes,
            )
            if move.changed or move.clip.prior_txt is None:
                txt_body = _rewrite_sidecar_text(move)
            else:
                txt_body = move.clip.prior_txt
            _write_atomic(new_txt, txt_body.encode("utf-8"))
    except BaseException:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise


def _updated_doc(run: LoadedRun, moves: Sequence[PlannedMove]) -> dict[str, object]:
    """Return a copy of `categorize.json` with destinations, votes, and flags updated."""
    doc = copy.deepcopy(run.doc)
    clips = doc["clips"]
    assert isinstance(clips, list)
    for move in moves:
        row = clips[move.clip.row_index]
        assert isinstance(row, dict)
        row["destination"] = str(move.new_placement.relpath)
        vote_doc: dict[str, object] = {
            "day": (
                move.new_vote.day.isoformat() if move.new_vote.day is not None else None
            ),
            "time": move.new_vote.hhmm,
            "share": move.new_vote.share,
            "voters": move.new_vote.voters,
            "winners": move.new_vote.winners,
        }
        if move.new_vote.override:
            vote_doc["override"] = True
        row["vote"] = vote_doc
        row["flags"] = [f.value for f in move.new_flags]
    return doc


def _load_existing_overrides(source_dir: Path) -> dict[str, DateOverride]:
    """Load and validate `<source_dir>/notes/overrides.json` when present, else `{}`."""
    ov_rel = PurePosixPath(cs_categorize_names.NOTES_DIR, "overrides.json")
    existing = cs_recategorize_plan.check_inside_dir(source_dir, ov_rel)
    if not existing.exists():
        return {}
    return cs_categorize_overrides.load_overrides(existing)


def _persist_overrides(
    existing_overrides: Mapping[str, DateOverride],
    target_dir: Path,
    new_overrides: Mapping[str, DateOverride],
    clips: Sequence[cs_recategorize_plan.LoadedClip],
) -> None:
    """Merge *new_overrides* with *existing_overrides* and save atomically."""
    ov_rel = PurePosixPath(cs_categorize_names.NOTES_DIR, "overrides.json")
    merged = dict(existing_overrides)
    for clip in clips:
        if clip.raw_key in new_overrides:
            stale = [
                k
                for k in merged
                if k != clip.raw_key and cs_recategorize_plan.key_matches_clip(k, clip)
            ]
            for key in stale:
                merged.pop(key, None)
    merged.update(new_overrides)
    payload = {
        k: cs_categorize_overrides.override_to_json(v)
        for k, v in sorted(merged.items())
    }
    out_path = cs_recategorize_plan.check_inside_dir(target_dir, ov_rel)
    _write_atomic(out_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))


def recategorize(
    categorized_dir: Path,
    *,
    overrides: Mapping[str, DateOverride] | None = None,
    shifts: Sequence[str | ShiftSpec] = (),
    out_dir: Path | None = None,
    dry_run: bool = False,
) -> RecategorizeOutcome:
    """Re-date and move clips in *categorized_dir* (in-place by default, or into *out_dir*)."""
    ov_map = overrides or {}
    parsed_shifts = tuple(
        s if isinstance(s, ShiftSpec) else cs_recategorize_plan.parse_shift_spec(s)
        for s in shifts
    )
    if not ov_map and not parsed_shifts:
        raise UsageError("provide at least one of --overrides or --shift")
    run = cs_recategorize_plan.load_run(categorized_dir)
    warn_list: list[str] = []
    resolved = cs_recategorize_plan.resolve_overrides(
        run.clips, ov_map, parsed_shifts, warnings=warn_list
    )
    moves = cs_recategorize_plan.plan_moves(run, resolved)
    in_place = out_dir is None
    _check_collisions(run.run_dir, moves, in_place=in_place)
    changes = tuple(
        ChangeRecord(
            key=m.clip.raw_key,
            tag=m.clip.tag,
            old_relpath=m.clip.current_relpath,
            new_relpath=m.new_placement.relpath,
            old_day=m.clip.vote.day.isoformat() if m.clip.vote.day else None,
            new_day=m.new_vote.day.isoformat() if m.new_vote.day else None,
            old_flags=tuple(f.value for f in m.clip.flags),
            new_flags=tuple(f.value for f in m.new_flags),
        )
        for m in moves
        if m.changed
    )
    target = run.run_dir if out_dir is None else out_dir
    if dry_run or (in_place and not changes):
        return RecategorizeOutcome(
            target_dir=target,
            dry_run=dry_run,
            backup_path=None,
            changes=changes,
            total_count=len(moves),
            warnings=tuple(warn_list),
        )
    existing_overrides = _load_existing_overrides(run.run_dir)
    updated = _updated_doc(run, moves)
    updated_bytes = (json.dumps(updated, indent=2) + "\n").encode("utf-8")
    backup: Path | None = None
    if out_dir is None:
        backup = _backup_categorize_json(run.run_dir, run.raw_bytes)
        _apply_in_place(run, moves, updated_bytes)
    else:
        _copy_to_out_dir(run, moves, out_dir)
        _write_atomic(target / "categorize.json", updated_bytes)
    _persist_overrides(existing_overrides, target, resolved, run.clips)
    return RecategorizeOutcome(
        target_dir=target,
        dry_run=False,
        backup_path=backup,
        changes=changes,
        total_count=len(moves),
        warnings=tuple(warn_list),
    )


def load_library_summary(categorized_dir: Path) -> dict[str, object]:
    """Build the structured JSON library summary for the Review App's Library tab."""
    run = cs_recategorize_plan.load_run(categorized_dir)
    years: set[str] = set()
    flag_counts: Counter[str] = Counter()
    items: list[dict[str, object]] = []
    for clip in run.clips:
        year = (
            f"{clip.vote.day.year:04d}"
            if (not clip.flags and clip.vote.day is not None)
            else None
        )
        if year is not None:
            years.add(year)
        for fl in clip.flags:
            flag_counts[fl.value] += 1
        items.append(
            {
                "key": clip.raw_key,
                "tag": clip.tag,
                "tape": clip.source.tape_slug,
                "index": clip.source.index,
                "relpath": str(clip.current_relpath),
                "filename": clip.current_relpath.name,
                "year": year,
                "day": clip.vote.day.isoformat() if clip.vote.day is not None else None,
                "time": clip.vote.hhmm,
                "flags": [f.value for f in clip.flags],
                "override": clip.vote.override,
                "summary": cs_categorize_names.pick_summary(clip.scene, clip.title),
                "scene": clip.scene.text if clip.scene is not None else "",
                "title_text": " / ".join(clip.title.lines) if clip.title else "",
                "duration": round(clip.source.duration, 2),
            }
        )
    return {
        "categorized_dir": str(run.run_dir.resolve()),
        "clean_names": run.clean_names,
        "separate_notes": run.separate_notes,
        "clips": items,
        "years": sorted(years),
        "flag_counts": dict(sorted(flag_counts.items())),
    }
