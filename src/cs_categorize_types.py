"""The frozen records categorize passes from one of its stages to the next.

Finding the inputs yields a TapeInputs per clips folder, each clip a ClipSource; the vote
yields a DateVote; placement yields a Placement; the title, caption, and transcript reads
yield a TitleRead, a Scene, and a Transcript. Times are seconds from the tape's start.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Literal

from cs_types import ClockReading


class Flag(StrEnum):
    """Why a clip's date is not trusted; any flag sends the clip to the undated folder.

    Flags are reported, never acted on beyond that: a flagged date is still printed in
    the clip's text record, so the owner can judge it.
    """

    NO_STAMP = "no-stamp"
    LOW_CONFIDENCE = "low-confidence"
    IMPLAUSIBLE = "implausible"
    RESET_CLOCK = "reset-clock"
    OUT_OF_ORDER = "out-of-order"


#: Whether an optional line of the text record is made: `auto` when its program and
#: models are installed (otherwise skipped, saying why), `require` always (a missing one
#: exits 2 before any clip is read), or `off` never.
type Need = Literal["auto", "require", "off"]


@dataclass(frozen=True)
class ClipSource:
    """One clip file and the span of the tape it was encoded from.

    `start` and `end` are the splits row's, which is the span cut encoded into the file;
    `stamp_box` is the plan's, in the tape's (and so the clip's) pixel coordinates.
    """

    path: Path
    tape_slug: str
    tape_name: str
    index: int
    start: float
    end: float
    stamp_box: tuple[int, int, int, int] | None

    @property
    def duration(self) -> float:
        """The clip's length in seconds."""
        return self.end - self.start


@dataclass(frozen=True)
class TapeInputs:
    """Everything categorize read for one clips folder.

    `splits_path` is None when no single splits file names the folder and each clip was
    matched by file name across every splits file beside the plan. `splits_read` is every
    splits file whose rows were read, the chosen one among them, so the run's record
    fingerprints exactly those. `clips` is in tape order; `unmatched` holds the clip files
    no splits row names, which are never guessed.
    """

    clips_dir: Path
    plan_path: Path
    signals_path: Path
    splits_path: Path | None
    splits_read: tuple[Path, ...]
    readings: tuple[ClockReading, ...]
    clips: tuple[ClipSource, ...]
    unmatched: tuple[Path, ...]


@dataclass(frozen=True)
class DateVote:
    """One clip's date by vote of the stamp readings inside its span.

    `share` is `winners / voters`, or 0.0 with no voters. `hhmm` ("15:41") and `text`
    come from the earliest voter for `day` whose stamp parsed a time. When none did,
    `hhmm` is None and `text` comes from the earliest voter for `day`. `text` is the raw
    stamp text the reader decoded. `override` is True when supplied by `--date-overrides`.
    """

    day: date | None
    hhmm: str | None
    share: float
    voters: int
    winners: int
    text: str
    override: bool = False


@dataclass(frozen=True)
class Placement:
    """Where a clip's copy goes inside the run folder, and the flags that decided it."""

    relpath: PurePosixPath
    flags: tuple[Flag, ...]

    @property
    def dated(self) -> bool:
        """True when no flag was raised, so the copy sits under the by-year folder."""
        return not self.flags


@dataclass(frozen=True)
class TitleRead:
    """The title overlay lines read from a clip's frames; `detail` explains a failure."""

    lines: tuple[str, ...]
    status: Literal["read", "none", "failed"]
    detail: str = ""


@dataclass(frozen=True)
class Transcript:
    """A clip's local Whisper transcript; `detail` explains a failure or a skip."""

    text: str
    status: Literal["made", "no-speech", "skipped", "failed"]
    detail: str = ""


@dataclass(frozen=True)
class Scene:
    """A clip's local Ollama caption; `model` names the model asked, `detail` why not made."""

    text: str
    status: Literal["made", "skipped", "failed"]
    detail: str = ""
    model: str = ""
