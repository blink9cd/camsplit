"""Synthetic test tapes with exact ground truth, so every live test knows the right answer.

A tape is a recipe: a sequence of `Segment`s, each a run of recorded video (`rec`, with a
camcorder date stamp burned in) or field junk between recordings (`snow`, `blue`,
`black`). `write_tape` renders the recipe through ffmpeg and writes the truth beside it;
`truth_of` derives that truth from the recipe alone, by these rules:

- junk at either end of the tape is trimmed; a junk run between two recordings is a gap;
- a `rec` to `rec` junction is classified as cs_decide's defaults would.
  Its jump is how far the second stamp lies from continuity (the first's epoch plus its
  length). A jump above JUMP_FORWARD_S or below -JUMP_BACKWARD_S is a `cut+clock`
  boundary; a smaller one, continuity included, is a rejected cut, reason "clock
  continuous"; a junction with no epoch on either side is a plain `cut`;
- a clip is a span of recordings between boundaries, flagged `short` under 2.0 s.

The truth JSON (every time in seconds from the tape's start, rounded to microseconds;
`first_frame` and `frames` are the exact frame grid `write_tape` renders at `fps`)::

    {
      "duration": 26.7,
      "segments": [{"kind": "snow", "start": 0.0, "end": 1.5, "epoch": null,
                    "pattern": 0, "first_frame": 0, "frames": 45},
                   ...],                          # epoch is ISO 8601 for rec, else null
      "clips": [{"index": 1, "start": 1.5, "end": 7.5, "flags": []}, ...],
      "boundaries": [{"kind": "cut+clock", "at": 7.5},
                     {"kind": "gap", "start": 12.5, "end": 14.5}, ...],  # tape order
      "rejected": [{"at": 19.5, "reason": "clock continuous"}],
      "trimmed": [{"start": 0.0, "end": 1.5}, ...]
    }

Frames are drawn in numpy and OpenCV, so the encode needs no ffmpeg drawtext filter,
and audio in numpy. This module only describes a tape; cs_synth_write encodes one, through
one ffmpeg call that reads the frames from a pipe.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import cv2
import numpy as np
import numpy.typing as npt

SegmentKind = Literal["rec", "snow", "blue", "black"]
Frame = npt.NDArray[np.uint8]

#: The kinds that are field junk, never part of a clip.
JUNK_KINDS: frozenset[str] = frozenset({"snow", "blue", "black"})
#: A clip shorter than this is flagged `short`.
SHORT_CLIP_S = 2.0
#: Stamp jumps past these (seconds) mark a junction as `cut+clock`. They mirror
#: cs_decide.DecideConfig's jump_forward_s and jump_backward_s defaults.
JUMP_FORWARD_S = 2.0
JUMP_BACKWARD_S = 1.0
#: NTSC's 30000/1001 frames per second, write_tape's default rate.
DEFAULT_FPS_NUM = 30000
DEFAULT_FPS_DEN = 1001
#: Truth times are rounded to this many decimals, so float sums compare exactly.
TIME_DECIMALS = 6

# Field colors, RGB.
BLUE_RGB = (0, 0, 255)
BLACK_RGB = (16, 16, 16)

# Each rec palette: gradient start color, end color (RGB), and gradient angle in degrees.
# Five far-apart palettes, so consecutive patterns differ strongly frame to frame.
PALETTES: tuple[tuple[tuple[int, int, int], tuple[int, int, int], float], ...] = (
    ((200, 30, 30), (250, 200, 40), 0.0),
    ((20, 40, 200), (40, 220, 220), 90.0),
    ((30, 160, 40), (220, 240, 120), 45.0),
    ((120, 30, 160), (250, 140, 200), 135.0),
    ((240, 120, 20), (60, 20, 10), 180.0),
)
#: The moving disc: color, radius as a fraction of height, and pixels moved per frame.
DISC_RGB = (255, 255, 230)
DISC_RADIUS_FRACTION = 1 / 8
DISC_STEP_PX = 4

# The stamp: Hershey simplex at 0.9 scale for 480 lines, white over a black outline, one
# character per fixed-pitch cell.
STAMP_FONT = cv2.FONT_HERSHEY_SIMPLEX
STAMP_SCALE_PER_480 = 0.9
STAMP_REFERENCE_HEIGHT = 480
STAMP_OUTLINE_RGB = (0, 0, 0)
STAMP_OUTLINE_THICKNESS = 4
STAMP_TEXT_RGB = (255, 255, 255)
STAMP_TEXT_THICKNESS = 2
#: Left and bottom margins, as fractions of width and height.
STAMP_MARGIN_X = 0.05
STAMP_MARGIN_Y = 0.06
#: Space between the two stamp lines, as a multiple of a line's height.
STAMP_LINE_GAP = 1.6
#: A character cell's width as a multiple of the glyph height: real camcorder stamps are
#: fixed-pitch, and a grid reader cuts them into equal cells.
STAMP_PITCH_PER_HEIGHT = 1.0
MONTHS = (
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)

# Audio: 48 kHz mono 16-bit; rec a sine, snow white noise, the rest silence.
AUDIO_RATE = 48000
INT16_FULL_SCALE = 32767
SINE_BASE_HZ = 440.0
SINE_STEP_HZ = 110.0
SINE_AMPLITUDE = 0.3
NOISE_AMPLITUDE = 0.4


@dataclass(frozen=True)
class Segment:
    """One run of a recipe: `seconds` of one kind; a rec run's stamp starts at `epoch`."""

    kind: SegmentKind
    seconds: float
    epoch: datetime | None = None
    pattern: int = 0


DEFAULT_RECIPE: tuple[Segment, ...] = (
    Segment("snow", 1.5),
    Segment("rec", 6.0, datetime(1997, 6, 14, 15, 41, 7), 0),
    Segment("rec", 5.0, datetime(1997, 6, 14, 15, 55, 41), 1),
    Segment("blue", 2.0),
    Segment("rec", 5.0, datetime(2001, 12, 12, 19, 25, 40), 2),
    Segment("rec", 4.0, datetime(2001, 12, 12, 19, 25, 45), 3),
    Segment("rec", 1.2, datetime(2002, 9, 2, 21, 39, 17), 4),
    Segment("snow", 2.0),
)


def stamp_lines(moment: datetime) -> tuple[str, str]:
    """The camcorder stamp for `moment`: ("3:41:07PM", "JUN 14 1997")."""
    hour12 = moment.hour % 12 or 12
    half = "AM" if moment.hour < 12 else "PM"
    time_line = f"{hour12}:{moment.minute:02d}:{moment.second:02d}{half}"
    date_line = f"{MONTHS[moment.month - 1]} {moment.day} {moment.year}"
    return time_line, date_line


def render_frame(
    seg: Segment,
    frame_index: int,
    fps: float,
    width: int,
    height: int,
    rng: np.random.Generator,
) -> Frame:
    """Frame `frame_index` of `seg`, as an HxWx3 uint8 RGB array.

    `rng` is drawn from only for snow, so each snow frame differs from the last.
    """
    if seg.kind == "snow":
        gray = rng.integers(0, 256, (height, width), dtype=np.uint8)
        return np.stack([gray, gray, gray], axis=-1)
    if seg.kind == "blue":
        return _solid(BLUE_RGB, width, height)
    if seg.kind == "black":
        return _solid(BLACK_RGB, width, height)
    frame = _gradient(seg.pattern, width, height)
    _draw_disc(frame, frame_index)
    if seg.epoch is not None:
        moment = seg.epoch + timedelta(seconds=frame_index / fps)
        _draw_stamp(frame, stamp_lines(moment))
    return frame


def _solid(rgb: tuple[int, int, int], width: int, height: int) -> Frame:
    """A frame of one color."""
    return np.full((height, width, 3), rgb, dtype=np.uint8)


def _gradient(pattern: int, width: int, height: int) -> Frame:
    """A smooth two-color gradient along the palette's angle, `pattern % 5` choosing it."""
    start, end, angle = PALETTES[pattern % len(PALETTES)]
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    rad = math.radians(angle)
    proj = xs * math.cos(rad) + ys * math.sin(rad)
    t = (proj - proj.min()) / max(float(proj.max() - proj.min()), 1.0)
    lo = np.asarray(start, dtype=np.float32)
    hi = np.asarray(end, dtype=np.float32)
    mixed = lo + (hi - lo) * t[..., None]
    return np.ascontiguousarray(mixed.round().astype(np.uint8))


def _draw_disc(frame: Frame, frame_index: int) -> None:
    """A bright disc crossing the frame left to right, so no rec frame is static."""
    height, width = frame.shape[:2]
    center = ((frame_index * DISC_STEP_PX) % width, height // 2)
    radius = max(1, round(height * DISC_RADIUS_FRACTION))
    cv2.circle(frame, center, radius, DISC_RGB, thickness=-1, lineType=cv2.LINE_AA)


def _stamp_scale(height: int) -> float:
    """The Hershey scale for a frame `height` lines tall."""
    return height / STAMP_REFERENCE_HEIGHT * STAMP_SCALE_PER_480


def _glyph_height(height: int) -> int:
    """The stamp's cap height in pixels on a frame `height` lines tall."""
    (_, glyph_h), _ = cv2.getTextSize(
        "0", STAMP_FONT, _stamp_scale(height), STAMP_TEXT_THICKNESS
    )
    return glyph_h


def stamp_pitch(height: int) -> int:
    """The width in pixels of one stamp character cell on a frame `height` lines tall."""
    return max(1, round(_glyph_height(height) * STAMP_PITCH_PER_HEIGHT))


def _draw_stamp(frame: Frame, lines: tuple[str, str]) -> None:
    """Burn the stamp in bottom left: the time line above the date line.

    Both lines share one grid of `stamp_pitch` cells from the same left x; each character
    is centered in its cell and a space leaves its cell empty.
    """
    height, width = frame.shape[:2]
    line_h = _glyph_height(height)
    left = round(width * STAMP_MARGIN_X)
    date_y = height - round(height * STAMP_MARGIN_Y)
    time_y = date_y - round(line_h * STAMP_LINE_GAP)
    pitch = stamp_pitch(height)
    for text, y in ((lines[0], time_y), (lines[1], date_y)):
        for column, char in enumerate(text):
            if char != " ":
                x = left + column * pitch + _centering_offset(char, height, pitch)
                _put_glyph(frame, char, (x, y), height)


def _centering_offset(char: str, height: int, pitch: int) -> int:
    """How far right of its cell's left edge `char` starts, to sit centered in the cell."""
    (glyph_w, _), _ = cv2.getTextSize(
        char, STAMP_FONT, _stamp_scale(height), STAMP_TEXT_THICKNESS
    )
    return round((pitch - glyph_w) / 2)


def _put_glyph(frame: Frame, char: str, origin: tuple[int, int], height: int) -> None:
    """One character at `origin`: the black outline first, then the white stroke."""
    for color, thick in (
        (STAMP_OUTLINE_RGB, STAMP_OUTLINE_THICKNESS),
        (STAMP_TEXT_RGB, STAMP_TEXT_THICKNESS),
    ):
        cv2.putText(
            frame,
            char,
            origin,
            STAMP_FONT,
            _stamp_scale(height),
            color,
            thick,
            cv2.LINE_AA,
        )


def _spans(recipe: Sequence[Segment]) -> list[tuple[float, float]]:
    """Each segment's (start, end) in seconds, accumulated then rounded."""
    spans = []
    clock = 0.0
    for seg in recipe:
        start, clock = clock, clock + seg.seconds
        spans.append((round(start, TIME_DECIMALS), round(clock, TIME_DECIMALS)))
    return spans


def _junction_kind(a: Segment, b: Segment) -> str | None:
    """The boundary kind where rec `a` meets rec `b`, or None when the cut is rejected."""
    if a.epoch is None or b.epoch is None:
        return "cut"
    jump = (b.epoch - (a.epoch + timedelta(seconds=a.seconds))).total_seconds()
    if jump > JUMP_FORWARD_S or jump < -JUMP_BACKWARD_S:
        return "cut+clock"
    return None


def truth_of(
    recipe: Sequence[Segment], *, fps: float = DEFAULT_FPS_NUM / DEFAULT_FPS_DEN
) -> dict[str, object]:
    """The ground truth for `recipe`, in the JSON shape the module docstring shows.

    `fps` sets only the segments' frame grid; every time stays in recipe seconds.
    """
    spans = _spans(recipe)
    recs = [i for i, seg in enumerate(recipe) if seg.kind not in JUNK_KINDS]
    boundaries: list[dict[str, object]] = []
    rejected: list[dict[str, object]] = []
    trimmed: list[dict[str, object]] = []
    clip_starts: list[float] = []
    clip_ends: list[float] = []
    for i, seg in enumerate(recipe):
        if seg.kind in JUNK_KINDS:
            continue
        prev = i - 1
        if prev >= 0 and recipe[prev].kind not in JUNK_KINDS:
            at = spans[i][0]
            kind = _junction_kind(recipe[prev], seg)
            if kind is None:
                rejected.append({"at": at, "reason": "clock continuous"})
                clip_ends[-1] = spans[i][1]
                continue
            boundaries.append({"kind": kind, "at": at})
        elif clip_starts:
            boundaries.append(
                {"kind": "gap", "start": clip_ends[-1], "end": spans[i][0]}
            )
        clip_starts.append(spans[i][0])
        clip_ends.append(spans[i][1])
    end = spans[-1][1] if spans else 0.0
    lead_end = spans[recs[0]][0] if recs else end
    tail_start = spans[recs[-1]][1] if recs else end
    if lead_end > 0:
        trimmed.append({"start": 0.0, "end": lead_end})
    if recs and tail_start < end:
        trimmed.append({"start": tail_start, "end": end})
    return {
        "duration": end,
        "segments": _segment_records(recipe, spans, fps),
        "clips": _clip_records(clip_starts, clip_ends),
        "boundaries": boundaries,
        "rejected": rejected,
        "trimmed": trimmed,
    }


def _segment_records(
    recipe: Sequence[Segment], spans: list[tuple[float, float]], fps: float
) -> list[dict[str, object]]:
    """Each segment's truth entry, with its place on the frame grid write_tape renders."""
    records: list[dict[str, object]] = []
    first = 0
    for seg, span, frames in zip(recipe, spans, frame_counts(recipe, fps), strict=True):
        records.append(
            {
                "kind": seg.kind,
                "start": span[0],
                "end": span[1],
                "epoch": seg.epoch.isoformat() if seg.epoch is not None else None,
                "pattern": seg.pattern,
                "first_frame": first,
                "frames": frames,
            }
        )
        first += frames
    return records


def _clip_records(starts: list[float], ends: list[float]) -> list[dict[str, object]]:
    """The clips' truth entries, numbered from 1, each flagged `short` when it is."""
    return [
        {
            "index": n,
            "start": start,
            "end": end,
            # Rounded again: two rounded floats can differ by 1.9999999 for a 2.0 s clip.
            "flags": (
                ["short"] if round(end - start, TIME_DECIMALS) < SHORT_CLIP_S else []
            ),
        }
        for n, (start, end) in enumerate(zip(starts, ends, strict=True), start=1)
    ]


def frame_counts(recipe: Sequence[Segment], rate: float) -> list[int]:
    """Frames (or samples) per segment at `rate`, cut at rounded cumulative times.

    Rounding each segment alone would let the error grow with the segment count; cutting
    at the rounded running total keeps the whole tape within half a unit of the recipe.
    """
    counts = []
    done = 0
    clock = 0.0
    for seg in recipe:
        clock += seg.seconds
        upto = round(clock * rate)
        counts.append(upto - done)
        done = upto
    return counts


def sample_counts(recipe: Sequence[Segment], fps: float) -> list[int]:
    """Audio samples per segment, cut at the same edges as the frame grid at `fps`.

    Cutting audio at recipe times instead would leave it shorter than the video whenever
    the frames round up, and `-shortest` would then drop the last frame.
    """
    counts = []
    done = 0
    frames = 0
    for count in frame_counts(recipe, fps):
        frames += count
        upto = round(frames / fps * AUDIO_RATE)
        counts.append(upto - done)
        done = upto
    return counts


def render_audio(
    recipe: Sequence[Segment], rng: np.random.Generator, fps: float
) -> npt.NDArray[np.int16]:
    """The whole tape's mono audio at AUDIO_RATE, as int16 samples, on the frame grid."""
    parts = []
    for seg, count in zip(recipe, sample_counts(recipe, fps), strict=True):
        t = np.arange(count, dtype=np.float64) / AUDIO_RATE
        if seg.kind == "rec":
            hz = SINE_BASE_HZ + SINE_STEP_HZ * seg.pattern
            wave_ = SINE_AMPLITUDE * np.sin(2 * math.pi * hz * t)
        elif seg.kind == "snow":
            wave_ = NOISE_AMPLITUDE * rng.uniform(-1.0, 1.0, count)
        else:
            wave_ = np.zeros(count)
        parts.append(wave_)
    joined = np.concatenate(parts) if parts else np.zeros(0)
    return (joined * INT16_FULL_SCALE).round().astype(np.int16)
