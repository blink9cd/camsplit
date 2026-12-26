"""Read the title overlay a camcorder burned into a clip's frames.

A few frames are grabbed from the clip by ffmpeg, the date stamp's box is blacked out of
each, and tesseract reads what is left. A camcorder title stays on screen for seconds, so
a line is trusted only when it recurs across frames; OCR noise and the stamp's own text
rarely do. The pure helpers choose the times and filter the lines; `read_titles` runs
the programs, given their paths, and writes its frames only inside `scratch`.
"""

from __future__ import annotations

import math
import os
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

import cs_compare
import cs_names
import cs_probe
import cs_proc
import cs_stamp
from cs_categorize_types import ClipSource, TitleRead
from cs_errors import ProcessError

#: Frames read per clip, at most.
SAMPLES = 8
#: Seconds at a clip's start that get half the samples: titles are shot first.
TITLE_WINDOW_S = 10.0
#: Seconds left out at a clip's end when longer than two of them, so a seek never lands
#: past the last video frame when the container or audio outlasts the video stream.
TAIL_MARGIN_S = 0.5
#: The letters a line needs to count as text rather than OCR speckle.
MIN_LETTERS = 3
#: The frames a line must recur in, after folding, to be kept.
MIN_FRAMES = 2
#: Sample times are whole steps of one over this many seconds (milliseconds), so ffmpeg
#: is given a plain decimal and a very short clip's times collapse onto fewer of them.
STEPS_PER_S = 1000
#: Seconds one ffmpeg frame grab or one tesseract read may take.
FRAME_TIMEOUT_S = 60.0
OCR_TIMEOUT_S = 60.0
#: The memory one ffmpeg frame grab's process tree may use: far over what decoding one
#: frame to PNG needs, so only a runaway trips it, with room for guard malloc's overhead.
FRAME_MEMORY_LIMIT = 2 << 30
#: The memory one tesseract read's process tree may use: far over what it needs, so only
#: a runaway trips it. Measured on tesseract 5.5 reading one whole frame: 48 MiB plainly
#: and 511 MiB under guard malloc at 720x480, 72 / 588 MiB at 1920x1080.
OCR_MEMORY_LIMIT = 2 << 30
#: What may sit between a stamp's digits ("12/25", "5:59", "6-4"), besides spaces.
SEPARATORS = frozenset(":./-,'·")
#: The color the stamp box is painted.
BLACK = (0, 0, 0)


def evenly(start: float, span: float, count: int) -> list[float]:
    """`count` times spread evenly over [start, start + span), each in its slot's middle.

    The scene caption spreads its frames with this same rule.
    """
    return [start + (i + 0.5) * span / count for i in range(count)]


def _on_step(t: float) -> float:
    """`t` floored to a whole step, so it never moves later.

    Dividing the whole step count, rather than multiplying by an inexact step, gives the
    nearest float to the decimal ("1.25", never "1.2500000000000002").
    """
    return math.floor(t * STEPS_PER_S) / STEPS_PER_S


# fuzz-target
def sample_times(duration: float) -> tuple[float, ...]:
    """The clip times to read, sorted: half in its first TITLE_WINDOW_S, half after.

    A clip longer than two TAIL_MARGIN_S leaves that margin at its end so a seek never
    lands past the last video frame. A clip whose usable end is no longer than the window
    gets only the window's half; times that fall on the same step are read once. Every
    time is before `duration`; none for an empty clip, or for a NaN or infinite length,
    which no clip has.
    """
    if not (math.isfinite(duration) and duration > 0):
        return ()
    end = duration - TAIL_MARGIN_S if duration > 2 * TAIL_MARGIN_S else duration
    head = min(TITLE_WINDOW_S, end)
    half = SAMPLES // 2
    times = evenly(0.0, head, half)
    if end > head:
        times += evenly(head, end - head, SAMPLES - half)
    return tuple(sorted({s for t in times if (s := _on_step(t)) < duration}))


def fold(line: str) -> str:
    """`line` casefolded, its whitespace runs collapsed to one space, and stripped."""
    return " ".join(line.casefold().split())


def _without_stamps(line: str) -> tuple[str, bool]:
    """`line` with every date, then every time, cs_stamp finds in it blanked out.

    The flag says whether anything was blanked. Dates go first, so a dotted date's
    digits are never read as a clock. The spans index `line` itself, and each pass
    blanks one match's digits, so the loop ends.
    """
    found = False
    kinds: tuple[cs_stamp.LineKind, ...] = ("date", "time")
    for kind in kinds:
        while (match := cs_stamp.line_match(line, kind)) is not None:
            start, end = match[1]
            line = line[:start] + " " * (end - start) + line[end:]
            found = True
    return line, found


def is_stamp_like(line: str) -> bool:
    """True when `line` is a stamp, not a title: a date or time, or only digits.

    A date or time with fewer than MIN_LETTERS letters beside it is a stamp, as is a
    line of only digits and separators. A title that names its date ("CHRISTMAS DEC 25
    1997") keeps its words once the date is blanked, so it is no stamp; "JUN 14 1997" or
    "AM 10:30" leaves fewer than MIN_LETTERS letters.
    """
    rest, found = _without_stamps(line)
    if found and sum(c.isalpha() for c in rest) < MIN_LETTERS:
        return True
    chars = line.replace(" ", "").replace("\t", "")
    return any(c.isdigit() for c in chars) and all(
        c.isdigit() or c in SEPARATORS for c in chars
    )


def _candidates(read: str) -> dict[str, str]:
    """One frame's text lines worth keeping, by folded form, each first spelling stripped."""
    found: dict[str, str] = {}
    for raw in read.splitlines():
        line = raw.strip()
        if sum(c.isalpha() for c in line) >= MIN_LETTERS and not is_stamp_like(line):
            found.setdefault(fold(line), line)
    return found


# fuzz-target
def keep_lines(frame_reads: Sequence[str]) -> tuple[str, ...]:
    """The title lines of a clip: those recurring in MIN_FRAMES or more frames' reads.

    Each line is compared folded, counted once per frame, and returned in the spelling
    and order it was first seen in; never raises.
    """
    first: dict[str, str] = {}
    frames: dict[str, int] = {}
    for read in frame_reads:
        for key, line in _candidates(read).items():
            first.setdefault(key, line)
            frames[key] = frames.get(key, 0) + 1
    return tuple(line for key, line in first.items() if frames[key] >= MIN_FRAMES)


def grab_argv(ffmpeg: str, clip: Path, t: float, out: Path) -> list[str]:
    """The ffmpeg call grabbing `clip`'s frame at `t` into `out` (never over a file).

    The clip is read as cs_probe.CLIP_DEMUXER whatever it holds, under the demuxer
    whitelist (cs_probe.input_args), so a clip that is really an ffconcat script fails
    rather than pulling in a file never listed.
    """
    return [
        ffmpeg, "-v", "error", "-n", "-ss", f"{t:.3f}",
        *cs_probe.input_args(clip, demuxer=cs_probe.CLIP_DEMUXER),
        "-i", cs_proc.ffmpeg_file(clip),
        "-frames:v", "1", cs_proc.ffmpeg_file(out),
    ]  # fmt: skip


def _grab(ffmpeg: str, clip: Path, t: float, out: Path) -> np.ndarray:
    """The clip's frame at `t`, written by ffmpeg to `out` (never over a file) and loaded."""
    argv = grab_argv(ffmpeg, clip, t, out)
    cs_proc.run_bounded(argv, FRAME_TIMEOUT_S, memory_limit=FRAME_MEMORY_LIMIT)
    image = cv2.imread(str(out)) if out.is_file() else None
    if image is None:
        raise ProcessError(f"ffmpeg wrote no frame at {t:.3f} s of {clip.name}")
    return image


def _mask(image: np.ndarray, box: tuple[int, int, int, int] | None) -> np.ndarray:
    """`image` with the stamp box (x, y, w, h) painted black, so OCR skips the stamp.

    The box is clipped to the frame first, since a plan's box is only checked to be
    whole numbers: a huge one paints the frame's part of it, and one wholly outside
    paints nothing.
    """
    if box is None:
        return image
    x, y, w, h = box
    height, width = image.shape[:2]
    left, top = max(x, 0), max(y, 0)
    right, bottom = min(x + w, width), min(y + h, height)
    # Guarded, since a negative slice end would count back from the frame's far edge.
    if left < right and top < bottom:
        image[top:bottom, left:right] = BLACK
    return image


def grab_frame(ffmpeg: str, clip: Path, t: float, out: Path) -> np.ndarray:
    """The clip's frame at `t`, by the title reader's bounded grab into `out` (never over a file).

    The scene caption reads its frames through this same call, so both are held to one
    timeout and one memory bound.
    """
    return _grab(ffmpeg, clip, t, out)


def mask_stamp(image: np.ndarray, box: tuple[int, int, int, int] | None) -> np.ndarray:
    """`image` with the stamp box painted black, as the title reader masks it."""
    return _mask(image, box)


def failure_detail(
    exc: Exception,
    source: ClipSource,
    programs: Sequence[str],
    scratch: Path,
    extra: Sequence[Path] = (),
) -> str:
    """A failed frame read's reason, naming `programs` and files but no machine folder.

    The reason ships in the clip's text record, so the clip's own folder, `scratch`,
    every folder of `extra` (the scene caption's models folder), and every machine
    folder are cut to the names below them.
    """
    folders = (Path(os.path.abspath(source.path)).parent, scratch, *extra)
    return cs_compare.failure_reason(
        cs_names.error_text(exc), programs, (*folders, *cs_names.machine_folders())
    )


def _write_png(path: Path, image: np.ndarray) -> None:
    """Write `image` as a PNG at `path`, which must not exist yet."""
    ok, encoded = cv2.imencode(".png", image)
    if not ok:  # pragma: no cover - a decoded uint8 frame always encodes as PNG
        raise ProcessError(f"could not encode {path.name}")
    with open(path, "xb") as f:
        f.write(encoded.tobytes())


def _read_frame(
    source: ClipSource, n: int, t: float, tools: tuple[str, str], scratch: Path
) -> str:
    """Tesseract's text for the clip's frame at `t`, its stamp box masked; n names files."""
    ffmpeg, tesseract = tools
    frame = _grab(ffmpeg, source.path, t, scratch / f"frame_{n:02d}.png")
    masked = scratch / f"ocr_{n:02d}.png"
    _write_png(masked, _mask(frame, source.stamp_box))
    argv = ocr_argv(tesseract, str(masked))
    done = cs_proc.run_bounded(argv, OCR_TIMEOUT_S, memory_limit=OCR_MEMORY_LIMIT)
    return done.stdout


def ocr_argv(tesseract: str, image: str) -> list[str]:
    """The tesseract call reading the whole of one frame `image`, its text to stdout."""
    return [tesseract, image, "stdout"]


def read_titles(
    source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
) -> TitleRead:
    """The title lines in a clip's frames; a failed program makes the read `failed`.

    `scratch` is made if missing and receives two PNG files per sampled frame.
    """
    times = sample_times(source.duration)
    reads: list[str] = []
    try:
        if times:
            scratch.mkdir(parents=True, exist_ok=True)
        for n, t in enumerate(times):
            reads.append(_read_frame(source, n, t, (ffmpeg, tesseract), scratch))
    except (ProcessError, OSError) as exc:
        # A title is a nicety: a failed program or an unwritable scratch is reported on
        # the clip, never allowed to stop the clip's copy.
        detail = failure_detail(exc, source, (ffmpeg, tesseract), scratch)
        return TitleRead((), "failed", detail)
    lines = keep_lines(reads)
    return TitleRead(lines, "read" if lines else "none")
