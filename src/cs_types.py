"""Shared frozen records every camsplit stage passes to the next.

Times are seconds from the tape's start.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, NamedTuple

JunkKind = Literal["snow", "blue", "black", "gray", "unstable"]
# `cut+date` and `date` are a date-only stamp's counterparts of `cut+clock` and `clock`:
# the day changed across a cut, or with no cut to explain it.
BoundaryKind = Literal["gap", "cut+clock", "cut+date", "cut", "clock", "date"]
Confidence = Literal["high", "medium"]


@dataclass(frozen=True)
class ProbeFacts:
    """What ffprobe reports about one input: its length, rate, size, and audio."""

    duration: float
    fps: float
    width: int
    height: int
    has_audio: bool
    audio_durations: tuple[float | None, ...] = ()


@dataclass(frozen=True)
class FrameFeatures:
    """One sampled frame's brightness, color, noise, and motion measurements."""

    t: float
    y_mean: float
    y_std: float
    u_mean: float
    v_mean: float
    noise: float
    motion: float
    v_noise: float = 0.0
    row_jump: float = 0.0


@dataclass(frozen=True)
class AudioSample:
    """One audio window's loudness in dB and its spectral flatness."""

    t: float
    rms_db: float
    flatness: float


@dataclass(frozen=True)
class JunkSample:
    """One sample's junk classification, or None when the frame is picture."""

    t: float
    kind: JunkKind | None


@dataclass(frozen=True)
class CutCandidate:
    """A possible hard cut at time t, and the detector that proposed it."""

    t: float
    source: str


@dataclass(frozen=True)
class ClockReading:
    """The burned-in date stamp read at time t, parsed when it could be.

    `stamp` is set only when both a date and a clock parse; `day` holds the parsed date
    with or without a clock, so a date-only stamp still carries its day.
    """

    t: float
    stamp: datetime | None
    text: str
    day: date | None = None


@dataclass(frozen=True)
class StampBox:
    """Where the date stamp sits in the frame, in pixels, and its ink's gray level.

    `level` is the median gray of the stamp's steady stroke pixels: the reader bands ink
    around it rather than at a fixed threshold, since stamps range from gray to white.
    """

    x: int
    y: int
    w: int
    h: int
    level: float


class FrameScores(NamedTuple):
    """One cut-scoring pass's per-frame scores in decode order, one entry per frame in each.

    `scores` is ContentDetector's content_val against the frame before (0.0 for the
    first frame), `skips` the same score between the frame before and the frame
    after (NaN for the first and the last frame), so `skips[t]` compares the frame before
    the pair (t, t+1) with the pair's second frame, and `seconds` each frame's time.
    `hold` is how far the picture holds through each frame (`cs_hold`, NaN where unknown),
    or None for scores recorded without it. `motion` is each frame's flow-compensated step
    residual (`cs_motion_flow`), measured only at the `pairs` rule's candidates and NaN
    elsewhere, or None for scores recorded without it. `audio_step` is each candidate cut
    frame's 24-band log-STFT cosine distance (`cs_audio_step`, NaN elsewhere), or None for
    scores recorded without it.
    """

    scores: tuple[float, ...]
    skips: tuple[float, ...]
    seconds: tuple[float, ...]
    hold: tuple[float, ...] | None = None
    motion: tuple[float, ...] | None = None
    audio_step: tuple[float, ...] | None = None


@dataclass(frozen=True)
class Signals:
    """Every detector's output for one tape, sampled every `step` seconds.

    `frames` is the cut detector's per-frame scores when it computed them (the `pairs`
    detector does), else None; decide places a date mark by them (`cs_snap`).
    """

    duration: float
    step: float
    junk: tuple[JunkSample, ...]
    cuts: tuple[CutCandidate, ...]
    clock: tuple[ClockReading, ...]
    frames: FrameScores | None = None


@dataclass(frozen=True)
class Boundary:
    """One accepted split between clips, with its kind, confidence, and reason."""

    start: float
    end: float
    kind: BoundaryKind
    confidence: Confidence
    reason: str


@dataclass(frozen=True)
class Rejected:
    """A candidate split that was not accepted, and why."""

    t: float
    reason: str


@dataclass(frozen=True)
class Dropped:
    """A content span left out of the clips, and why (it was under --min-clip)."""

    start: float
    end: float
    reason: str


@dataclass(frozen=True)
class Clip:
    """One output clip: its span, the trims applied, its flags, and first date stamp.

    `first_stamp` is a `datetime` when a full stamp was read, and a bare `date` when the
    stamp showed only a day.
    """

    index: int
    start: float
    end: float
    trim_head: float
    trim_tail: float
    flags: tuple[str, ...]
    first_stamp: date | None

    def duration(self) -> float:
        """The clip's length in seconds."""
        return self.end - self.start


@dataclass(frozen=True)
class Decision:
    """The boundaries, the rejected candidates, the clips, and the dropped spans of one tape."""

    boundaries: tuple[Boundary, ...]
    rejected: tuple[Rejected, ...]
    clips: tuple[Clip, ...]
    dropped: tuple[Dropped, ...] = ()
