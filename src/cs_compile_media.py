"""Stream probing, compatibility checks, and ffmpeg execution for `camsplit compile`.

All media file reads go through ``cs_probe.input_args`` and ``cs_proc.ffmpeg_file``, while
in-memory generated inputs (single PNG date cards, corner RGBA overlays, concat lists, and
FFMETADATA1 chapters) are piped via ``pipe:0`` under ``bounded_run`` timeouts and memory
bounds.
"""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import cs_compile_cards
import cs_names
import cs_probe
import cs_proc
from cs_compile_poster import (
    concat_copy_argv as concat_copy_argv,
    concat_list_bytes as concat_list_bytes,
    mux_chapters_argv as mux_chapters_argv,
)
from cs_errors import InputError

#: Memory bound for one compile ffmpeg invocation (4 GiB, matching cut and clean).
COMPILE_MEMORY_LIMIT: Final = 4 << 30
#: Fixed startup slack for ffmpeg compile invocations.
ENCODE_TIMEOUT_BASE_S: Final = 120.0
#: Per-second timeout allowance for re-encoding segments.
ENCODE_TIMEOUT_PER_S: Final = 10.0
#: Standard stereo audio sample rate for normalized compilations.
TARGET_AUDIO_RATE: Final = 48000
#: Standard stereo channel count for normalized compilations.
TARGET_AUDIO_CHANNELS: Final = 2
#: Consistent MP4 video track timescale for normalized segments and date cards.
VIDEO_TRACK_TIMESCALE: Final = 30000
#: Audio fade-in / fade-out duration in seconds to prevent clip-seam clicks.
AUDIO_FADE_S: Final = 0.04
#: Fallback frame rate when a source clip reports an unusable rate.
DEFAULT_FPS_STR: Final = "30000/1001"
#: Fallback SD color space (BT.601 / NTSC).
DEFAULT_COLOR_SPACE: Final = "smpte170m"
_STREAM_ENTRIES: Final = (
    "format=duration:"
    "stream=codec_type,codec_name,profile,width,height,sample_aspect_ratio,"
    "pix_fmt,r_frame_rate,avg_frame_rate,time_base,field_order,"
    "color_space,color_primaries,color_transfer,"
    "sample_rate,channels,sample_fmt,channel_layout:"
    "stream_disposition=attached_pic:"
    "stream_tags=rotate:"
    "stream_side_data=rotation"
)

type StreamProber = Callable[[Path], StreamInfo]
type PipeRunner = Callable[[Sequence[str], bytes, float], None]


@dataclass(frozen=True)
class StreamInfo:
    """Probed video and audio stream parameters for one media file."""

    duration: float
    video_codec: str
    video_profile: str
    width: int
    height: int
    sar: str
    pix_fmt: str
    fps_str: str
    fps: float
    color_space: str
    has_audio: bool
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    rotation: int = 0
    field_order: str = ""
    time_base: str = ""
    avg_frame_rate: str = ""
    color_primaries: str = ""
    color_trc: str = ""
    audio_sample_fmt: str | None = None
    audio_channel_layout: str | None = None


@dataclass(frozen=True)
class TargetProfile:
    """Normalized video/audio stream profile shared by every segment in a compilation."""

    width: int
    height: int
    fps_str: str
    color_space: str


def _parse_fps(rate: str) -> float:
    """Parse ``num/den`` into a positive finite float, or 0.0 when unusable."""
    parts = rate.split("/")
    if len(parts) != 2:
        return 0.0
    try:
        num, den = int(parts[0]), int(parts[1])
    except ValueError:
        return 0.0
    if num <= 0 or den <= 0:
        return 0.0
    value = num / den
    return value if math.isfinite(value) else 0.0


def _clean_sar(raw: object) -> str:
    """Normalize ffprobe's ``sample_aspect_ratio`` to ``W:H`` with ``1:1`` fallback."""
    if not isinstance(raw, str) or not raw or raw in ("N/A", "0:1"):
        return "1:1"
    return raw


def _parse_sar(sar: str) -> tuple[int, int]:
    """Parse ``W:H`` into positive ints, falling back to ``(1, 1)``."""
    parts = sar.split(":")
    if len(parts) != 2:
        return (1, 1)
    try:
        num, den = int(parts[0]), int(parts[1])
    except ValueError:
        return (1, 1)
    if num <= 0 or den <= 0:
        return (1, 1)
    return (num, den)


def _clean_color(raw: object) -> str:
    """Normalize ffprobe's color/field tags (empty string when unknown)."""
    if not isinstance(raw, str) or raw in ("", "unknown", "N/A"):
        return ""
    return raw


def _opt_int(raw: object) -> int | None:
    """Convert an ffprobe numeric string or int to int, else None."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(str(raw))
    except ValueError:
        return None


def _opt_str(raw: object) -> str | None:
    """Convert a non-empty ffprobe string to str, else None."""
    if not isinstance(raw, str) or not raw or raw in ("unknown", "N/A"):
        return None
    return raw


def _parse_rotation(video: dict[str, Any]) -> int:
    """Extract normalized video rotation in degrees (0..359), preferring side data."""
    side_data = video.get("side_data_list")
    if isinstance(side_data, list):
        for entry in side_data:
            if isinstance(entry, dict) and "rotation" in entry:
                raw = entry["rotation"]
                if not isinstance(raw, bool):
                    try:
                        val = float(raw)
                        if math.isfinite(val):
                            return round(val) % 360
                    except (TypeError, ValueError, OverflowError):
                        continue
    tags = video.get("tags")
    if isinstance(tags, dict):
        rot = _opt_int(tags.get("rotate"))
        if rot is not None:
            return rot % 360
    return 0


def probe_argv(tool: str, path: Path) -> list[str]:
    """Build the whitelisted ffprobe command reading stream parameters of `path`."""
    return [
        tool, "-v", "error", "-show_entries", _STREAM_ENTRIES, "-of", "json",
        *cs_probe.input_args(path), cs_proc.ffmpeg_file(path),
    ]  # fmt: skip


def run_compile_probe(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run one compile ffprobe call under PROBE_MEMORY_LIMIT."""
    return cs_proc.run_bounded(argv, timeout, memory_limit=cs_probe.PROBE_MEMORY_LIMIT)


_REAL_RUNNERS: Final[tuple[cs_proc.Runner, ...]] = (
    cs_proc.run,
    cs_probe.run_probe,
    run_compile_probe,
)


def probe_stream(
    path: Path,
    *,
    runner: cs_proc.Runner = run_compile_probe,
    ffprobe: str | None = None,
) -> StreamInfo:
    """Probe `path` for video/audio parameters and exact duration; raise InputError on failure."""
    if ffprobe is None:
        ffprobe = (
            cs_proc.require_tool("ffprobe") if runner in _REAL_RUNNERS else "ffprobe"
        )
    stdout = runner(probe_argv(ffprobe, path), cs_probe.PROBE_TIMEOUT_S).stdout
    try:
        return _stream_from_doc(json.loads(stdout))
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise InputError(f"cannot probe {path}: {cs_names.error_text(exc)}") from exc


def _stream_from_doc(doc: Any) -> StreamInfo:
    """Build a StreamInfo from ffprobe's parsed JSON document."""
    streams = doc["streams"]
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not cs_probe.is_attached_pic(s)
        ),
        None,
    )
    if video is None:
        raise InputError("no video stream")
    duration = float(doc["format"]["duration"])
    if not math.isfinite(duration) or duration < 0:
        raise InputError(f"invalid duration: {duration}")
    width, height = int(video["width"]), int(video["height"])
    if width <= 0 or height <= 0:
        raise InputError(f"invalid video dimensions: {width}x{height}")
    fps_str = str(video.get("r_frame_rate", ""))
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return StreamInfo(
        duration=duration,
        video_codec=str(video.get("codec_name", "")),
        video_profile=str(video.get("profile", "")),
        width=width,
        height=height,
        sar=_clean_sar(video.get("sample_aspect_ratio")),
        pix_fmt=str(video.get("pix_fmt", "")),
        fps_str=fps_str,
        fps=_parse_fps(fps_str),
        color_space=_clean_color(video.get("color_space")),
        has_audio=audio is not None,
        audio_codec=None if audio is None else str(audio.get("codec_name", "")),
        audio_sample_rate=None if audio is None else _opt_int(audio.get("sample_rate")),
        audio_channels=None if audio is None else _opt_int(audio.get("channels")),
        rotation=_parse_rotation(video),
        field_order=_clean_color(video.get("field_order")),
        time_base=_clean_color(video.get("time_base")),
        avg_frame_rate=_clean_color(video.get("avg_frame_rate")),
        color_primaries=_clean_color(video.get("color_primaries")),
        color_trc=_clean_color(video.get("color_transfer")),
        audio_sample_fmt=None if audio is None else _opt_str(audio.get("sample_fmt")),
        audio_channel_layout=None
        if audio is None
        else _opt_str(audio.get("channel_layout")),
    )


def streams_compatible(infos: Sequence[StreamInfo]) -> bool:
    """True when every stream in `infos` shares identical video/audio parameters."""
    if len(infos) <= 1:
        return True
    first = _compat_key(infos[0])
    return all(_compat_key(info) == first for info in infos[1:])


def _compat_key(info: StreamInfo) -> tuple[object, ...]:
    """The stream signature that must match across clips for safe ``-c copy`` concat."""
    return (
        info.video_codec,
        info.video_profile,
        info.width,
        info.height,
        info.sar,
        info.pix_fmt,
        info.fps_str,
        info.avg_frame_rate,
        info.time_base,
        info.field_order,
        info.rotation,
        info.color_space,
        info.color_primaries,
        info.color_trc,
        info.has_audio,
        info.audio_codec,
        info.audio_sample_rate,
        info.audio_channels,
        info.audio_sample_fmt,
        info.audio_channel_layout,
    )


def _even(value: int) -> int:
    """Return a positive even dimension, rounding odd values up by 1."""
    return value + (value % 2)


def _single_profile_from(first: StreamInfo) -> TargetProfile:
    """Derive a clean square-pixel normalized target profile from one clip."""
    max_dim = cs_compile_cards.MAX_CARD_DIMENSION
    if first.width <= 0 or first.height <= 0:
        raise InputError(f"invalid video dimensions: {first.width}x{first.height}")
    if first.width > max_dim or first.height > max_dim:
        raise InputError(
            f"video dimensions exceed {max_dim}px: {first.width}x{first.height}"
        )
    sar_num, sar_den = _parse_sar(first.sar)
    if first.width * sar_num > max_dim * sar_den:
        raise InputError(
            f"SAR-scaled width exceeds {max_dim}px: {first.width}*{first.sar}"
        )
    width = _even(round(first.width * sar_num / sar_den))
    height = _even(first.height)
    if width < 2 or height < 2:
        raise InputError(f"SAR-scaled video dimensions too small: {width}x{height}")
    if first.rotation % 180 == 90:
        width, height = height, width
    fps_str = first.fps_str if 1.0 <= first.fps <= 120.0 else DEFAULT_FPS_STR
    color = "bt709" if first.color_space == "bt709" else DEFAULT_COLOR_SPACE
    return TargetProfile(width=width, height=height, fps_str=fps_str, color_space=color)


def target_profile_from(source: StreamInfo | Sequence[StreamInfo]) -> TargetProfile:
    """Derive a normalized target profile (modal with largest-area tie-break for sequences)."""
    if isinstance(source, StreamInfo):
        return _single_profile_from(source)
    if not source:
        raise InputError("cannot derive target profile from empty stream list")
    counts: dict[TargetProfile, int] = {}
    for info in source:
        prof = _single_profile_from(info)
        counts[prof] = counts.get(prof, 0) + 1
    return max(counts, key=lambda p: (counts[p], p.width * p.height))


def encode_timeout(seconds: float) -> float:
    """Bounded timeout for encoding or muxing `seconds` of media."""
    return cs_proc.cap_timeout(
        ENCODE_TIMEOUT_BASE_S + max(0.0, seconds) * ENCODE_TIMEOUT_PER_S
    )


def run_ffmpeg(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run one compile ffmpeg call under COMPILE_MEMORY_LIMIT."""
    return cs_proc.run_bounded(argv, timeout, memory_limit=COMPILE_MEMORY_LIMIT)


def run_ffmpeg_pipe(argv: Sequence[str], payload: bytes, timeout: float) -> None:
    """Run ffmpeg feeding internal generated `payload` on stdin under COMPILE_MEMORY_LIMIT.

    Only internally-generated bytes (PNG cards, RGBA overlays, concat lists, FFMETADATA1)
    are piped here; any media file input is still read via `cs_probe.input_args`.
    """
    cs_proc.run_bounded_pipe(argv, payload, timeout, memory_limit=COMPILE_MEMORY_LIMIT)


def _color_flags(color_space: str) -> list[str]:
    """Consistent container and H.264 VUI color metadata flags for `color_space`."""
    cs = "bt709" if color_space == "bt709" else DEFAULT_COLOR_SPACE
    return [
        "-colorspace", cs,
        "-color_primaries", cs,
        "-color_trc", cs,
        "-color_range", "tv",
        "-x264-params", f"colorprim={cs}:transfer={cs}:colormatrix={cs}",
    ]  # fmt: skip


def card_encode_argv(
    ffmpeg: str,
    profile: TargetProfile,
    out: Path,
    *,
    crf: int,
    preset: str,
    audio_bitrate: str,
) -> list[str]:
    """Build ffmpeg argv looping one piped PNG date-card frame with exact frames and AAC."""
    fps = _parse_fps(profile.fps_str) or _parse_fps(DEFAULT_FPS_STR)
    frames = max(1, round(fps * cs_compile_cards.CARD_DURATION_S))
    exact_dur = frames / fps
    graph = (
        "[0:v]loop=loop=-1:size=1:start=0,setsar=1,format=yuv420p[v];"
        f"anullsrc=cl=stereo:r={TARGET_AUDIO_RATE}[a]"
    )
    return [
        ffmpeg, "-v", "error", "-y",
        "-f", "png_pipe", "-framerate", profile.fps_str,
        "-i", "pipe:0",
        "-filter_complex", graph,
        "-map", "[v]", "-map", "[a]",
        "-frames:v", str(frames), "-t", f"{exact_dur:.6f}",
        "-video_track_timescale", str(VIDEO_TRACK_TIMESCALE),
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset,
        *_color_flags(profile.color_space),
        "-c:a", "aac", "-ar", str(TARGET_AUDIO_RATE),
        "-ac", str(TARGET_AUDIO_CHANNELS), "-b:a", audio_bitrate,
        "-movflags", "+faststart", cs_proc.ffmpeg_file(out),
    ]  # fmt: skip


def card_frame_payload(day: str, profile: TargetProfile) -> bytes:
    """Single PNG frame for `day`'s date card (O(1) RAM at any resolution/fps)."""
    return cs_compile_cards.render_date_card_png(day, profile.width, profile.height)


def normalize_clip_argv(
    ffmpeg: str,
    clip: Path,
    profile: TargetProfile,
    out: Path,
    *,
    has_audio: bool,
    corner_overlay: bool,
    crf: int,
    preset: str,
    audio_bitrate: str,
    duration: float | None = None,
    audio_cleaned: bool = False,
) -> list[str]:
    """Build ffmpeg argv normalizing `clip` (SAR, loudness, fades, apad) to `profile`."""
    scale = (
        "setpts=PTS-STARTPTS,"
        "scale=trunc(iw*sar/2)*2:ih,setsar=1,"
        f"scale={profile.width}:{profile.height}:"
        "force_original_aspect_ratio=decrease,"
        f"pad={profile.width}:{profile.height}:(ow-iw)/2:(oh-ih)/2,"
        f"setsar=1,fps={profile.fps_str}"
    )
    if corner_overlay:
        v_chain = (
            f"[0:v:0]{scale}[base];"
            f"[base][1:v]overlay=0:0:"
            f"enable='between(t,0,{cs_compile_cards.CORNER_DURATION_S:g})':"
            "eof_action=repeat,format=yuv420p[v]"
        )
    else:
        v_chain = f"[0:v:0]{scale},format=yuv420p[v]"

    if has_audio:
        fade_out = (
            f",afade=t=out:st={max(0.0, duration - AUDIO_FADE_S):.3f}:d={AUDIO_FADE_S:g}"
            if duration is not None and duration > 0
            else ""
        )
        norm_stage = (
            ""
            if audio_cleaned
            else "dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled,"
        )
        a_chain = (
            f"[0:a:0]aresample={TARGET_AUDIO_RATE}:async=1,asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates={TARGET_AUDIO_RATE}:channel_layouts=stereo,"
            f"{norm_stage}"
            f"afade=t=in:d={AUDIO_FADE_S:g}{fade_out},apad[a]"
        )
        dur_flags = (
            ["-t", f"{duration:.6f}"]
            if duration is not None and duration > 0
            else ["-shortest"]
        )
    else:
        a_chain = f"anullsrc=cl=stereo:r={TARGET_AUDIO_RATE}[a]"
        dur_flags = ["-shortest"]

    size = f"{profile.width}x{profile.height}"
    corner_inputs = (
        ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", size, "-r", "1", "-i", "pipe:0"]
        if corner_overlay
        else []
    )
    stdin_flag = [] if corner_overlay else ["-nostdin"]
    return [
        ffmpeg, "-v", "error", *stdin_flag, "-y",
        *cs_probe.input_args(clip), "-i", cs_proc.ffmpeg_file(clip),
        *corner_inputs,
        "-filter_complex", f"{v_chain};{a_chain}",
        "-map", "[v]", "-map", "[a]", *dur_flags,
        "-video_track_timescale", str(VIDEO_TRACK_TIMESCALE),
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset,
        *_color_flags(profile.color_space),
        "-c:a", "aac", "-ar", str(TARGET_AUDIO_RATE),
        "-ac", str(TARGET_AUDIO_CHANNELS), "-b:a", audio_bitrate,
        "-movflags", "+faststart", cs_proc.ffmpeg_file(out),
    ]  # fmt: skip
