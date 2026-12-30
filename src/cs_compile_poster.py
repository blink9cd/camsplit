"""Poster-frame extraction, segment caching, mux argv builders, and record formatting.

Companion helpers for ``cs_compile`` and ``cs_compile_media``:
- Samples candidate frames in the first quarter of a compilation's opening clip via
  whitelisted ``ffmpeg`` calls and picks the sharpest well-lit JPEG for MP4 ``attached_pic``
  cover art.
- Provides ``SegmentCache`` for sharing normalized clips and date cards across day/month/year
  units in a single compile run.
- Builds ffmpeg concat-copy and chapter/poster mux argv lists and formats ``compile.json``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import cv2

import cs_probe
import cs_proc
from cs_errors import CamsplitError, UsageError

if TYPE_CHECKING:  # pragma: no cover - typing-only imports
    from cs_compile import CompileSettings, CompileUnitResult
    from cs_compile_load import SkippedClip

#: Fractions of the first clip's duration sampled for poster-frame candidates.
POSTER_FRACTIONS: Final[tuple[float, ...]] = (0.05, 0.15, 0.25)
#: Luma bounds below/above which a candidate frame is penalized as dark or blown out.
_MIN_GOOD_LUMA: Final = 20.0
_MAX_GOOD_LUMA: Final = 240.0
_BAD_LUMA_WEIGHT: Final = 0.1
#: Timeout for extracting a single JPEG poster candidate frame.
_POSTER_TIMEOUT_S: Final = 30.0
_CONTROL_CHARS: Final = ("\n", "\r", "\x00")

type PosterExtractor = Callable[
    [str, Path, float, Path, cs_proc.Runner],
    Path | None,
]


class SegmentCache:
    """Run-scoped cache of normalized clips and date cards shared across group units."""

    def __init__(self, cache_dir: Path) -> None:
        """Initialize an empty cache backed by `cache_dir`."""
        self._dir = cache_dir
        self._items: dict[tuple[object, ...], tuple[Path, float]] = {}
        self._seq = 0

    def next_path(self, suffix: str) -> Path:
        """Allocate a unique filename inside the run-scoped cache directory."""
        path = self._dir / f"cache_{self._seq:04d}_{suffix}"
        self._seq += 1
        return path

    def get(self, key: tuple[object, ...]) -> tuple[Path, float] | None:
        """Return cached ``(path, duration)`` for `key`, or None."""
        return self._items.get(key)

    def put(self, key: tuple[object, ...], value: tuple[Path, float]) -> None:
        """Store ``(path, duration)`` under `key`."""
        self._items[key] = value


def poster_timestamps(duration_s: float) -> tuple[float, ...]:
    """Return candidate seek timestamps within the first 25% of a clip."""
    if duration_s <= 0:
        return (0.0,)
    return tuple(round(duration_s * frac, 3) for frac in POSTER_FRACTIONS)


def poster_sample_argv(
    ffmpeg: str, clip: Path, timestamp_s: float, out_jpg: Path
) -> list[str]:
    """Build whitelisted ffmpeg argv extracting one JPEG frame at `timestamp_s`."""
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y",
        "-ss", f"{timestamp_s:.3f}",
        *cs_probe.input_args(clip), "-i", cs_proc.ffmpeg_file(clip),
        "-map", "0:v:0", "-frames:v", "1", "-q:v", "2",
        cs_proc.ffmpeg_file(out_jpg),
    ]  # fmt: skip


def score_poster_image(path: Path) -> float | None:
    """Score a JPEG frame by sharpness weighted by usable luma; None if unreadable."""
    if not path.is_file():
        return None
    gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.size == 0:
        return None
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    luma = float(gray.mean())
    weight = 1.0 if _MIN_GOOD_LUMA <= luma <= _MAX_GOOD_LUMA else _BAD_LUMA_WEIGHT
    return sharpness * weight


def extract_poster_frame(
    ffmpeg: str,
    clip: Path,
    duration_s: float,
    work: Path,
    *,
    runner: cs_proc.Runner,
) -> Path | None:
    """Extract candidate poster frames into `work` and return the sharpest JPEG path."""
    best_path: Path | None = None
    best_score = -1.0
    for idx, ts in enumerate(poster_timestamps(duration_s)):
        candidate = work / f"poster_{idx}.jpg"
        try:
            runner(
                poster_sample_argv(ffmpeg, clip, ts, candidate),
                _POSTER_TIMEOUT_S,
            )
        except (CamsplitError, OSError):
            continue
        score = score_poster_image(candidate)
        if score is not None and score > best_score:
            best_score = score
            best_path = candidate
    return best_path


def concat_list_bytes(segments: Sequence[Path]) -> bytes:
    """Build an ffmpeg concat demuxer script referencing each local segment via ``file:``."""
    lines: list[str] = []
    for seg in segments:
        raw = str(seg)
        if any(ch in raw for ch in _CONTROL_CHARS):
            raise UsageError(
                f"concat segment path contains control characters: {raw!r}"
            )
        escaped = raw.replace("'", "'\\''")
        lines.append(f"file 'file:{escaped}'\n")
    return "".join(lines).encode("utf-8")


def concat_copy_argv(ffmpeg: str, out: Path) -> list[str]:
    """Build ffmpeg argv stream-copy concatenating segments listed on ``pipe:0``."""
    return [
        ffmpeg, "-v", "error", "-y",
        "-f", "concat", "-safe", "0", "-protocol_whitelist", "file,pipe",
        "-i", "pipe:0",
        "-c", "copy", "-movflags", "+faststart", cs_proc.ffmpeg_file(out),
    ]  # fmt: skip


def mux_chapters_argv(
    ffmpeg: str,
    source_mp4: Path,
    out: Path,
    *,
    poster: Path | None = None,
    with_chapters: bool = True,
) -> list[str]:
    """Build ffmpeg argv remuxing `source_mp4` with optional poster cover art and chapters."""
    stdin_flag = [] if with_chapters else ["-nostdin"]
    argv: list[str] = [
        ffmpeg, "-v", "error", *stdin_flag, "-y",
        *cs_probe.input_args(source_mp4), "-i", cs_proc.ffmpeg_file(source_mp4),
    ]  # fmt: skip
    if poster is not None:
        argv += [
            "-format_whitelist",
            "image2",
            "-f",
            "image2",
            "-i",
            cs_proc.ffmpeg_file(poster),
        ]
    if with_chapters:
        argv += ["-f", "ffmetadata", "-i", "pipe:0"]
    if poster is not None:
        argv += [
            "-map", "0:v:0", "-map", "0:a?", "-map", "1:v:0",
            "-map_metadata", "0",
        ]  # fmt: skip
        if with_chapters:
            argv += ["-map_chapters", "2"]
        argv += [
            "-c:v:0", "copy", "-c:a", "copy",
            "-c:v:1", "mjpeg", "-disposition:v:1", "attached_pic",
        ]  # fmt: skip
    else:
        argv += ["-map", "0", "-map_metadata", "0"]
        if with_chapters:
            argv += ["-map_chapters", "1"]
        argv += ["-c", "copy"]
    argv += ["-movflags", "+faststart", cs_proc.ffmpeg_file(out)]
    return argv


def build_record_doc(
    schema_version: int,
    tool_version: str,
    categorized_dir: Path,
    out_dir: Path,
    settings: CompileSettings,
    units: Sequence[CompileUnitResult],
    skipped: Sequence[SkippedClip],
) -> dict[str, object]:
    """Build the JSON-serializable `compile.json` record with portable relative outputs."""
    passed = sum(u.ok for u in units)
    skipped_undated = sum(1 for s in skipped if s.reason == "undated")
    return {
        "schema": schema_version,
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
                "output": u.output.relative_to(out_dir).as_posix(),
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
