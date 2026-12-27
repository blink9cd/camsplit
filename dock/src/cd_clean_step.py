"""Clean-step settings parsing, cache-reuse matching, and child invocation for `cd_job`."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import cd_record
import cs_clean
import cs_clean_record
import cs_resume
from cs_errors import UsageError


def parse_clean_settings(
    mode: str, clean_args: Sequence[str]
) -> cs_clean.CleanSettings:
    """Build validated ``CleanSettings`` from *mode* and routed ``--opt=value`` parts."""
    kwargs: dict[str, Any] = {"audio": mode == "video+audio"}
    for part in clean_args:
        if "=" not in part:
            continue
        flag, raw = part.split("=", 1)
        if flag == "--deinterlace":
            kwargs["deinterlace"] = raw
        elif flag == "--band-lines":
            kwargs["band_lines"] = int(raw)
        elif flag == "--chroma-shift":
            kwargs["chroma_shift"] = int(raw)
        elif flag == "--denoise":
            kwargs["denoise"] = raw
        elif flag == "--crf":
            kwargs["crf"] = int(raw)
        elif flag == "--preset":
            kwargs["preset"] = raw
    return cs_clean.CleanSettings(**kwargs)


def clean_candidates(run_dir: Path) -> list[Path]:
    """Non-symlink `clean` / `clean-N` folders under *run_dir*, newest first."""
    try:
        entries = list(run_dir.iterdir())
    except OSError:
        return []
    found: list[tuple[int, Path]] = []
    for entry in entries:
        if cs_resume.is_symlink_or_reparse(entry) or not entry.is_dir():
            continue
        if entry.name == cs_clean.CLEAN_STEM:
            found.append((1, entry))
        elif entry.name.startswith(f"{cs_clean.CLEAN_STEM}-"):
            suffix = entry.name.removeprefix(f"{cs_clean.CLEAN_STEM}-")
            if suffix.isascii() and suffix.isdigit():
                found.append((int(suffix), entry))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in found]


def source_clip_names(clips: Path) -> set[str]:
    """Names of cleanable regular `.mp4` clips currently inside *clips*."""
    try:
        entries = list(clips.iterdir())
    except OSError:
        return set()
    return {
        p.name
        for p in entries
        if not cs_resume.is_symlink_or_reparse(p) and cs_clean.skip_reason(p) is None
    }


def clean_dir_matches(
    clean_dir: Path,
    clips_name: str,
    expected_settings: object,
    source_names: set[str],
    *,
    check_settings: bool = True,
) -> bool:
    """True when *clean_dir* holds a complete `clean.json` and clips matching *source_names*."""
    try:
        raw = cd_record.read_json_bytes(clean_dir / cs_clean.RECORD_NAME)
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != cs_clean_record.SCHEMA
        or doc.get("source") != clips_name
        or (check_settings and doc.get("settings") != expected_settings)
    ):
        return False
    rows = doc.get("clips")
    if not isinstance(rows, list):
        return False
    ok_names: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "OK":
            return False
        name = row.get("file")
        if not isinstance(name, str) or name != Path(name).name:
            return False
        ok_names.add(name)
    if ok_names != source_names:
        return False
    return all(
        not cs_resume.is_symlink_or_reparse(clean_dir / name)
        and (clean_dir / name).is_file()
        for name in source_names
    )


def latest_clean_for_clips(clips: Path) -> Path | None:
    """Latest completed non-symlink clean folder beside *clips* matching its clips, or None."""
    source_names = source_clip_names(clips)
    if not source_names:
        return None
    for candidate in clean_candidates(clips.parent):
        if clean_dir_matches(
            candidate, clips.name, None, source_names, check_settings=False
        ):
            return candidate
    return None


def resolve_sort_dir(clips: Path, failed_cls: type[Exception]) -> Path:
    """Return latest matching clean dir, or raw *clips* if no clean dir exists.

    Raises *failed_cls* if one or more `clean*` folders exist beside *clips* yet
    none is complete and matching *clips* (failed, incomplete, or outdated).
    """
    clean_dir = latest_clean_for_clips(clips)
    if clean_dir is not None:
        return clean_dir
    if clean_candidates(clips.parent):
        raise failed_cls(
            f"incomplete, failed, or outdated clean folder beside {clips.name}; "
            "re-run Clean before categorizing"
        )
    return clips


def reusable_clean_dir(
    clips: Path, mode: str, clean_args: Sequence[str] = ()
) -> Path | None:
    """Latest completed clean folder beside *clips* matching *mode* and *clean_args*."""
    source_names = source_clip_names(clips)
    if not source_names:
        return None
    try:
        settings = parse_clean_settings(mode, clean_args)
    except (ValueError, UsageError):
        return None
    expected_settings = cs_clean_record.clean_doc(
        cs_clean_record.CleanRun("", clips.name, settings, (), ())
    )["settings"]
    for candidate in clean_candidates(clips.parent):
        if clean_dir_matches(candidate, clips.name, expected_settings, source_names):
            return candidate
    return None


def clean_argv(
    base: Sequence[str], clips: Path, mode: str, clean_args: Sequence[str] = ()
) -> list[str]:
    """Build argv for `camsplit clean` with audio mode and clean settings."""
    argv = [*base, "clean", "--clips-dir", str(clips)]
    argv.append("--audio" if mode == "video+audio" else "--no-audio")
    argv.extend(clean_args)
    return argv


def run_clean(
    base: Sequence[str],
    clips: Path,
    mode: str,
    clean_args: Sequence[str],
    runner: Callable[[Sequence[str], str], Any],
    failed_cls: type[Exception],
) -> Path:
    """Run `clean` on *clips* with *mode* and *clean_args*; return the cleaned folder."""
    finished = runner(clean_argv(base, clips, mode, clean_args), "clean")
    if finished.code != 0:
        reason = finished.errors[-1] if finished.errors else f"exited {finished.code}"
        raise failed_cls(f"clean: {reason}")
    for line in reversed(finished.lines):
        if line.startswith("-> "):
            return Path(line.removeprefix("-> "))
    raise failed_cls("clean: it named no clean folder")
