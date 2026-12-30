"""The low-resolution feature stream: one FrameFeatures per sampled frame of a tape.

ffmpeg decodes the tape to small raw planes, and each sampled frame becomes one
FrameFeatures (brightness, color, noise, and motion). These features are what the junk
classifier reads to tell snow, blue, and black field junk from picture. The tape is
opened through cs_probe.input_args, so only as a container camsplit accepts. The entry
point assumes ffmpeg is on PATH.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import numpy as np

import cs_probe
import cs_proc
from cs_errors import UsageError
from cs_types import FrameFeatures

#: Frames sampled per second of tape for the junk features.
SAMPLE_FPS = 10.0
#: The feature frame size: small enough to stream a long tape fast, big enough for snow.
FEATURE_W, FEATURE_H = 96, 64

PixFmt = Literal["yuv444p", "gray"]
# Planes per frame for each pixel format iter_planes accepts.
_PLANES: dict[str, int] = {"yuv444p": 3, "gray": 1}

# A stream gets at least two minutes, or twice the tape's length when that is longer:
# decoding at feature size runs far faster than real time, so this only stops a hang.
MIN_STREAM_TIMEOUT_S = 120.0
STREAM_TIMEOUT_PER_SECOND = 2.0


def frame_argv(
    ffmpeg: str,
    path: Path,
    *,
    fps: float,
    width: int,
    height: int,
    pix_fmt: str,
    scale_flags: str,
    crop: tuple[int, int, int, int] | None = None,
) -> list[str]:
    """The ffmpeg argv that samples `path` at `fps`, optionally crops, and scales to raw.

    `crop` is (width, height, x, y) in source pixels, applied before the scale.
    """
    # round=up: slot k holds the latest source frame at or before k / fps.
    # The default round=near can fill it with a frame up to half a slot later, so a
    # reading would show content from after its own t.
    steps = [f"fps={fps}:round=up"]
    if crop is not None:
        steps.append("crop={}:{}:{}:{}".format(*crop))
    steps += [f"scale={width}:{height}:flags={scale_flags}", f"format={pix_fmt}"]
    # -an: only the picture is wanted, so ffmpeg never decodes the audio track.
    return [
        ffmpeg, "-v", "error", *cs_probe.input_args(path), "-i", cs_proc.ffmpeg_file(path),
        "-an", "-vf", ",".join(steps),
        "-f", "rawvideo", "-pix_fmt", pix_fmt, "pipe:1",
    ]  # fmt: skip


def iter_planes(
    path: Path,
    *,
    fps: float,
    width: int,
    height: int,
    pix_fmt: PixFmt,
    scale_flags: str = "neighbor",
    crop: tuple[int, int, int, int] | None = None,
    timeout: float,
) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (t, planes) for each sampled frame of `path`, with t = index / fps.

    For yuv444p the array is (3, height, width), for gray (height, width). Neighbor
    scaling is the default on purpose: area scaling averages snow away, point sampling
    keeps its pixel-to-pixel noise.
    """
    planes = _PLANES.get(pix_fmt)
    if planes is None:
        raise UsageError(
            f"pixel format must be one of {sorted(_PLANES)}, not {pix_fmt}"
        )
    shape = (planes, height, width) if planes > 1 else (height, width)
    argv = frame_argv(
        cs_proc.require_tool("ffmpeg"), path, fps=fps, width=width, height=height,
        pix_fmt=pix_fmt, scale_flags=scale_flags, crop=crop,
    )  # fmt: skip
    frame_bytes = planes * width * height
    for index, chunk in enumerate(cs_proc.stream_raw(argv, frame_bytes, timeout)):
        yield index / fps, np.frombuffer(chunk, dtype=np.uint8).reshape(shape)


def features_of(
    y: np.ndarray,
    u: np.ndarray,
    v: np.ndarray,
    previous_y: np.ndarray | None,
    t: float,
) -> FrameFeatures:
    """Measure one frame's planes; `previous_y` is the last sample's Y, None for the first.

    `noise` is the mean horizontal neighbor difference (high for snow, low for picture);
    `v_noise` is the mean vertical neighbor difference and `row_jump` the mean absolute
    difference between adjacent row luma means (both high for VHS horizontal-streak static);
    `motion` the mean absolute difference from the previous sample's Y. With
    `previous_y` None (the first sample), `motion` is 0.0, meaning "no previous sample":
    it cannot be told from a static frame, so consumers should not read it as evidence.
    """
    # float32 before any subtraction: uint8 arithmetic would wrap a negative difference.
    yf = y.astype(np.float32)
    noise = float(np.mean(np.abs(np.diff(yf, axis=1))))
    v_noise = float(np.mean(np.abs(np.diff(yf, axis=0))))
    row_jump = float(np.mean(np.abs(np.diff(np.mean(yf, axis=1)))))
    motion = 0.0
    if previous_y is not None:
        motion = float(np.mean(np.abs(yf - previous_y.astype(np.float32))))
    return FrameFeatures(
        t=t,
        y_mean=float(np.mean(yf)),
        y_std=float(np.std(yf)),
        u_mean=float(np.mean(u, dtype=np.float32)),
        v_mean=float(np.mean(v, dtype=np.float32)),
        noise=noise,
        motion=motion,
        v_noise=v_noise,
        row_jump=row_jump,
    )


def stream_features(path: Path, duration: float) -> Iterator[FrameFeatures]:
    """Yield the FrameFeatures of `path` at SAMPLE_FPS; `duration` is its length in seconds.

    ffmpeg is resolved on PATH by iter_planes, which raises MissingToolError naming it.
    """
    timeout = cs_proc.cap_timeout(
        max(MIN_STREAM_TIMEOUT_S, duration * STREAM_TIMEOUT_PER_SECOND)
    )
    previous_y: np.ndarray | None = None
    for t, yuv in iter_planes(
        path, fps=SAMPLE_FPS, width=FEATURE_W, height=FEATURE_H,
        pix_fmt="yuv444p", timeout=timeout,
    ):  # fmt: skip
        y, u, v = yuv
        yield features_of(y, u, v, previous_y, t)
        previous_y = y
