"""Read one input's duration, frame rate, size, and audio presence from ffprobe.

Also the one place every read of a tape or clip gets its input flags (input_args): the
demuxer whitelist FORMAT_WHITELIST, so ffmpeg or ffprobe never opens a file as a format
outside the containers camsplit accepts, and the forced `-f mp4` for a file named `.mp4`.
"""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import cs_names
import cs_proc
from cs_errors import InputError
from cs_types import ProbeFacts

# ffprobe reads only the container header and stream table, so even a long tape answers in
# seconds; a minute leaves room for a slow disk without hanging on a stuck one.
PROBE_TIMEOUT_S = 60.0
#: Memory bound for one ffprobe invocation (container header/stream metadata only;
#: measured ~19 MiB peak RSS on macOS; 1 GiB gives >50x headroom).
PROBE_MEMORY_LIMIT = 1 << 30

# The fields probe reads, and nothing more, so the JSON stays small.
_SHOW_ENTRIES = (
    "format=duration"
    ":stream=codec_type,width,height,r_frame_rate,duration"
    ":stream_disposition=attached_pic"
    ":stream_tags=rotate"
    ":stream_side_data=rotation"
)
#: The demuxers ffmpeg and ffprobe may open a tape or clip as, one per container camsplit
#: accepts (cs_evaluate.VIDEO_SUFFIXES). Given no `-f`, ffmpeg reads a file as whatever
#: format its content says, so a file holding an ffconcat script would read every file
#: it lists; `-format_whitelist` refuses any demuxer not named here ("Format not on
#: whitelist"). For ffmpeg and ffprobe, which get it through input_args, that refuses
#: concat and every image demuxer (image2, png_pipe) among them. OpenCV's FFmpeg backend
#: gets it through cs_opencv_open.opencv_whitelisted and refuses the same; OpenCV's own
#: image reader is another backend, which the whitelist never reaches, so
#: cs_opencv_open refuses any capture not opened through FFmpeg (ffmpeg_backend_only).
#: Each name was checked on ffmpeg 9 against a tiny clip written into that container,
#: and each is the name ffprobe reports for it:
#: `mov,mp4,m4a,3gp,3g2,mj2` is one demuxer, whose name is that whole string, and reads
#: .mp4, .m4v and .mov; `matroska,webm` (also one demuxer) reads .mkv; `avi` reads .avi;
#: `mpeg`, the program stream, reads .mpg and .mpeg; `mpegts` reads .ts and .mts (the
#: AVCHD camcorder stream); `dv` reads raw .dv. A forced `-f` does not lift the
#: whitelist: ffmpeg still checks the forced demuxer against it.
FORMAT_WHITELIST = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,dv"
#: The format a clip named `.mp4` is read as, whatever its content says, within the
#: whitelist: a file named `.mp4` is never read as Matroska or a program stream.
CLIP_DEMUXER = "mp4"
#: The name, in any case, that is read as CLIP_DEMUXER.
CLIP_SUFFIX = ".mp4"


def demuxer_for(path: Path) -> str | None:
    """CLIP_DEMUXER for a file named `.mp4` in any case; None for any other name."""
    return CLIP_DEMUXER if path.suffix.lower() == CLIP_SUFFIX else None


def input_args(path: Path, *, demuxer: str | None = None) -> list[str]:
    """The flags that go before `path` as an input: the whitelist, then any forced `-f`.

    The demuxer forced is `demuxer` when given, else demuxer_for's: `-f mp4` for a file
    named `.mp4`. Any other name is read by its content, but only as a demuxer on
    FORMAT_WHITELIST, so a file of any name holding an ffconcat script fails to open.
    """
    forced = demuxer if demuxer is not None else demuxer_for(path)
    return [
        "-format_whitelist", FORMAT_WHITELIST,
        *([] if forced is None else ["-f", forced]),
    ]  # fmt: skip


def probe_argv(tool: str, path: Path, *, demuxer: str | None = None) -> list[str]:
    """The ffprobe call `tool` reading `path`'s duration, streams, size and rate as JSON."""
    return [
        tool, "-v", "error", "-show_entries", _SHOW_ENTRIES, "-of", "json",
        *input_args(path, demuxer=demuxer), cs_proc.ffmpeg_file(path),
    ]  # fmt: skip


def run_probe(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run one ffprobe call under PROBE_MEMORY_LIMIT."""
    return cs_proc.run_bounded(argv, timeout, memory_limit=PROBE_MEMORY_LIMIT)


#: Runners that invoke the real ffprobe binary on PATH.
_REAL_RUNNERS: tuple[cs_proc.Runner, ...] = (cs_proc.run, run_probe)


def probe(
    path: Path,
    *,
    runner: cs_proc.Runner = run_probe,
    demuxer: str | None = None,
    ffprobe: str | None = None,
) -> ProbeFacts:
    """Return the ProbeFacts ffprobe reports for `path`; raise InputError on bad output.

    The file is opened through input_args: only as a demuxer on FORMAT_WHITELIST, and as
    `demuxer` when one is given, else as mp4 when named `.mp4`, else as its content's own
    format. The program run is `ffprobe` when given; otherwise the ffprobe executable is
    looked up on PATH only when the default runner is used, so a test passing its own
    runner needs no ffprobe installed.
    """
    if ffprobe is None:
        ffprobe = (
            cs_proc.require_tool("ffprobe") if runner in _REAL_RUNNERS else "ffprobe"
        )
    stdout = runner(probe_argv(ffprobe, path, demuxer=demuxer), PROBE_TIMEOUT_S).stdout
    try:
        return _facts_from(json.loads(stdout))
    except (ValueError, KeyError, TypeError) as exc:
        raise InputError(f"cannot read {path}: {cs_names.error_text(exc)}") from exc


def is_attached_pic(stream: dict[str, Any]) -> bool:
    """True when *stream* is an attached cover-art picture rather than video."""
    disp = stream.get("disposition")
    return isinstance(disp, dict) and disp.get("attached_pic") == 1


def _rotation_degrees(stream: dict[str, Any]) -> float:
    """Display rotation in degrees from `side_data_list` or `tags.rotate`, else 0."""
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        for item in side_data:
            if isinstance(item, dict) and "rotation" in item:
                try:
                    return float(item["rotation"])
                except (TypeError, ValueError):
                    continue
    tags = stream.get("tags")
    if isinstance(tags, dict) and "rotate" in tags:
        try:
            return float(tags["rotate"])
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _facts_from(doc: Any) -> ProbeFacts:
    """Build ProbeFacts from ffprobe's parsed JSON; a missing field raises KeyError."""
    streams = doc["streams"]
    video = next(
        (s for s in streams if s["codec_type"] == "video" and not is_attached_pic(s)),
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
    rot = _rotation_degrees(video)
    if math.isfinite(rot) and abs(round(rot)) % 180 == 90:
        width, height = height, width
    audio = [s for s in streams if s["codec_type"] == "audio"]
    return ProbeFacts(
        duration=duration,
        fps=_parse_rate(video["r_frame_rate"]),
        width=width,
        height=height,
        has_audio=bool(audio),
        audio_durations=tuple(_stream_duration(s) for s in audio),
    )


def _stream_duration(stream: dict[str, Any]) -> float | None:
    """One stream's duration in seconds, or None when ffprobe did not report a number."""
    raw = stream.get("duration")
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _parse_rate(rate: str) -> float:
    """Parse ffprobe's `num/den` frame rate; non-positive numerator/denominator raises InputError."""
    num_s, den_s = rate.split("/")
    num, den = int(num_s), int(den_s)
    if num <= 0 or den <= 0:
        raise InputError(f"bad frame rate {rate!r}")
    return num / den
