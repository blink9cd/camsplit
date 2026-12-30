"""Per-clip checkpointing and `--resume` reuse for `categorize`.

Every categorize run appends one JSON line per finished clip to `progress.jsonl` inside
its run folder, after a one-line settings header. When `--resume` is passed, prior
`categorized/run-NN` folders with matching settings are scanned newest-first: any clip
that already passed (`ok: true`) with an intact `.mp4` and `.txt` beside it is carried
over into the new run without re-running OCR, Ollama, or Whisper.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, Literal, cast

import cs_area
import cs_categorize_names
import cs_categorize_overrides
import cs_categorize_record
import cs_clip_txt
import cs_plan
from cs_categorize_overrides import DateOverride
from cs_categorize_record import ClipRecord, Settings
from cs_categorize_types import (
    ClipSource,
    DateVote,
    Placement,
    Scene,
    TitleRead,
    Transcript,
)
from cs_errors import InputError

#: Incremental per-clip checkpoint written inside each categorize run folder.
PROGRESS_NAME: Final = "progress.jsonl"
#: Maximum byte size read from a prior `categorize.json` or `progress.jsonl` (16 MiB).
MAX_RESUME_BYTES: Final = 16 * 1024 * 1024
#: Maximum byte size read from a reused clip's `.txt` sidecar (4 MiB).
MAX_TXT_BYTES: Final = 4 * 1024 * 1024
#: Matches `run-01`, `run-02`, ... under `categorized/`.
_RUN_RE: Final = re.compile(r"^run-(\d+)$")
_TITLE_STATUSES: Final = frozenset({"read", "none", "failed"})
_SCENE_STATUSES: Final = frozenset({"made", "skipped", "failed"})
_TRANSCRIPT_STATUSES: Final = frozenset({"made", "no-speech", "skipped", "failed"})

#: Recorded source clip fingerprint: ``(size, mtime_ns, sha256_or_none)``.
type SourceFingerprint = tuple[int, int, str | None]


@dataclass(frozen=True)
class PriorClip:
    """A clip that already passed in an earlier categorize run."""

    destination: PurePosixPath
    txt_path: Path
    title: TitleRead
    scene: Scene
    transcript: Transcript


def read_resume_text(path: Path, *, max_bytes: int = MAX_RESUME_BYTES) -> str:
    """Read regular non-symlink UTF-8 text from *path*, capped at *max_bytes*."""
    return cs_plan.read_regular_bytes(path, max_bytes=max_bytes).decode("utf-8")


def read_txt_safe(path: Path) -> str:
    """Read a reused clip's `.txt` sidecar safely; raise InputError on bad/oversize file."""
    try:
        return read_resume_text(path, max_bytes=MAX_TXT_BYTES)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read prior clip text {path.name}: {exc}") from exc


def resume_settings(settings: Settings) -> dict[str, object]:
    """The settings subset that affects generated descriptions."""
    return {
        "transcript": settings.transcript,
        "whisper_model": str(settings.whisper_model),
        "vad_model": str(settings.vad_model),
        "language": settings.language,
        "scene": settings.scene,
        "caption_model": settings.caption_model,
        "ollama_models": str(settings.ollama_models),
    }


def reuse_clip(
    prior: Mapping[Path, PriorClip],
    source: ClipSource,
    vote: DateVote,
    placement: Placement,
) -> tuple[TitleRead, Scene, Transcript, str] | None:
    """Return `(title, scene, transcript, rewritten_txt)` when *source* can be reused.

    Re-renders lines 1-3 of the clip's `.txt` from *source*, *vote*, and *placement*
    while keeping lines 4-6 verbatim. Returns None when no prior clip exists or its
    `.txt` sidecar is missing, unreadable, or malformed.
    """
    reused = prior.get(source.path.resolve())
    if reused is None:
        return None
    try:
        prior_txt = read_txt_safe(reused.txt_path)
    except InputError:
        return None
    rewritten = cs_clip_txt.rewrite_header(prior_txt, source, vote, placement)
    parsed = cs_clip_txt.parse_descriptions(prior_txt)
    if rewritten is None or parsed is None:
        return None
    title_lines, scene_text, speech_text = parsed
    title = TitleRead(title_lines, reused.title.status, reused.title.detail)
    scene = Scene(
        scene_text, reused.scene.status, reused.scene.detail, reused.scene.model
    )
    transcript = Transcript(
        speech_text, reused.transcript.status, reused.transcript.detail
    )
    return (title, scene, transcript, rewritten)


def _settings_match(recorded: object, expected: Mapping[str, object]) -> bool:
    """True when *recorded* is a mapping agreeing with every key in *expected*."""
    return isinstance(recorded, Mapping) and all(
        recorded.get(k) == v for k, v in expected.items()
    )


def _append_jsonl(path: Path, payload: Mapping[str, object]) -> None:
    """Append one compact JSON line to *path* and flush immediately."""
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
        handle.flush()


def append_meta(run_dir: Path, settings: Settings) -> None:
    """Write the opening settings line to `run_dir/progress.jsonl`."""
    _append_jsonl(
        run_dir / PROGRESS_NAME, {"meta": True, "settings": resume_settings(settings)}
    )


def append_clip(
    run_dir: Path,
    record: ClipRecord,
    *,
    source_print: cs_area.InputPrint | None = None,
) -> None:
    """Append one finished clip's JSON record (with source fingerprint) to `progress.jsonl`."""
    doc = cs_categorize_record.clip_doc(record)
    if source_print is not None:
        doc["source_size"] = source_print.size
        doc["source_mtime_ns"] = source_print.mtime_ns
        doc["source_sha256"] = source_print.sha256
    else:
        try:
            info = record.source.stat()
        except OSError:
            info = None
        if info is not None and stat.S_ISREG(info.st_mode):
            doc["source_size"] = info.st_size
            doc["source_mtime_ns"] = info.st_mtime_ns
    _append_jsonl(run_dir / PROGRESS_NAME, doc)


def clear_progress(run_dir: Path) -> None:
    """Remove `run_dir/progress.jsonl` once `categorize.json` has been written."""
    (run_dir / PROGRESS_NAME).unlink(missing_ok=True)


def _run_dirs(categorized_dir: Path) -> list[Path]:
    """Existing non-symlink `run-NN` folders under *categorized_dir*, newest first."""
    try:
        entries = list(categorized_dir.iterdir())
    except OSError:
        return []
    found: list[tuple[int, Path]] = []
    for entry in entries:
        match = _RUN_RE.match(entry.name)
        if match and not entry.is_symlink() and entry.is_dir():
            found.append((int(match.group(1)), entry))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in found]


def _safe_relpath(raw: object) -> PurePosixPath | None:
    """Parse *raw* as a clean relative POSIX path with no parent traversal."""
    if (
        not isinstance(raw, str)
        or not raw
        or any(ch in raw for ch in ("\x00", "\\", ":"))
    ):
        return None
    rel = PurePosixPath(raw)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    return rel


def _safe_resolve(raw: str) -> Path | None:
    """Resolve *raw* to an absolute Path, returning None on NUL bytes or path errors."""
    if not raw or "\x00" in raw:
        return None
    try:
        return Path(raw).resolve()
    except (ValueError, OSError):
        return None


def _parse_read(raw: object, allowed: frozenset[str]) -> tuple[str, str] | None:
    """Extract `(status, detail)` from a recorded read object, or None."""
    if not isinstance(raw, Mapping):
        return None
    status, detail = raw.get("status"), raw.get("detail")
    if isinstance(status, str) and status in allowed and isinstance(detail, str):
        return status, detail
    return None


def _inputs_fingerprints(doc: Mapping[str, object]) -> dict[Path, SourceFingerprint]:
    """Extract unchanged input file fingerprints from `categorize.json`'s `inputs` list."""
    tapes = doc.get("inputs")
    if not isinstance(tapes, list):
        return {}
    prints: dict[Path, SourceFingerprint] = {}
    for tape in tapes:
        if not isinstance(tape, Mapping):
            continue
        files = tape.get("files")
        if not isinstance(files, list):
            continue
        for item in files:
            if not isinstance(item, Mapping) or item.get("changed") is True:
                continue
            raw_path = item.get("path")
            size = item.get("size")
            mtime_ns = item.get("mtime_ns")
            sha256 = item.get("sha256")
            if (
                isinstance(raw_path, str)
                and type(size) is int
                and size >= 0
                and type(mtime_ns) is int
                and isinstance(sha256, str)
                and sha256
            ):
                resolved = _safe_resolve(raw_path)
                if resolved is not None:
                    prints[resolved] = (size, mtime_ns, sha256)
    return prints


def _row_fingerprint(row: Mapping[str, object]) -> SourceFingerprint | None:
    """Extract `(size, mtime_ns, sha256_or_none)` recorded directly on a `progress.jsonl` row."""
    size = row.get("source_size")
    mtime_ns = row.get("source_mtime_ns")
    if type(size) is not int or size < 0 or type(mtime_ns) is not int:
        return None
    sha_raw = row.get("source_sha256")
    sha = sha_raw if isinstance(sha_raw, str) and sha_raw else None
    return size, mtime_ns, sha


def _source_matches(
    source_path: Path,
    recorded: SourceFingerprint,
    current_prints: Mapping[Path, cs_area.InputPrint] | None,
) -> bool:
    """True when *source_path* matches *recorded* size, mtime_ns, and hash (when present)."""
    rec_size, rec_mtime_ns, rec_sha256 = recorded
    if current_prints is not None:
        cur = current_prints.get(source_path)
        if cur is None or cur.size != rec_size or cur.mtime_ns != rec_mtime_ns:
            return False
        return rec_sha256 is None or cur.sha256 == rec_sha256
    try:
        info = source_path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_size == rec_size
        and info.st_mtime_ns == rec_mtime_ns
    )


def _prior_from_row(
    run_dir: Path,
    row: object,
    caption_model: str,
    *,
    recorded_prints: Mapping[Path, SourceFingerprint] | None,
    current_prints: Mapping[Path, cs_area.InputPrint] | None,
    transcript_ready: bool = False,
    scene_ready: bool = False,
) -> tuple[Path, PriorClip] | None:
    """Validate one recorded clip row, its source fingerprint, and its on-disk files."""
    if not isinstance(row, Mapping) or row.get("ok") is not True:
        return None
    source_raw = row.get("source")
    rel = _safe_relpath(row.get("destination"))
    if not isinstance(source_raw, str) or rel is None:
        return None
    resolved_source = _safe_resolve(source_raw)
    if resolved_source is None:
        return None
    recorded = (
        recorded_prints.get(resolved_source)
        if recorded_prints is not None
        else _row_fingerprint(row)
    )
    if recorded is None or not _source_matches(
        resolved_source, recorded, current_prints
    ):
        return None
    try:
        real_run = Path(os.path.realpath(run_dir))
        clip_path = run_dir.joinpath(*rel.parts)
        beside_txt = clip_path.with_suffix(".txt")
        notes_txt = run_dir.joinpath("notes", *rel.with_suffix(".txt").parts)
        txt_path = beside_txt if beside_txt.exists() else notes_txt
        clip_bad = (
            clip_path.is_symlink()
            or txt_path.is_symlink()
            or not Path(os.path.realpath(clip_path)).is_relative_to(real_run)
            or not Path(os.path.realpath(txt_path)).is_relative_to(real_run)
            or not clip_path.is_file()
            or not txt_path.is_file()
        )
    except (ValueError, OSError):
        return None
    if clip_bad:
        return None
    title_raw = _parse_read(row.get("title"), _TITLE_STATUSES)
    scene_raw = _parse_read(row.get("scene"), _SCENE_STATUSES)
    tx_raw = _parse_read(row.get("transcript"), _TRANSCRIPT_STATUSES)
    if title_raw is None or scene_raw is None or tx_raw is None:
        return None
    if (transcript_ready and tx_raw[0] == "skipped") or (
        scene_ready and scene_raw[0] == "skipped"
    ):
        # Models are now available: do not carry over a previously skipped read.
        return None
    prior = PriorClip(
        destination=rel,
        txt_path=txt_path,
        title=TitleRead(
            (), cast(Literal["read", "none", "failed"], title_raw[0]), title_raw[1]
        ),
        scene=Scene(
            "",
            cast(Literal["made", "skipped", "failed"], scene_raw[0]),
            scene_raw[1],
            caption_model,
        ),
        transcript=Transcript(
            "",
            cast(Literal["made", "no-speech", "skipped", "failed"], tx_raw[0]),
            tx_raw[1],
        ),
    )
    return resolved_source, prior


def _rows_from_json(
    path: Path, expected: Mapping[str, object]
) -> tuple[list[object], dict[Path, SourceFingerprint]] | None:
    """Clip rows and input fingerprints from a matching `categorize.json`, or None."""
    try:
        doc = json.loads(read_resume_text(path, max_bytes=MAX_RESUME_BYTES))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(doc, Mapping) or not _settings_match(
        doc.get("settings"), expected
    ):
        return None
    clips = doc.get("clips")
    if not isinstance(clips, list):
        return None
    return clips, _inputs_fingerprints(doc)


def _rows_from_jsonl(path: Path, expected: Mapping[str, object]) -> list[object] | None:
    """Clip rows from a matching `progress.jsonl`, ignoring any truncated tail line."""
    try:
        lines = read_resume_text(path, max_bytes=MAX_RESUME_BYTES).splitlines()
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not lines:
        return None
    try:
        header = json.loads(lines[0])
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(header, Mapping)
        or header.get("meta") is not True
        or not _settings_match(header.get("settings"), expected)
    ):
        return None
    rows: list[object] = []
    for line in lines[1:]:
        try:
            rows.append(json.loads(line))
        except (ValueError, RecursionError):
            continue
    return rows


def load_prior_overrides(
    categorized_dir: Path, *, clip_names: Collection[str] | None = None
) -> dict[str, DateOverride]:
    """Load `notes/overrides.json` from prior runs, scoped to *clip_names* when given."""
    if categorized_dir.is_symlink() or not categorized_dir.is_dir():
        return {}
    if clip_names is not None and not clip_names:
        return {}
    found: dict[str, DateOverride] = {}
    for run_dir in _run_dirs(categorized_dir):
        notes_dir = run_dir / cs_categorize_names.NOTES_DIR
        if notes_dir.is_symlink() or not notes_dir.is_dir():
            continue
        ov_path = notes_dir / "overrides.json"
        if ov_path.is_symlink() or not ov_path.is_file():
            continue
        loaded = cs_categorize_overrides.load_overrides(ov_path)
        if clip_names is None:
            return loaded
        for name, entry in loaded.items():
            if name in clip_names:
                found.setdefault(name, entry)
    return found


def load_reusable(
    categorized_dir: Path,
    settings: Settings,
    *,
    source_prints: Mapping[Path, cs_area.InputPrint] | None = None,
    transcript_ready: bool = False,
    scene_ready: bool = False,
) -> dict[Path, PriorClip]:
    """Map resolved source clip paths to reusable prior results from matching runs."""
    if categorized_dir.is_symlink() or not categorized_dir.is_dir():
        return {}
    expected = resume_settings(settings)
    current_prints = (
        {p.resolve(): v for p, v in source_prints.items()}
        if source_prints is not None
        else None
    )
    found: dict[Path, PriorClip] = {}
    for run_dir in _run_dirs(categorized_dir):
        from_json = _rows_from_json(run_dir / "categorize.json", expected)
        if from_json is not None:
            rows, recorded_prints = from_json
        else:
            jsonl_rows = _rows_from_jsonl(run_dir / PROGRESS_NAME, expected)
            if jsonl_rows is None:
                continue
            rows, recorded_prints = jsonl_rows, None
        for row in rows:
            parsed = _prior_from_row(
                run_dir,
                row,
                settings.caption_model,
                recorded_prints=recorded_prints,
                current_prints=current_prints,
                transcript_ready=transcript_ready,
                scene_ready=scene_ready,
            )
            if parsed is not None:
                found.setdefault(parsed[0], parsed[1])
    return found
