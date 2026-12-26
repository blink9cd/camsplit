"""Find where a tape's burned-in date stamp sits, from bright strokes that persist.

`locate_stamp` grabs LOCATE_SAMPLES full gray frames spread through the tape into a
scratch folder the caller names (`run-NN/.scratch/clock`) and votes, pixel by pixel, for
bright-on-dark strokes: a stamp's ink sits over a dark outline in the same place frame
after frame, while the picture under it moves. The strongest region of strokes that keep
recurring is the stamp, and the median gray of its steady strokes, in the frames that
show it, is its level, which the reader bands ink around. No OCR runs here. Every scratch
file is created exclusively and none is ever deleted. Each grab opens the tape through
cs_probe.input_args, so only as a container camsplit accepts. ffmpeg must be on PATH; a
missing one raises MissingToolError.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

import cs_glyphs
import cs_probe
import cs_proc
from cs_types import ProbeFacts, StampBox

Box = tuple[int, int, int, int]  # x, y, w, h in source pixels

#: Full frames sampled to find the stamp.
LOCATE_SAMPLES = 30
#: Each frame grab finishes well inside this.
LOCATE_TIMEOUT_S = 30.0
#: Memory bound for one single-frame grayscale grab (measured ~89 MiB peak RSS on macOS;
#: 2 GiB gives >20x headroom).
LOCATE_MEMORY_LIMIT = 2 << 30
#: A stroke pixel is brighter than the mean of its (2r+1)-square neighborhood...
STROKE_RADIUS = 4
#: ...by more than this many gray levels.
STROKE_CONTRAST = 25
#: Pixels this close to any frame edge never vote: tape edges carry bright lines.
EDGE_MARGIN = 16
#: The share of sampled frames a pixel must be a stroke in to recur.
RECUR_MIN = 0.3
#: Contiguous sampled frames per window when locating a stamp present on only part of a tape.
WINDOW_SIZE = 8
#: The share of a WINDOW_SIZE-frame window a pixel must be a stroke in to recur locally.
WINDOW_RECUR_MIN = 0.625
#: Pixels immediately left of the strongest region checked for rare leading digits (e.g.
#: the '1' in months 10-12 that appear in fewer than RECUR_MIN of sampled frames).
LEFT_REACH_X = 36
#: Minimum on-screen frames a left-strip pixel must light in so single-frame noise never
#: widens the box.
LEFT_MIN_VOTES = 2
#: Minimum 8-connected stroke pixels needed in the left strip to expand the box,
#: rejecting scattered background speckles.
LEFT_MIN_PIXELS = 4
#: Recurring pixels are grown this far down and up, and across, before regions are
#: joined: across is wider because a stamp's words sit a cell or more apart.
GROW_Y = 8
GROW_X = 24
#: Pixels added above and below, and either side of, the stamp's recurring strokes.
PAD_Y = 8
PAD_X = 16
#: The share of frames a box pixel must be a stroke in to measure the stamp's level.
#: (Measured on a real tape, 0.4 cut a digit off its box, so the box keeps RECUR_MIN.)
STEADY_MIN = 0.5
#: A candidate region taller than this multiple of its width is a vertical border artifact,
#: not a horizontal date or time stamp.
MAX_HEIGHT_TO_WIDTH = 1.5


def _box_mean(gray: np.ndarray, radius: int) -> np.ndarray:
    """The mean of each pixel's (2 x radius + 1)-square neighborhood, edges repeated."""
    size = 2 * radius + 1
    padded = np.pad(gray.astype(np.float64), radius, mode="edge")
    sums = np.pad(padded.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    window = (
        sums[size:, size:] - sums[:-size, size:] - sums[size:, :-size]
        + sums[:-size, :-size]
    )  # fmt: skip
    return window / (size * size)


def stroke_map(gray: np.ndarray) -> np.ndarray:
    """True where `gray` is a bright stroke: above its neighborhood mean by the contrast."""
    return gray.astype(np.float64) - _box_mean(gray, STROKE_RADIUS) > STROKE_CONTRAST


# fuzz-target
def persistence_box(
    frames: Sequence[np.ndarray], width: int, height: int
) -> StampBox | None:
    """The padded box around the strokes that recur across `frames`, or None.

    Every frame votes once for each of its stroke pixels; a frame not `height` x
    `width` votes for none and is left out of the shares, as a missing grab is. Pixels
    within EDGE_MARGIN of an edge are zeroed, and pixels recurring in at least RECUR_MIN
    of all frames or WINDOW_RECUR_MIN of any contiguous WINDOW_SIZE-frame window qualify.
    Only the region holding the most votes is the stamp, so a title or a logo recurring
    elsewhere cannot stretch it. Lower-frequency strokes immediately to its left (such as
    a rare leading '1' in months 10-12) widen the box without diluting the ink level. Its
    bounds, padded by PAD_Y and PAD_X and clamped to the frame, are the box. Never raises:
    the frames are any decoded video.
    """
    votes, strokes, usable = _votes(frames, width, height)
    if not usable:
        return None
    share = votes / len(usable)
    recurring = (share >= RECUR_MIN) | _window_recurring(strokes, width, height)
    if not recurring.any():
        return None
    region = _strongest_region(recurring, votes)
    if region is None:
        return None
    expanded = _expand_left(region, strokes)
    x, y, w, h = _padded_bounds(expanded, width, height)
    rows, cols = _slices((x, y, w, h))
    level = _level(
        np.stack([f[rows, cols] for f in usable]),
        np.stack([s[rows, cols] for s in strokes]),
        share[rows, cols],
        region[rows, cols],
    )
    return StampBox(x, y, w, h, level)


def _zero_edges(arr: np.ndarray) -> None:
    """Zero pixels within EDGE_MARGIN of any frame border in place."""
    height, width = arr.shape
    for edge in (
        (slice(0, EDGE_MARGIN), slice(None)),
        (slice(height - EDGE_MARGIN, None), slice(None)),
        (slice(None), slice(0, EDGE_MARGIN)),
        (slice(None), slice(width - EDGE_MARGIN, None)),
    ):
        arr[edge] = 0


def _votes(
    frames: Sequence[np.ndarray], width: int, height: int
) -> tuple[np.ndarray, list[np.ndarray], list[np.ndarray]]:
    """The per-pixel stroke votes, edge margin zeroed, with each usable frame and map."""
    votes = np.zeros((height, width), dtype=np.int32)
    usable = [f for f in frames if f.shape == (height, width)]
    strokes = [stroke_map(f) for f in usable]
    for lit in strokes:
        votes += lit
    _zero_edges(votes)
    return votes, strokes, usable


def _window_recurring(
    strokes: Sequence[np.ndarray], width: int, height: int
) -> np.ndarray:
    """Pixels clearing WINDOW_RECUR_MIN in any contiguous WINDOW_SIZE-frame window."""
    recurring = np.zeros((height, width), dtype=bool)
    if len(strokes) < WINDOW_SIZE:
        return recurring
    running = np.zeros((height, width), dtype=np.int32)
    for i, lit in enumerate(strokes):
        running += lit
        if i >= WINDOW_SIZE:
            running -= strokes[i - WINDOW_SIZE]
        if i >= WINDOW_SIZE - 1:
            recurring |= running / WINDOW_SIZE >= WINDOW_RECUR_MIN
    _zero_edges(recurring)
    return recurring


def _expand_left(region: np.ndarray, strokes: Sequence[np.ndarray]) -> np.ndarray:
    """Include lower-frequency recurring strokes immediately left of `region`.

    When fewer than RECUR_MIN of sampled frames carry a 2-digit month, its leading '1'
    misses the main threshold even though it recurs across multiple on-screen frames in
    the same vertical band just left of the stamp. Votes are counted only on frames where
    `region` is on screen, and only 8-connected components of at least LEFT_MIN_PIXELS
    widen the box so scattered background speckles never expand it.
    """
    rows = np.flatnonzero(region.any(axis=1))
    cols = np.flatnonzero(region.any(axis=0))
    ry0, ry1 = int(rows[0]), int(rows[-1]) + 1
    rx0 = int(cols[0])
    x0 = max(EDGE_MARGIN, rx0 - LEFT_REACH_X)
    strip_votes = np.zeros((ry1 - ry0, rx0 - x0), dtype=np.int32)
    for frame in strokes:
        if cs_glyphs.on_screen(frame, region):
            strip_votes += frame[ry0:ry1, x0:rx0]
    left = strip_votes >= LEFT_MIN_VOTES
    if not left.any():
        return region
    _, labels, stats, _ = cv2.connectedComponentsWithStats(
        left.astype(np.uint8), connectivity=8
    )
    keep = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= LEFT_MIN_PIXELS) + 1
    if keep.size == 0:
        return region
    expanded = region.copy()
    expanded[ry0:ry1, x0:rx0] |= np.isin(labels, keep)
    return expanded


def _level(
    grays: np.ndarray, lit: np.ndarray, share: np.ndarray, recurring: np.ndarray
) -> float:
    """The stamp's level, measured over the frames that show the stamp.

    The reader's band was calibrated around the median gray of the box pixels
    that are strokes in at least STEADY_MIN of the frames, every frame's gray counted.
    Here the frames are the ones showing the stamp (`cs_glyphs.on_screen` against the
    steady pixels, or the recurring ones when none is steady), and the pixels the ones
    that are strokes in STEADY_MIN of those frames. So a stamp on screen in only half
    the frames measures its ink, not the picture under it; and its soft rim, lit as a
    stroke only over a dark picture, still counts, where a median of the frames each
    pixel lit in measured the core alone and set the band too high to hold the rim. A
    stamp whose parts never show together has no such frame, and the gray of its
    recurring pixels in the frames each lit in measures it instead.
    """
    steady = recurring & (share >= STEADY_MIN)
    pixels = steady if steady.any() else recurring
    shown = np.array([cs_glyphs.on_screen(frame, pixels) for frame in lit])
    if not shown.any():
        return float(np.median(grays[lit & pixels[np.newaxis]]))
    # Each shown frame lights ON_SCREEN_SHARE of the pixels, so while that is at least
    # STEADY_MIN some pixel is lit in STEADY_MIN of the shown frames: held is never empty.
    held = lit[shown].mean(axis=0) >= STEADY_MIN
    return float(np.median(grays[shown][:, held]))


def _padded_bounds(region: np.ndarray, width: int, height: int) -> Box:
    """The bounds of `region`'s pixels, padded by PAD_X and PAD_Y, clamped to the frame.

    The clamp is cheap robustness: while EDGE_MARGIN is at least each pad, no
    recurring pixel sits close enough to an edge for a pad to cross it.
    """
    rows = np.flatnonzero(region.any(axis=1))
    cols = np.flatnonzero(region.any(axis=0))
    x0 = max(0, int(cols[0]) - PAD_X)
    y0 = max(0, int(rows[0]) - PAD_Y)
    x1 = min(width, int(cols[-1]) + 1 + PAD_X)
    y1 = min(height, int(rows[-1]) + 1 + PAD_Y)
    return x0, y0, x1 - x0, y1 - y0


def _grown(mask: np.ndarray, radius_y: int, radius_x: int) -> np.ndarray:
    """`mask` dilated by `radius_y` pixels down and up, and `radius_x` across."""
    grown = mask.copy()
    for axis, radius in ((0, radius_y), (1, radius_x)):
        step = grown.copy()
        for shift in range(1, radius + 1):
            step |= np.roll(grown, shift, axis=axis) & _not_wrapped(grown, shift, axis)
            step |= np.roll(grown, -shift, axis=axis) & _not_wrapped(
                grown, -shift, axis
            )
        grown = step
    return grown


def _not_wrapped(mask: np.ndarray, shift: int, axis: int) -> np.ndarray:
    """True wherever np.roll by `shift` along `axis` did not wrap around the edge."""
    keep = np.ones(mask.shape, dtype=bool)
    edge = [slice(None), slice(None)]
    edge[axis] = slice(0, shift) if shift > 0 else slice(shift, None)
    keep[tuple(edge)] = False
    return keep


def _is_stamp_shaped(region: np.ndarray) -> bool:
    """True when `region`'s raw bounds are not a tall vertical strip."""
    rows = np.flatnonzero(region.any(axis=1))
    cols = np.flatnonzero(region.any(axis=0))
    raw_h = int(rows[-1]) - int(rows[0]) + 1
    raw_w = int(cols[-1]) - int(cols[0]) + 1
    return raw_h <= raw_w * MAX_HEIGHT_TO_WIDTH


def _strongest_region(recurring: np.ndarray, votes: np.ndarray) -> np.ndarray | None:
    """The recurring pixels of the stamp-shaped 4-connected region with most votes.

    Growing by GROW_Y and GROW_X first joins a stamp's lines, which sit apart by less
    than a line, and its words, which sit a cell or two apart. Tall vertical regions
    (such as a bright overscan border) are skipped. Returns None if no region qualifies.
    On a tie the region found first in row-major order wins.
    """
    grown = _grown(recurring, GROW_Y, GROW_X)
    seen = np.zeros(grown.shape, dtype=bool)
    best: np.ndarray | None = None
    best_votes = -1
    for y, x in zip(*np.nonzero(recurring), strict=True):
        if seen[y, x]:
            continue
        region = _flood(grown, seen, (int(y), int(x))) & recurring
        if not _is_stamp_shaped(region):
            continue
        total = int(votes[region].sum())
        if total > best_votes:
            best, best_votes = region, total
    return best


def _flood(mask: np.ndarray, seen: np.ndarray, start: tuple[int, int]) -> np.ndarray:
    """The 4-connected region of `mask` holding `start`, marking it in `seen`."""
    region = np.zeros(mask.shape, dtype=bool)
    todo = deque([start])
    seen[start] = True
    height, width = mask.shape
    while todo:
        y, x = todo.popleft()
        region[y, x] = True
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if (
                0 <= ny < height
                and 0 <= nx < width
                and mask[ny, nx]
                and not seen[ny, nx]
            ):
                seen[ny, nx] = True
                todo.append((ny, nx))
    return region


def _slices(box: Box) -> tuple[slice, slice]:
    """The (rows, columns) a box covers; numpy clips them to the array."""
    x, y, w, h = box
    return slice(y, y + h), slice(x, x + w)


def sample_times(duration: float, count: int) -> list[float]:
    """`count` times at the middles of equal slices of the tape, never at its very end."""
    return [duration * (i + 0.5) / count for i in range(count)]


def locate_argv(ffmpeg: str, path: Path, t: float, image: Path) -> list[str]:
    """The ffmpeg call grabbing one grayscale frame at `t` into `image` without overwrite."""
    return [
        ffmpeg, "-v", "error", "-n", "-ss", f"{t:.3f}",
        *cs_probe.input_args(path), "-i", cs_proc.ffmpeg_file(path),
        "-frames:v", "1", "-pix_fmt", "gray",
        cs_proc.ffmpeg_file(image),
    ]  # fmt: skip


def locate_stamp(path: Path, facts: ProbeFacts, scratch: Path) -> StampBox | None:
    """Find the stamp from LOCATE_SAMPLES full frames of `path`, or None when absent.

    A sample ffmpeg wrote no frame for (a seek past the last decodable frame), or one
    that does not decode, is left out, so the shares are of the frames actually seen.
    """
    ffmpeg = cs_proc.require_tool("ffmpeg")
    scratch.mkdir(parents=True, exist_ok=True)
    frames: list[np.ndarray] = []
    for n, t in enumerate(sample_times(facts.duration, LOCATE_SAMPLES), start=1):
        image = scratch / f"locate_{n:02d}.pgm"
        # -n: never overwrite an existing file; a name already present fails the grab.
        # native-input: ffmpeg locate_stamp
        cs_proc.run_bounded(
            locate_argv(ffmpeg, path, t, image),
            LOCATE_TIMEOUT_S,
            memory_limit=LOCATE_MEMORY_LIMIT,
        )
        gray = _read_gray(image)
        if gray is not None:
            frames.append(gray)
    return persistence_box(frames, facts.width, facts.height)


def _read_gray(image: Path) -> np.ndarray | None:
    """The gray frame ffmpeg wrote to `image`, or None when it wrote none or no picture."""
    if not image.is_file():
        return None
    gray = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
    return None if gray is None else np.asarray(gray, dtype=np.uint8)
