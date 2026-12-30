"""Representative poster frame selection and MP4 `attached_pic` cover-art muxing.

After `clean` encodes a clip into its part file, `attach_poster` samples candidate
frames in the first 25% of the clip, picks the sharpest well-lit non-flat frame (via
Laplacian variance weighted by luma and contrast), and remuxes it into the MP4 as an
MJPEG `attached_pic` stream using an atomic temporary file. Any failure falls back
gracefully without harming the cleaned clip.
"""

from __future__ import annotations

import math
import os
import tempfile
from pathlib import Path

import cv2
import numpy as np

import cs_clean
import cs_probe
import cs_proc
from cs_errors import ProcessError

#: Minimum and maximum timestamps (seconds) sampled for longer clips.
POSTER_MIN_S = 0.5
POSTER_MAX_S = 8.0
#: Clips shorter than this threshold sample a single frame at their midpoint.
SHORT_CLIP_S = 2.5
#: Fraction of clip duration forming the candidate search window.
WINDOW_FRACTION = 0.25
#: Sample positions within the search window (corresponds to 5%, 12.5%, 20% of duration
#: before the POSTER_MAX_S cap takes effect).
SAMPLE_FRACTIONS: tuple[float, ...] = (0.2, 0.5, 0.8)
#: Per-call ffmpeg timeout (seconds) for extracting or muxing a single poster frame.
POSTER_TIMEOUT_S = 30.0
#: Mean-luma trapezoid thresholds: full weight in [LUMA_LOW, LUMA_HIGH], ramping down
#: to LUMA_MIN_WEIGHT at LUMA_FLOOR / LUMA_CEIL.
LUMA_FLOOR = 15.0
LUMA_LOW = 40.0
LUMA_HIGH = 215.0
LUMA_CEIL = 240.0
LUMA_MIN_WEIGHT = 0.05
#: Grayscale standard deviation at which contrast reaches full weight (1.0).
CONTRAST_FULL_STD = 24.0


def poster_timestamps(duration: float) -> tuple[float, ...]:
    """Return candidate timestamps (seconds) in the first 25% of a clip.

    Returns an empty tuple for non-positive or non-finite durations, the midpoint for
    clips shorter than SHORT_CLIP_S, and up to three distinct timestamps clamped to
    [POSTER_MIN_S, POSTER_MAX_S] for longer clips.
    """
    if not math.isfinite(duration) or duration <= 0.0:
        return ()
    if duration < SHORT_CLIP_S:
        return (round(duration * 0.5, 3),)
    window = min(duration * WINDOW_FRACTION, POSTER_MAX_S)
    raw = (
        round(min(POSTER_MAX_S, max(POSTER_MIN_S, window * frac)), 3)
        for frac in SAMPLE_FRACTIONS
    )
    return tuple(dict.fromkeys(raw))


def luma_weight(mean_luma: float) -> float:
    """Weight a frame's mean brightness in [LUMA_MIN_WEIGHT, 1.0].

    Well-lit frames in [LUMA_LOW, LUMA_HIGH] score 1.0; very dark or blown-out frames
    ramp down smoothly toward LUMA_MIN_WEIGHT.
    """
    if LUMA_LOW <= mean_luma <= LUMA_HIGH:
        return 1.0
    if mean_luma < LUMA_LOW:
        ratio = max(0.0, (mean_luma - LUMA_FLOOR) / (LUMA_LOW - LUMA_FLOOR))
    else:
        ratio = max(0.0, (LUMA_CEIL - mean_luma) / (LUMA_CEIL - LUMA_HIGH))
    return LUMA_MIN_WEIGHT + (1.0 - LUMA_MIN_WEIGHT) * ratio


def score_frame(frame: np.ndarray) -> float:
    """Score a decoded BGR or grayscale frame for sharpness, lighting, and contrast.

    Returns 0.0 for empty or flat solid-color frames (pure black, blue, or white).
    """
    if frame.size == 0:
        return 0.0
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    contrast = min(1.0, float(gray.std()) / CONTRAST_FULL_STD)
    if contrast == 0.0:
        return 0.0
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return (lap_var + 1.0) * luma_weight(float(gray.mean())) * contrast


def extract_frame_argv(
    ffmpeg: str, clip: Path, timestamp: float, out_jpg: Path
) -> list[str]:
    """Build ffmpeg argv to extract one JPEG frame from `clip`'s first video stream."""
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y",
        "-ss", f"{timestamp:.3f}",
        *cs_probe.input_args(clip, demuxer=cs_clean.CLIP_DEMUXER),
        "-i", cs_proc.ffmpeg_file(clip),
        "-map", "0:v:0", "-frames:v", "1", "-q:v", "2",
        cs_proc.ffmpeg_file(out_jpg),
    ]  # fmt: skip


def mux_poster_argv(
    ffmpeg: str, clip: Path, poster_jpg: Path, out_mp4: Path
) -> list[str]:
    """Build ffmpeg argv to mux `poster_jpg` as an `attached_pic` stream into `out_mp4`."""
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y",
        *cs_probe.input_args(clip, demuxer=cs_clean.CLIP_DEMUXER),
        "-i", cs_proc.ffmpeg_file(clip),
        "-f", "image2", "-i", cs_proc.ffmpeg_file(poster_jpg),
        "-map", "0:v:0", "-map", "0:a?", "-map", "1:v:0",
        "-c:v:0", "copy", "-c:a", "copy", "-c:v:1", "mjpeg",
        "-disposition:v:1", "attached_pic",
        "-movflags", "+faststart",
        cs_proc.ffmpeg_file(out_mp4),
    ]  # fmt: skip


def pick_best_poster(
    ffmpeg: str,
    clip: Path,
    duration: float,
    scratch: Path,
    *,
    runner: cs_proc.Runner,
) -> Path | None:
    """Extract candidate frames into `scratch` and return the highest-scoring JPEG path."""
    timestamps = poster_timestamps(duration)
    best_path: Path | None = None
    best_score = -1.0
    for index, ts in enumerate(timestamps):
        jpg = scratch / f"poster_{index}.jpg"
        try:
            runner(extract_frame_argv(ffmpeg, clip, ts, jpg), POSTER_TIMEOUT_S)
        except (ProcessError, OSError):
            continue
        if not jpg.is_file():
            continue
        frame = cv2.imread(str(jpg))
        if frame is None:
            continue
        score = score_frame(frame)
        if score > best_score:
            best_score = score
            best_path = jpg
    return best_path


def attach_poster(
    ffmpeg: str,
    clip: Path,
    duration: float,
    *,
    runner: cs_proc.Runner,
) -> bool:
    """Attach a representative poster frame to `clip` via an atomic temporary file.

    Returns True when `clip` was replaced with the tagged MP4, or False on any
    extraction/muxing failure (leaving `clip` intact).
    """
    with tempfile.TemporaryDirectory(dir=clip.parent, prefix=".poster-") as tmp:
        scratch = Path(tmp)
        best = pick_best_poster(ffmpeg, clip, duration, scratch, runner=runner)
        if best is None:
            return False
        staged = scratch / clip.name
        try:
            runner(mux_poster_argv(ffmpeg, clip, best, staged), POSTER_TIMEOUT_S)
            if not staged.is_file() or staged.stat().st_size == 0:
                return False
            with staged.open("r+b") as handle:
                os.fsync(handle.fileno())
            os.replace(staged, clip)
        except (ProcessError, OSError):
            return False
        return True
