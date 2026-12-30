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

import cs_area
import cs_compile_cards
import cs_compile_load
import cs_compile_media
import cs_compile_poster
import cs_cut
import cs_names
import cs_proc
import cs_publish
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
from cs_compile_poster import SegmentCache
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


def _write_json_atomic(target: Path, doc: dict[str, object]) -> None:
    """Publish `doc` as formatted UTF-8 JSON without overwriting an existing file."""
    cs_compile_load.refuse_symlink(target.parent)
    cs_compile_load.refuse_symlink(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(doc, indent=2) + "\n").encode("utf-8")
    try:
        cs_publish.publish_bytes(target, payload)
    except FileExistsError as exc:
        raise UsageError(f"{target} already exists; refusing to overwrite") from exc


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


def _chapter_title(clip: CompileClip, *, kind: GroupKind) -> str:
    """Format one clip's chapter title, omitting redundant day inside `by_day/`."""
    if kind == "day":
        return f"{clip.time} - {clip.summary}" if clip.time else clip.summary
    stamp = f"{clip.day} {clip.time}" if clip.time else clip.day
    return f"{stamp} - {clip.summary}"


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
    kind: GroupKind,
    settings: CompileSettings,
    cache: SegmentCache,
    *,
    ffmpeg: str,
    runner: cs_proc.Runner,
    pipe_runner: PipeRunner,
    prober: StreamProber,
) -> tuple[list[Path], list[tuple[str, float]]]:
    """Normalize every clip (and date cards) using `cache`, returning paths and durations."""
    profile: TargetProfile = cs_compile_media.target_profile_from(infos)
    segments: list[Path] = []
    chapter_entries: list[tuple[str, float]] = []
    last_day: str | None = None

    for clip, info in zip(clips, infos, strict=True):
        card_dur = 0.0
        if settings.overlay == "date-card" and clip.day != last_day:
            card_key: tuple[object, ...] = (
                "card", clip.day, profile, settings.crf, settings.preset, settings.audio_bitrate,
            )  # fmt: skip
            cached_card = cache.get(card_key)
            if cached_card is None:
                card_path = cache.next_path("card.mp4")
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
                cached_card = (card_path, prober(card_path).duration)
                cache.put(card_key, cached_card)
            card_path, card_dur = cached_card
            segments.append(card_path)
        last_day = clip.day

        use_corner = settings.overlay == "corner-date"
        overlay_spec = (settings.overlay, clip.day if use_corner else "")
        clip_key: tuple[object, ...] = (
            "clip", clip.path, profile, overlay_spec, clip.audio_cleaned,
            settings.crf, settings.preset, settings.audio_bitrate,
        )  # fmt: skip
        cached_clip = cache.get(clip_key)
        if cached_clip is None:
            norm_path = cache.next_path("clip.mp4")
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
                duration=info.duration,
                audio_cleaned=clip.audio_cleaned,
            )
            timeout = cs_compile_media.encode_timeout(info.duration)
            if use_corner:
                overlay_bytes = cs_compile_cards.render_corner_date_rgba(
                    clip.day, profile.width, profile.height
                ).tobytes()
                pipe_runner(argv, overlay_bytes, timeout)
            else:
                runner(argv, timeout)
            cached_clip = (norm_path, prober(norm_path).duration)
            cache.put(clip_key, cached_clip)
        norm_path, clip_dur = cached_clip
        segments.append(norm_path)
        chapter_entries.append((_chapter_title(clip, kind=kind), card_dur + clip_dur))

    return segments, chapter_entries


def _compile_unit(
    unit: CompileUnit,
    out_root: Path,
    settings: CompileSettings,
    cache: SegmentCache,
    *,
    ffmpeg: str,
    runner: cs_proc.Runner,
    pipe_runner: PipeRunner,
    prober: StreamProber,
    probed: dict[Path, StreamInfo] | None = None,
) -> CompileUnitResult:
    """Execute one compilation unit, staging temps on the output volume."""
    cs_compile_load.check_output_tree(out_root, unit.output)
    infos = [
        probed[c.path] if probed and c.path in probed else prober(c.path)
        for c in unit.clips
    ]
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
                    (_chapter_title(clip, kind=unit.kind), info.duration)
                    for clip, info in zip(unit.clips, infos, strict=True)
                ]
                expect_audio = infos[0].has_audio
            else:
                segments, chapter_entries = _prepare_normalized_segments(
                    unit.clips,
                    infos,
                    unit.kind,
                    settings,
                    cache,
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
            poster = cs_compile_poster.extract_poster_frame(
                ffmpeg, unit.clips[0].path, infos[0].duration, work, runner=runner
            )
            total_s = sum(d for _, d in chapter_entries)
            needs_mux = bool(chapters) or poster is not None
            concat_target = work / "concat.mp4" if needs_mux else part
            pipe_runner(
                cs_compile_media.concat_copy_argv(ffmpeg, concat_target),
                cs_compile_media.concat_list_bytes(segments),
                cs_compile_media.encode_timeout(total_s),
            )
            if needs_mux:
                mux_argv = cs_compile_media.mux_chapters_argv(
                    ffmpeg,
                    concat_target,
                    part,
                    poster=poster,
                    with_chapters=bool(chapters),
                )
                if chapters:
                    meta_bytes = cs_compile_cards.ffmetadata_text(chapters).encode(
                        "utf-8"
                    )
                    pipe_runner(
                        mux_argv, meta_bytes, cs_compile_media.encode_timeout(total_s)
                    )
                else:
                    runner(mux_argv, cs_compile_media.encode_timeout(total_s))
        final_info = _verify_output(part, expect_audio=expect_audio, prober=prober)
        try:
            cs_publish.publish_file(part, unit.output)
        except FileExistsError as exc:
            raise UsageError(
                f"{unit.output} already exists; refusing to overwrite"
            ) from exc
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
    cs_area.check_output_allowed(
        resolved_out, () if out_dir is None else [categorized_dir]
    )
    cs_compile_load.refuse_symlink_parents(resolved_out)
    units = cs_compile_load.build_units(selected, settings.groups, resolved_out)
    if not units:
        raise UsageError("no dated clips matched the requested filters")
    record_path = resolved_out / RECORD_NAME
    for target in (record_path, *(u.output for u in units)):
        if os.path.lexists(target):
            raise UsageError(f"{target} already exists; refusing to overwrite")
    ffmpeg = (
        cs_proc.require_tool("ffmpeg")
        if runner is cs_compile_media.run_ffmpeg
        and pipe_runner is cs_compile_media.run_ffmpeg_pipe
        else "ffmpeg"
    )

    probed_copy: dict[Path, StreamInfo] | None = None
    if settings.normalize == "copy":
        probed_copy = {clip.path: prober(clip.path) for clip in selected}
        for unit in units:
            if not cs_compile_media.streams_compatible([probed_copy[c.path] for c in unit.clips]):  # fmt: skip
                raise UsageError(f"{unit.kind} {unit.key}: incompatible streams for --normalize copy")  # fmt: skip

    results: list[CompileUnitResult] = []
    resolved_out.mkdir(parents=True, exist_ok=True)
    with (
        _sigterm_as_interrupt(),
        tempfile.TemporaryDirectory(
            prefix=".camsplit-compile-cache-", dir=resolved_out
        ) as cache_str,
    ):
        cache = SegmentCache(Path(cache_str))
        for unit in units:
            try:
                res = _compile_unit(
                    unit, resolved_out, settings, cache,
                    ffmpeg=ffmpeg, runner=runner, pipe_runner=pipe_runner,
                    prober=prober, probed=probed_copy,
                )  # fmt: skip
            except UsageError:
                raise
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

    cs_compile_load.check_output_tree(resolved_out, record_path)
    _write_json_atomic(
        record_path,
        cs_compile_poster.build_record_doc(
            SCHEMA_VERSION,
            tool_version,
            categorized_dir.resolve(),
            resolved_out,
            settings,
            results,
            skipped,
        ),
    )
    return CompileOutcome(
        out_dir=resolved_out,
        record_path=record_path,
        units=tuple(results),
        skipped=tuple(skipped),
    )
