"""Read one input's duration, frame rate, size, and audio presence from ffprobe."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cs_proc
from cs_errors import InputError
from cs_types import ProbeFacts

# ffprobe reads only the container header and stream table, so even a long tape answers in
# seconds; a minute leaves room for a slow disk without hanging on a stuck one.
PROBE_TIMEOUT_S = 60.0

# The fields probe reads, and nothing more, so the JSON stays small.
_SHOW_ENTRIES = "format=duration:stream=codec_type,width,height,r_frame_rate"


def probe(path: Path, *, runner: cs_proc.Runner = cs_proc.run) -> ProbeFacts:
    """Return the ProbeFacts ffprobe reports for `path`; raise InputError on bad output.

    The ffprobe executable is looked up on PATH only when the default runner is used, so
    a test passing its own runner needs no ffprobe installed.
    """
    tool = cs_proc.require_tool("ffprobe") if runner is cs_proc.run else "ffprobe"
    argv = [
        tool,
        "-v",
        "error",
        "-show_entries",
        _SHOW_ENTRIES,
        "-of",
        "json",
        cs_proc.ffmpeg_file(path),
    ]
    stdout = runner(argv, PROBE_TIMEOUT_S).stdout
    try:
        return _facts_from(json.loads(stdout))
    except (ValueError, KeyError, TypeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def _facts_from(doc: Any) -> ProbeFacts:
    """Build ProbeFacts from ffprobe's parsed JSON; a missing field raises KeyError."""
    streams = doc["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"), None)
    if video is None:
        raise InputError("no video stream")
    return ProbeFacts(
        duration=float(doc["format"]["duration"]),
        fps=_parse_rate(video["r_frame_rate"]),
        width=int(video["width"]),
        height=int(video["height"]),
        has_audio=any(s["codec_type"] == "audio" for s in streams),
    )


def _parse_rate(rate: str) -> float:
    """Parse ffprobe's `num/den` frame rate; a zero denominator raises InputError."""
    num, den = rate.split("/")
    if int(den) == 0:
        raise InputError(f"bad frame rate {rate!r}")
    return int(num) / int(den)
