"""Core compilation orchestrator for `camsplit compile`.

Coordinates loading via ``cs_compile_load``, stream probing and ffmpeg execution via
``cs_compile_media``, card/chapter generation via ``cs_compile_cards``, output-volume temp
staging, SIGTERM cleanup, symlink refusal, atomic ``mkstemp`` + ``fsync`` + ``os.replace``
publishing, continue-on-error unit execution, and ``compile.json`` recording.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import cs_compile_cards
import cs_compile_load
import cs_compile_media
import cs_cut
import cs_names
import cs_proc
from cs_compile_cards import ChapterSpec
from cs_compile_load import (
    DEFAULT_GROUP_SPEC,
    GROUP_ORDER,
    CompileClip,
    CompileUnit,
    GroupKind,
    SkippedClip,
    build_units,
    filter_clips,
    load_categorized_clips,
    parse_group_spec,
    validate_day,
    validate_month,
    validate_year,
)
from cs_compile_media import PipeRunner, StreamInfo, StreamProber, TargetProfile
from cs_errors import CamsplitError, ProcessError, UsageError

type OverlayMode = Literal["date-card", "corner-date", "none"]
type NormalizeMode = Literal["auto", "reencode", "copy"]

#: Allowed overlay modes for `--overlay`.
OVERLAY_MODES: Final[tuple[OverlayMode, ...]] = ("date-card", "corner-date", "none")
#: Allowed stream normalization modes for `--normalize`.
NORMALIZE_MODES: Final[tuple[NormalizeMode, ...]] = ("auto", "reencode", "copy")
#: Default output subfolder name inside `<categorized-dir>`.
DEFAULT_OUT_FOLDER: Final = "compilations"
#: Record filename written at `<out-dir>/compile.json`.
RECORD_NAME: Final = "compile.json"
#: Record schema version.
SCHEMA_VERSION: Final = 1

__all__ = [
    "CompileClip",
    "CompileOutcome",
    "CompileSettings",
    "CompileUnit",
    "CompileUnitResult",
    "DEFAULT_GROUP_SPEC",
    "DEFAULT_OUT_FOLDER",
    "GROUP_ORDER",
    "GroupKind",
    "NORMALIZE_MODES",
    "NormalizeMode",
    "OVERLAY_MODES",
    "OverlayMode",
    "RECORD_NAME",
    "SCHEMA_VERSION",
    "SkippedClip",
    "build_units",
    "compile_categorized",
    "filter_clips",
    "load_categorized_clips",
    "parse_group_spec",
    "validate_day",
    "validate_month",
    "validate_year",
]


@dataclass(frozen=True)
class CompileSettings:
    """All compilation choices from the CLI or caller."""

    groups: tuple[GroupKind, ...] = ("day", "year")
    years: tuple[str, ...] = ()
    months: tuple[str, ...] = ()
    days: tuple[str, ...] = ()
    overlay: OverlayMode = "date-card"
    chapters: bool = True
    normalize: NormalizeMode = "auto"
    crf: int = cs_cut.DEFAULT_CRF
    preset: str = "medium"
    audio_bitrate: str = "192k"


@dataclass(frozen=True)
class CompileUnitResult:
    """Outcome of compiling one unit."""

    kind: GroupKind
    key: str
    output: Path
    ok: bool
    reason: str | None
    mode_used: Literal["copy", "reencode"]
    duration_s: float | None
    clips: tuple[str, ...]
    chapters: tuple[ChapterSpec, ...]


@dataclass(frozen=True)
class CompileOutcome:
    """Full compile run outcome: output folder, record path, unit results, and skips."""

    out_dir: Path
    record_path: Path
    units: tuple[CompileUnitResult, ...]
    skipped: tuple[SkippedClip, ...]


type Report = Callable[[CompileUnitResult], None]


def _fsync_file(path: Path) -> None:
    """Flush `path`'s data to disk before atomic rename."""
    # Opened for writing: fsync on a read-only descriptor fails on some platforms.
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _write_json_atomic(target: Path, doc: dict[str, object]) -> None:
    """Write `doc` as formatted UTF-8 JSON via unique `mkstemp` + `fsync` + `os.replace`."""
    cs_compile_load.refuse_symlink(target.parent)
    cs_compile_load.refuse_symlink(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    tmp = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(doc, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def _sigterm_as_interrupt() -> Iterator[None]:
    """Translate SIGTERM into KeyboardInterrupt for cleanup, restoring the prior handler."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def _raise_interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt("terminated by SIGTERM")

    previous = signal.signal(signal.SIGTERM, _raise_interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _chapter_title(clip: CompileClip) -> str:
    """Format one clip's chapter title."""
    return f"{clip.day} — {clip.summary}"


def _verify_output(
    part: Path, *, expect_audio: bool, prober: StreamProber
) -> StreamInfo:
    """Confirm encoded `.part.mp4` has positive duration and expected audio."""
    info = prober(part)
    if info.duration <= 0:
        raise ProcessError(f"compiled output {part.name} has zero duration")
    if expect_audio and not info.has_audio:
        raise ProcessError(f"compiled output {part.name} is missing its audio stream")
    return info


def _prepare_normalized_segments(
    clips: Sequence[CompileClip],
    infos: Sequence[StreamInfo],
    settings: CompileSettings,
    work: Path,
    *,
    ffmpeg: str,
    runner: cs_proc.Runner,
    pipe_runner: PipeRunner,
    prober: StreamProber,
) -> tuple[list[Path], list[tuple[str, float]]]:
    """Normalize every clip (and any date cards) into `work`, returning paths and durations."""
    profile: TargetProfile = cs_compile_media.target_profile_from(infos[0])
    segments: list[Path] = []
    chapter_entries: list[tuple[str, float]] = []
    last_day: str | None = None
    seg_idx = 0

    for clip, info in zip(clips, infos, strict=True):
        card_dur = 0.0
        if settings.overlay == "date-card" and clip.day != last_day:
            card_path = work / f"seg_{seg_idx:04d}_card.mp4"
            seg_idx += 1
            pipe_runner(
                cs_compile_media.card_encode_argv(
                    ffmpeg,
                    profile,
                    card_path,
                    crf=settings.crf,
                    preset=settings.preset,
                    audio_bitrate=settings.audio_bitrate,
                ),
                cs_compile_media.card_frame_payload(clip.day, profile),
                cs_compile_media.encode_timeout(cs_compile_cards.CARD_DURATION_S),
            )
            card_dur = prober(card_path).duration
            segments.append(card_path)
        last_day = clip.day

        norm_path = work / f"seg_{seg_idx:04d}_clip.mp4"
        seg_idx += 1
        use_corner = settings.overlay == "corner-date"
        argv = cs_compile_media.normalize_clip_argv(
            ffmpeg,
            clip.path,
            profile,
            norm_path,
            has_audio=info.has_audio,
            corner_overlay=use_corner,
            crf=settings.crf,
            preset=settings.preset,
            audio_bitrate=settings.audio_bitrate,
        )
        timeout = cs_compile_media.encode_timeout(info.duration)
        if use_corner:
            overlay_bytes = cs_compile_cards.render_corner_date_rgba(
                clip.day, profile.width, profile.height
            ).tobytes()
            pipe_runner(argv, overlay_bytes, timeout)
        else:
            runner(argv, timeout)
        clip_dur = prober(norm_path).duration
        segments.append(norm_path)
        chapter_entries.append((_chapter_title(clip), card_dur + clip_dur))

    return segments, chapter_entries


def _compile_unit(
    unit: CompileUnit,
    out_root: Path,
    settings: CompileSettings,
    *,
    ffmpeg: str,
    runner: cs_proc.Runner,
    pipe_runner: PipeRunner,
    prober: StreamProber,
) -> CompileUnitResult:
    """Execute one compilation unit, staging temps on the output volume."""
    cs_compile_load.check_output_tree(out_root, unit.output)
    infos = [prober(clip.path) for clip in unit.clips]
    compatible = cs_compile_media.streams_compatible(infos)
    if settings.normalize == "copy":
        if not compatible:
            raise UsageError(
                f"{unit.kind} {unit.key}: incompatible streams for --normalize copy"
            )
        use_copy = True
    elif settings.normalize == "auto":
        use_copy = settings.overlay == "none" and compatible
    else:
        use_copy = False

    mode_used: Literal["copy", "reencode"] = "copy" if use_copy else "reencode"
    unit.output.parent.mkdir(parents=True, exist_ok=True)
    fd, part_str = tempfile.mkstemp(
        prefix=f".{unit.output.stem}.", suffix=".part.mp4", dir=unit.output.parent
    )
    os.close(fd)
    part = Path(part_str)
    try:
        with tempfile.TemporaryDirectory(
            prefix=".camsplit-compile-", dir=unit.output.parent
        ) as work_str:
            work = Path(work_str)
            if use_copy:
                segments = [clip.path for clip in unit.clips]
                chapter_entries = [
                    (_chapter_title(clip), info.duration)
                    for clip, info in zip(unit.clips, infos, strict=True)
                ]
                expect_audio = infos[0].has_audio
            else:
                segments, chapter_entries = _prepare_normalized_segments(
                    unit.clips,
                    infos,
                    settings,
                    work,
                    ffmpeg=ffmpeg,
                    runner=runner,
                    pipe_runner=pipe_runner,
                    prober=prober,
                )
                expect_audio = True

            chapters = (
                cs_compile_cards.build_chapters(chapter_entries)
                if settings.chapters
                else ()
            )
            total_s = sum(d for _, d in chapter_entries)
            concat_target = work / "concat.mp4" if chapters else part
            pipe_runner(
                cs_compile_media.concat_copy_argv(ffmpeg, concat_target),
                cs_compile_media.concat_list_bytes(segments),
                cs_compile_media.encode_timeout(total_s),
            )
            if chapters:
                meta_bytes = cs_compile_cards.ffmetadata_text(chapters).encode("utf-8")
                pipe_runner(
                    cs_compile_media.mux_chapters_argv(ffmpeg, concat_target, part),
                    meta_bytes,
                    cs_compile_media.encode_timeout(total_s),
                )
        final_info = _verify_output(part, expect_audio=expect_audio, prober=prober)
        _fsync_file(part)
        os.replace(part, unit.output)
    except BaseException:
        part.unlink(missing_ok=True)
        raise

    return CompileUnitResult(
        kind=unit.kind,
        key=unit.key,
        output=unit.output,
        ok=True,
        reason=None,
        mode_used=mode_used,
        duration_s=final_info.duration,
        clips=tuple(c.relpath for c in unit.clips),
        chapters=chapters,
    )


def _record_doc(
    tool_version: str,
    categorized_dir: Path,
    settings: CompileSettings,
    units: Sequence[CompileUnitResult],
    skipped: Sequence[SkippedClip],
) -> dict[str, object]:
    """Build the JSON-serializable `compile.json` record."""
    passed = sum(u.ok for u in units)
    skipped_undated = sum(1 for s in skipped if s.reason == "undated")
    return {
        "schema": SCHEMA_VERSION,
        "tool_version": tool_version,
        "categorized_dir": str(categorized_dir),
        "settings": {
            "groups": list(settings.groups),
            "years": list(settings.years),
            "months": list(settings.months),
            "days": list(settings.days),
            "overlay": settings.overlay,
            "chapters": settings.chapters,
            "normalize": settings.normalize,
            "crf": settings.crf,
            "preset": settings.preset,
            "audio_bitrate": settings.audio_bitrate,
        },
        "skipped_undated": skipped_undated,
        "skipped": [{"label": s.label, "reason": s.reason} for s in skipped],
        "units": [
            {
                "kind": u.kind,
                "key": u.key,
                "output": str(u.output),
                "ok": u.ok,
                "reason": u.reason,
                "mode_used": u.mode_used,
                "duration_s": u.duration_s,
                "clips": list(u.clips),
                "chapters": [
                    {
                        "start_ms": ch.start_ms,
                        "end_ms": ch.end_ms,
                        "title": ch.title,
                    }
                    for ch in u.chapters
                ],
            }
            for u in units
        ],
        "passed": passed,
        "failed": len(units) - passed,
    }


def _ignore(_result: CompileUnitResult) -> None:
    """Default no-op unit reporter."""


def compile_categorized(
    categorized_dir: Path,
    settings: CompileSettings,
    *,
    out_dir: Path | None = None,
    tool_version: str,
    runner: cs_proc.Runner = cs_compile_media.run_ffmpeg,
    pipe_runner: PipeRunner = cs_compile_media.run_ffmpeg_pipe,
    prober: StreamProber = cs_compile_media.probe_stream,
    report: Report = _ignore,
) -> CompileOutcome:
    """Compile dated clips in `categorized_dir` into day/month/year MP4s and compile.json."""
    if settings.normalize == "copy" and settings.overlay != "none":
        raise UsageError(
            "--normalize copy cannot be used with --overlay; "
            "pass --overlay none or use --normalize auto/reencode"
        )
    all_clips, skipped = cs_compile_load.load_categorized_clips(categorized_dir)
    selected = cs_compile_load.filter_clips(
        all_clips,
        years=settings.years,
        months=settings.months,
        days=settings.days,
    )
    resolved_out = (
        (categorized_dir.resolve() / DEFAULT_OUT_FOLDER)
        if out_dir is None
        else Path(os.path.abspath(out_dir))
    )
    cs_compile_load.refuse_symlink(resolved_out)
    units = cs_compile_load.build_units(selected, settings.groups, resolved_out)
    ffmpeg = (
        cs_proc.require_tool("ffmpeg")
        if runner is cs_compile_media.run_ffmpeg
        and pipe_runner is cs_compile_media.run_ffmpeg_pipe
        else "ffmpeg"
    )

    results: list[CompileUnitResult] = []
    with _sigterm_as_interrupt():
        for unit in units:
            try:
                res = _compile_unit(
                    unit,
                    resolved_out,
                    settings,
                    ffmpeg=ffmpeg,
                    runner=runner,
                    pipe_runner=pipe_runner,
                    prober=prober,
                )
            except (CamsplitError, OSError) as exc:
                res = CompileUnitResult(
                    kind=unit.kind,
                    key=unit.key,
                    output=unit.output,
                    ok=False,
                    reason=cs_names.error_text(exc),
                    mode_used="copy" if settings.normalize == "copy" else "reencode",
                    duration_s=None,
                    clips=tuple(c.relpath for c in unit.clips),
                    chapters=(),
                )
            results.append(res)
            report(res)

    record_path = resolved_out / RECORD_NAME
    cs_compile_load.check_output_tree(resolved_out, record_path)
    _write_json_atomic(
        record_path,
        _record_doc(
            tool_version, categorized_dir.resolve(), settings, results, skipped
        ),
    )
    return CompileOutcome(
        out_dir=resolved_out,
        record_path=record_path,
        units=tuple(results),
        skipped=tuple(skipped),
    )
