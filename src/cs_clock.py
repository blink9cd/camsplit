"""Read a tape's burned-in date stamp at READ_FPS, by the glyphs of the tape's own stamp.

`read_clock` streams the located stamp's box at source resolution, keeps the crops that
show the stamp, and cuts each text line into fixed-pitch cells (cs_glyphs). It labels
cells from tesseract reads of up to cs_bootstrap.BOOTSTRAP_MAX crops, every line image in
one call over a list file, trains templates on them, decodes every crop, then retrains
twice from lines a neighboring crop confirms and decodes again. When the bootstrap is
too thin to train on, the tesseract reads are the readings. `read_crops` is that reader
with the OCR passed in, so it runs without tesseract.

Line images, the list file, and the run's `clock.log` (which reader ran, and why) go to a
scratch folder the caller names (`run-NN/.scratch/clock`). Every scratch file is created
exclusively and none is ever deleted. ffmpeg and tesseract must be on PATH; a missing one
raises MissingToolError naming it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

import numpy as np

import cs_bits
import cs_bootstrap
import cs_clock_fallback
import cs_frames
import cs_glyphs
import cs_glyphs_verify
import cs_locate
import cs_proc
from cs_errors import ProcessError, UsageError
from cs_stamp import DateOrder, LineKind, StampParse, combine, line_match, parse_line
from cs_stamp import tape_order
from cs_types import ClockReading, ProbeFacts, StampBox

#: Stamp crops read per second of tape (so a 1.2 s clip gets two readings).
READ_FPS = 2.0
#: The one tesseract call over every line image gets at least this, or the tape's length.
READ_TIMEOUT_MIN_S = 300.0
#: What tesseract may read: the stamps' characters, and a space, without which
#: tesseract 5 runs a line's words together ("JUN141997").
OCR_WHITELIST = "0123456789:.-ABCDEFGJLMNOPRSTUVY "
#: The memory tesseract's process tree may use: far over what it needs, so only a runaway
#: trips it. Measured over cs_synth stamp lines on tesseract 5.5: 42 to 43 MiB reading 100
#: or 1,500 lines (cs_bootstrap.BOOTSTRAP_MAX) plainly, 444 to 471 MiB under guard malloc,
#: which stress campaigns run it under and which costs a page per allocation.
OCR_MEMORY_LIMIT = 2 << 30
#: Rounds of retraining from neighbor-confirmed lines after the first decode.
RETRAIN_ROUNDS = 2
#: The run's clock log, inside the scratch folder.
LOG_NAME = "clock.log"

#: An OCR: the texts of line images, one per image, in order.
Ocr = Callable[[Sequence[np.ndarray]], list[str]]

_PGM_MAXVAL = 255
# A PGM is one plane: rows by columns.
_IMAGE_DIMS = 2
_LIST_NAME = "crop_list.txt"
# Each crop's cells, line by line: crops[i][line] is a (cells, rows, cols) array.
_Cells = list[list[np.ndarray]]
_Lines = Sequence[str | None]


@dataclass(frozen=True)
class Layout:
    """Where a stamp's cells sit: each crop's drift, the lines, the pitch, each line's phase."""

    lags: tuple[int, ...]
    spans: tuple[tuple[int, int], ...]
    pitch: float
    phases: tuple[float, ...]


def write_pgm(path: Path, gray: np.ndarray) -> None:
    """Write a 2-D uint8 image as a binary (P5) PGM; never overwrites an existing file."""
    if gray.ndim != _IMAGE_DIMS or gray.dtype != np.uint8:
        raise UsageError(
            f"a PGM needs a 2-D uint8 image, not {gray.dtype} {gray.shape}"
        )
    rows, cols = gray.shape
    header = f"P5\n{cols} {rows}\n{_PGM_MAXVAL}\n".encode("ascii")
    with open(path, "xb") as f:
        f.write(header + np.ascontiguousarray(gray).tobytes())


def split_pages(stdout: str) -> list[str]:
    """Split tesseract's multi-image text output into one string per image.

    tesseract puts a form feed between pages, so page N stays reading N however many
    pages before it read as nothing.
    """
    return stdout.split("\f")


def on_screen_flags(grays: Sequence[np.ndarray]) -> list[bool]:
    """Which crops show the stamp: their strokes light half the box's steady strokes.

    Steady strokes are pixels that are strokes (cs_locate.stroke_map) in at least
    cs_locate.STEADY_MIN of the crops, or, for a stamp shown less often, RECUR_MIN.
    Strokes are counted as the crops are read, and each crop's are kept packed
    (cs_bits), so a two-hour tape's stroke maps never sit in memory as one array.
    """
    if not grays:
        return []
    # The smallest unsigned type that holds the crop count: uint16 up to nine hours.
    count = np.zeros(grays[0].shape, np.min_scalar_type(len(grays)))
    packed = cs_bits.packed_stack(_counted_strokes(grays, count))
    share = count / len(grays)
    steady = share >= cs_locate.STEADY_MIN
    if not steady.any():
        steady = share >= cs_locate.RECUR_MIN
    if not steady.any():
        steady = cs_clock_fallback.window_steady(packed, min_share=cs_locate.STEADY_MIN)
    return [
        cs_glyphs.on_screen(s, steady, max_lag=cs_glyphs.ALIGN_MAX_LAG) for s in packed
    ]


def _counted_strokes(
    grays: Iterable[np.ndarray], count: np.ndarray
) -> Iterator[np.ndarray]:
    """Each crop's stroke map in turn, each added into `count` as it is made."""
    for gray in grays:
        stroke = cs_locate.stroke_map(gray)
        np.add(count, stroke, out=count)
        yield stroke


def stamp_layout(masks: Sequence[np.ndarray]) -> Layout | None:
    """The cells' layout from the on-screen crops' ink masks, or None with no text line.

    Masks are aligned for drift before the lines, the pitch, and the phases are measured.
    A line holding no glyph is left out; a pitch found means some line holds one. Each
    shifted mask is made when it is read, so no list of them is ever held.
    """
    lags = cs_glyphs.align_shifts(masks)
    shifted = cs_bits.Lazy(
        len(masks), lambda k: cs_glyphs.shift_mask(masks[k], lags[k])
    )
    spans = cs_glyphs.line_spans(shifted)
    try:
        pitch = cs_glyphs.joint_pitch(shifted, spans)
    except ValueError:
        return None
    kept: list[tuple[tuple[int, int], float]] = []
    for span in spans:
        try:
            kept.append((span, cs_glyphs.line_phase(shifted, span, pitch)))
        except ValueError:
            continue
    return Layout(
        tuple(lags), tuple(s for s, _ in kept), pitch, tuple(p for _, p in kept)
    )


def crop_cells(mask: np.ndarray, lag: int, layout: Layout) -> list[np.ndarray]:
    """One crop's cells per line, its drift removed, kept as uint8 to save memory."""
    shifted = cs_glyphs.shift_mask(mask, lag)
    return [
        cs_glyphs.line_cells(shifted, span, layout.pitch, phase).astype(np.uint8)
        for span, phase in zip(layout.spans, layout.phases, strict=True)
    ]


def _parses(kind: LineKind, order: DateOrder, text: str) -> bool:
    """Whether a decoded line, blank edge cells stripped, parses as its kind."""
    return line_match(text.strip(), kind, order, full_clock=True) is not None


def decode_all(
    model: cs_glyphs.GlyphModel,
    crops: _Cells,
    kinds: Sequence[LineKind | None],
    order: DateOrder,
) -> list[list[str | None]]:
    """Every crop's lines decoded; None for a void line or one with no kind."""
    checks = [None if k is None else partial(_parses, k, order) for k in kinds]
    return [
        [
            None if check is None else cs_glyphs.decode_line(model, n, cells, check)
            for n, (cells, check) in enumerate(zip(lines, checks, strict=True))
        ]
        for lines in crops
    ]


def _reading(
    t: float, lines: _Lines, kinds: Sequence[LineKind | None], order: DateOrder
) -> ClockReading:
    """One reading: the day from the date line, the clock from the time line."""
    stripped = ["" if line is None else line.strip() for line in lines]
    day = clock = None
    for text, kind in zip(stripped, kinds, strict=False):
        if kind == "date" and day is None:
            day = parse_line(text, kind, order).day
        elif kind == "time" and clock is None:
            clock = parse_line(text, kind, order).clock
    text = "\n".join(stripped)
    return ClockReading(
        t=t,
        stamp=combine(StampParse(day, clock)),
        text=text if text.strip() else "",
        day=day,
    )


def _readings(
    times: Sequence[float],
    lines: Mapping[int, _Lines],
    kinds: Sequence[LineKind | None],
    order: DateOrder,
) -> tuple[ClockReading, ...]:
    """One reading per crop; a crop with no lines read is a blank reading."""
    return tuple(
        _reading(t, lines.get(i, ()), kinds, order) for i, t in enumerate(times)
    )


@dataclass(frozen=True)
class _Bootstrap:
    """What the OCR reads of the sampled on-screen crops give the reader.

    `on` lists the on-screen crops' indices, and `cells[k]` is on-screen crop k's
    cells per line; `sample` and `reads` are the crops OCR read, and what it read.
    """

    on: list[int]
    cells: _Cells
    sample: list[int]
    reads: list[tuple[str, ...]]
    order: DateOrder
    kinds: tuple[LineKind | None, ...]
    labeled: cs_bootstrap.TrainingSet


def _bootstrap(
    on: list[int],
    grays: Sequence[np.ndarray],
    masks: Sequence[np.ndarray],
    layout: Layout,
    ocr: Ocr,
    level: float,
) -> _Bootstrap:
    """Cut the on-screen crops' masks into cells, read a sample by OCR, label its cells.

    `masks[k]` is on-screen crop k's ink mask, `grays` every crop's picture.
    """
    cells = [
        crop_cells(m, lag, layout) for m, lag in zip(masks, layout.lags, strict=True)
    ]
    sample = cs_bootstrap.sample_indices(len(on))
    reads = cs_clock_fallback.ocr_reads(
        ocr, [grays[on[k]] for k in sample], layout.spans, level
    )
    order = tape_order(text for read in reads for text in read)
    kinds = cs_bootstrap.line_kinds(reads, len(layout.spans), order)
    labeled = cs_bootstrap.bootstrap_set(
        [cells[k] for k in sample], reads, kinds, order
    )
    return _Bootstrap(on, cells, sample, reads, order, kinds, labeled)


def _decode(
    boot: _Bootstrap, model: cs_glyphs.GlyphModel, pins: Mapping[tuple[int, int], str]
) -> list[list[str | None]]:
    """Every on-screen crop decoded, each pinned (crop, line) set to its OCR labels."""
    decoded = decode_all(model, boot.cells, boot.kinds, boot.order)
    for (crop, line), text in pins.items():
        decoded[crop][line] = text
    return decoded


def _train_and_decode(
    boot: _Bootstrap, times: Sequence[float], log: list[str]
) -> tuple[list[list[str | None]], DateOrder]:
    """Decode with templates from the bootstrap, retrain from agreeing lines; the order.

    Lines no template can read (cs_bootstrap.pinned_lines) are kept as OCR read them
    after every decode. A round with no agreeing line, or one whose model would lose a
    character the model before it had (`_retrained`), keeps the model it has and ends
    the retraining: the next round would see the same decode again.
    """
    found = boot.labeled
    boot_model = cs_glyphs.train(found.cells, found.labels, found.positions)
    missing = {ch for ch in found.labels if ch != cs_glyphs.BLANK} - set(
        boot_model.labels
    )
    pins = {
        (boot.sample[k], line): text
        for (k, line), text in cs_bootstrap.pinned_lines(found, missing).items()
    }
    untrained = set(cs_bootstrap.untrained(found.labels)) | missing
    # Counts only: the characters themselves are a fragment of stamp text.
    log += [
        f"untrained characters: {len(untrained)}",
        f"lines kept as tesseract read them: {len(pins)}",
    ]
    model = boot_model
    decoded = _decode(boot, model, pins)
    rounds = 0
    while rounds < RETRAIN_ROUNDS:
        better = _retrained(boot, times, decoded, model, boot_model)
        if better is None:
            break
        model = better
        decoded = _decode(boot, model, pins)
        rounds += 1
    log.append(f"reader: templates, retrain rounds: {rounds}")
    return _in_tape_order(boot, model, pins, decoded)


def _in_tape_order(
    boot: _Bootstrap,
    model: cs_glyphs.GlyphModel,
    pins: Mapping[tuple[int, int], str],
    decoded: list[list[str | None]],
) -> tuple[list[list[str | None]], DateOrder]:
    """The decode and the tape's date order, `tape_order` over the decoded lines.

    Every decode so far checked that its lines parse in the order of the OCR reads; when
    the decoded lines show another, every crop is decoded once more in that order.
    """
    order = tape_order(line for lines in decoded for line in lines if line is not None)
    if order != boot.order:
        decoded = _decode(replace(boot, order=order), model, pins)
    return decoded, order


def _retrained(
    boot: _Bootstrap,
    times: Sequence[float],
    decoded: list[list[str | None]],
    model: cs_glyphs.GlyphModel,
    boot_model: cs_glyphs.GlyphModel,
) -> cs_glyphs.GlyphModel | None:
    """A bootstrap-anchored model from neighbor-confirmed lines, or None to keep `model`."""
    again = cs_bootstrap.retrain_set(times, boot.cells, decoded, boot.kinds, boot.order)
    return cs_glyphs_verify.retrain_anchored(boot.labeled, again, model, boot_model)


def _kinds_text(kinds: Sequence[LineKind | None]) -> str:
    """The line kinds for the log, top line first."""
    return ", ".join(kind or "none" for kind in kinds)


def _blank(
    times: Sequence[float], log: list[str], why: str
) -> tuple[tuple[ClockReading, ...], str]:
    """Blank readings for every crop, and the log with why nothing was read."""
    log.append(why)
    return _readings(times, {}, (), "mdy"), "\n".join(log)


def _read_bootstrapped(
    times: Sequence[float],
    grays: Sequence[np.ndarray],
    layout: Layout,
    level: float,
    ocr: Ocr,
    boot: _Bootstrap,
    log: list[str],
) -> tuple[ClockReading, ...]:
    """The readings by templates, or by the OCR reads when too few labels train them."""
    log += [
        f"bootstrap reads: {len(boot.sample)}",
        f"line kinds: {_kinds_text(boot.kinds)}",
    ]
    log.append(f"labeled lines: {len(boot.labeled.lines)}")
    reasons = cs_bootstrap.fallback_reasons(boot.labeled, boot.kinds)
    if reasons:
        log.append(f"reader: tesseract fallback, too few labels: {', '.join(reasons)}")
        read = {boot.on[k]: r for k, r in zip(boot.sample, boot.reads, strict=True)}
        return _readings(times, read, boot.kinds, boot.order)
    decoded, order = _train_and_decode(boot, [times[i] for i in boot.on], log)
    sampled = cs_clock_fallback.fill_unreadable(
        decoded, boot.on, grays, layout.spans, level, boot.kinds, order, ocr,
        skip=boot.sample,
        existing_reads=dict(zip(boot.sample, boot.reads, strict=True)),
    )  # fmt: skip
    if sampled:
        log.append(f"unreadable fallback reads: {sampled}")
    return _readings(times, dict(zip(boot.on, decoded, strict=True)), boot.kinds, order)


def read_crops(
    times: Sequence[float], grays: Sequence[np.ndarray], level: float, ocr: Ocr
) -> tuple[tuple[ClockReading, ...], str]:
    """One reading per crop of the stamp's box, and the run's clock log as text.

    `times[i]` is crop i's t, `grays[i]` its gray picture, `level` the stamp's ink gray.
    """
    log = [f"crops: {len(grays)}"]
    on = [i for i, flag in enumerate(on_screen_flags(grays)) if flag]
    log.append(f"on screen: {len(on)}")
    if not on:
        return _blank(times, log, "no crop shows the stamp")
    masks = cs_bits.packed_stack(
        cs_glyphs.band_mask(cs_glyphs.row_blend(grays[i]), level) for i in on
    )
    layout = stamp_layout(masks)
    if layout is None:
        return _blank(times, log, "no text line in the stamp")
    boot = _bootstrap(on, grays, masks, layout, ocr, level)
    readings = _read_bootstrapped(times, grays, layout, level, ocr, boot, log)
    return readings, "\n".join(log)


def read_clock(
    path: Path, facts: ProbeFacts, box: StampBox, scratch: Path
) -> tuple[ClockReading, ...]:
    """One ClockReading per READ_FPS crop of `box`, at the t iter_planes streamed it at.

    The t is never recomputed here: iter_planes owns the slot timing. The
    run's clock log is written to LOG_NAME in `scratch`.
    """
    tesseract = cs_proc.require_tool("tesseract")
    scratch.mkdir(parents=True, exist_ok=True)
    times, grays = _stream_crops(path, facts, box)
    timeout = cs_proc.cap_timeout(max(READ_TIMEOUT_MIN_S, facts.duration))
    ocr = cs_clock_fallback.ScratchOcr(
        scratch, lambda folder, images: _tesseract(tesseract, folder, timeout, images)
    )
    readings, log = read_crops(times, grays, box.level, ocr)
    with open(scratch / LOG_NAME, "x", encoding="utf-8", newline="\n") as f:
        f.write(log + "\n")
    return readings


def _stream_crops(
    path: Path, facts: ProbeFacts, box: StampBox
) -> tuple[list[float], list[np.ndarray]]:
    """The box at READ_FPS and source resolution, gray: each crop's t and picture."""
    timeout = cs_proc.cap_timeout(
        max(
            cs_frames.MIN_STREAM_TIMEOUT_S,
            facts.duration * cs_frames.STREAM_TIMEOUT_PER_SECOND,
        )
    )
    times: list[float] = []
    grays: list[np.ndarray] = []
    for t, gray in cs_frames.iter_planes(
        path, fps=READ_FPS, width=box.w, height=box.h, pix_fmt="gray",
        crop=(box.w, box.h, box.x, box.y), timeout=timeout,
    ):  # fmt: skip
        times.append(t)
        grays.append(gray)
    return times, grays


def _tesseract(
    tesseract: str, scratch: Path, timeout: float, images: Sequence[np.ndarray]
) -> list[str]:
    """Read every line image in one tesseract call over a list file, one line each."""
    if "\n" in str(scratch) or "\r" in str(scratch):
        raise UsageError(f"scratch path cannot contain newlines: {scratch!r}")
    paths = []
    for n, image in enumerate(images, start=1):
        paths.append(scratch / f"line_{n:06d}.pgm")
        write_pgm(paths[-1], image)
    list_file = scratch / _LIST_NAME
    with open(list_file, "x", encoding="utf-8", newline="\n") as f:
        f.write("".join(f"{p}\n" for p in paths))
    argv = ocr_argv(tesseract, str(list_file))
    done = cs_proc.run_bounded(argv, timeout, memory_limit=OCR_MEMORY_LIMIT)
    pages = _pages_for(split_pages(done.stdout), len(paths))
    return [page.strip() for page in pages]


def ocr_argv(tesseract: str, source: str) -> list[str]:
    """The tesseract call reading `source`, an image or a list of them, a line each."""
    safe_source = f"./{source}" if source.startswith("-") else source
    return [
        tesseract, safe_source, "stdout", "--psm", "7",
        "-c", f"tessedit_char_whitelist={OCR_WHITELIST}",
    ]  # fmt: skip


def _pages_for(pages: list[str], crops: int) -> list[str]:
    """The pages, one per image, or ProcessError when tesseract's count does not match.

    One extra blank page is dropped: a tesseract that ends its last page with a form feed
    too leaves an empty string after it.
    """
    if len(pages) == crops + 1 and not pages[-1].strip():
        pages = pages[:-1]
    if len(pages) != crops:
        raise ProcessError(f"tesseract returned {len(pages)} pages for {crops} crops")
    return pages
