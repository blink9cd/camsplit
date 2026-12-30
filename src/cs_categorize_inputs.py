"""Find one clips folder's inputs: its plan, its signals, its splits rows, and its clips.

`load_tape_inputs` reads, and never writes, a clips folder and the files beside its plan.
The plan is the one named, else `plan.json` beside the clips folder; `signals.json` sits
beside the plan. Each clip's span comes from a splits row, never from its index, since
cs_plan renumbers clips on load: from the splits file named, else the one beside the plan
whose rows all name this folder, else, for a folder none names (a cleaned copy), by the
clip's file name across every splits file there. A clip no row names is reported as
unmatched. A row's file cell only selects a clip already in the folder, and its name
part must be a bare name, so an edited splits file cannot point anywhere else.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_cut
import cs_names
import cs_plan
import cs_signals
from cs_categorize_types import ClipSource, TapeInputs
from cs_errors import InputError, UsageError
from cs_evaluate import natural_key

PLAN_NAME, SIGNALS_NAME = "plan.json", "signals.json"
#: Every splits file cut writes beside a plan: splits.csv, splits-2.csv, and so on.
SPLITS_GLOB = f"{cs_cut.SPLITS_STEM}*{cs_cut.SPLITS_SUFFIX}"
#: What a splits file cell's name may not hold: a path separator, climb out, or drive colon.
_UNSAFE = ("/", "\\", "..", ":")
#: Far more clips than any tape holds; a larger index is a damaged cell, not a clip.
MAX_INDEX = 1_000_000
#: The latest a span may end, in seconds: no tape is a week long, and the bound keeps
#: the sample times, the clock text, and the subprocess timeouts a span sets finite.
MAX_SPAN_S = 7 * 24 * 3600
#: How much of a refused cell an error message quotes.
_QUOTE_CHARS = 20
#: The separator between a file cell's folder and its name, as cut writes it.
_CELL_SEPARATOR = "/"
#: Matches `run-01`, `run-02`, ... folders under a tape's work directory.
_RUN_RE: Final = re.compile(r"^run-(\d+)$")


@dataclass(frozen=True)
class SplitsRow:
    """One splits row: the clip's number, its file cell, that cell's name, and its span."""

    index: int
    file: str
    name: str
    start: float
    end: float


# fuzz-target
def safe_name(cell: str) -> str:
    """`cell` when it is a bare file name; InputError when empty or holding a path part."""
    if not cell or any(part in cell for part in _UNSAFE):
        raise InputError(f"a splits file name must be a bare file name, found {cell!r}")
    return cell


def uninert(cell: str) -> str:
    """`cell` as it was before cs_cut.inert_cell quoted a formula's lead."""
    prefix = cs_cut.INERT_PREFIX
    if cell.startswith(prefix) and cell[len(prefix) :].startswith(cs_cut.FORMULA_LEADS):
        return cell[len(prefix) :]
    return cell


def _number[T: (int, float)](cells: dict[str, str], key: str, kind: type[T]) -> T:
    """The cell `key` read as `kind`; InputError naming the column when it is not one."""
    try:
        value = kind(cells[key])
    except ValueError as exc:
        raise InputError(f"{key} is not a number: {cells[key]!r}") from exc
    if isinstance(value, float) and not math.isfinite(value):
        raise InputError(f"{key} must be finite, found {cells[key]!r}")
    return value


def _quoted_index(named: dict[str, str]) -> str:
    """The index cell as an error quotes it: cut short, since a damaged one may be long."""
    cell = named["index"]
    return cell if len(cell) <= _QUOTE_CHARS else cell[:_QUOTE_CHARS] + "..."


def _row(cells: Sequence[str]) -> SplitsRow:
    """One row's cells checked and read; InputError naming the first bad one."""
    if len(cells) != len(cs_cut.SPLITS_COLUMNS):
        expected = len(cs_cut.SPLITS_COLUMNS)
        raise InputError(f"expected {expected} cells, found {len(cells)}")
    named = dict(zip(cs_cut.SPLITS_COLUMNS, map(uninert, cells), strict=True))
    index = _number(named, "index", int)
    start, end = _number(named, "start", float), _number(named, "end", float)
    if not 1 <= index <= MAX_INDEX:
        raise InputError(
            f"index must be from 1 to {MAX_INDEX}, found {_quoted_index(named)}"
        )
    if not 0.0 <= start < end:
        raise InputError(f"the span must run forward from 0 or later: {start} to {end}")
    if end > MAX_SPAN_S:
        raise InputError(
            f"the span must end within a week ({MAX_SPAN_S} s), not at {end}"
        )
    file = named["file"]
    name = safe_name(file.rpartition(_CELL_SEPARATOR)[2])
    return SplitsRow(index, file, name, start, end)


# fuzz-target
def parse_splits(text: str) -> tuple[SplitsRow, ...]:
    """A splits file's rows, under cut's header; InputError naming the first bad row.

    Blank lines are skipped, since a hand edit may leave one.
    """
    try:
        lines = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise InputError(f"not a CSV file: {exc}") from exc
    if not lines or tuple(lines[0]) != cs_cut.SPLITS_COLUMNS:
        raise InputError(f"the header must be {','.join(cs_cut.SPLITS_COLUMNS)}")
    rows: list[SplitsRow] = []
    for number, cells in enumerate(lines[1:], start=2):
        if not cells:
            continue
        try:
            rows.append(_row(cells))
        except InputError as exc:
            raise InputError(f"row {number}: {exc}") from exc
    return tuple(rows)


#: Maximum splits CSV byte size read from disk (4 MiB).
MAX_SPLITS_BYTES: Final = 4 * 1024 * 1024


def read_splits(path: Path) -> tuple[SplitsRow, ...]:
    """The rows of the splits file at `path`; InputError naming it when unreadable or bad."""
    try:
        text = cs_plan.read_regular_bytes(path, max_bytes=MAX_SPLITS_BYTES).decode(
            "utf-8"
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        text = cs_names.error_text(exc)
        raise InputError(f"cannot read splits file {path}: {text}") from exc
    try:
        return parse_splits(text)
    except InputError as exc:
        raise InputError(f"splits file {path}: {exc}") from exc


def _by_name(path: Path, rows: Iterable[SplitsRow]) -> dict[str, SplitsRow]:
    """One splits file's rows keyed by clip file name; InputError for a name given twice."""
    found: dict[str, SplitsRow] = {}
    for row in rows:
        if row.name in found:
            raise InputError(f"splits file {path} names {row.name} twice")
        found[row.name] = row
    return found


def _across_files(
    beside: Path,
    files: Sequence[tuple[Path, tuple[SplitsRow, ...]]],
    names: Iterable[str],
) -> dict[str, SplitsRow]:
    """Each of `names` looked up in every splits file; UsageError for two spans of one."""
    found: dict[str, SplitsRow] = {}
    for name in names:
        for row in (r for _, rows in files for r in rows if r.name == name):
            first = found.setdefault(name, row)
            if (first.start, first.end) != (row.start, row.end):
                raise UsageError(
                    f"{name} has two different spans in the splits files beside "
                    f"{beside}; pass --splits to name the one to use"
                )
    return found


@dataclass(frozen=True)
class _Found:
    """The splits file chosen (None when matched by name), every one read, and the rows."""

    chosen: Path | None
    read: tuple[Path, ...]
    rows: dict[str, SplitsRow]


def _find_rows(
    clips_dir: Path, beside: Path, splits: Path | None, names: Sequence[str]
) -> _Found:
    """The splits rows for `clips_dir`, and which splits files gave them.

    InputError when none was named and none sits beside the plan, since no clip could
    then be matched.
    """
    if splits is not None:
        return _Found(splits, (splits,), _by_name(splits, read_splits(splits)))
    candidates = tuple(sorted(p for p in beside.glob(SPLITS_GLOB) if p.is_file()))
    if not candidates:
        raise InputError(
            f"no splits file beside the plan in {beside}; pass --splits to name one"
        )
    files = [(path, read_splits(path)) for path in candidates]
    prefix = clips_dir.name + _CELL_SEPARATOR
    naming = [
        (path, rows)
        for path, rows in files
        if rows and all(row.file.startswith(prefix) for row in rows)
    ]
    if len(naming) > 1:
        listed = ", ".join(str(path) for path, _ in naming)
        raise UsageError(f"{listed} all name {clips_dir}; pass --splits to choose one")
    if naming:
        path, rows = naming[0]
        return _Found(path, candidates, _by_name(path, rows))
    return _Found(None, candidates, _across_files(beside, files, names))


def clip_files(clips_dir: Path) -> tuple[Path, ...]:
    """The folder's .mp4 regular files in natural name order; InputError if no folder.

    A cut's leftover part file is not a clip: it is one cut could not confirm.
    """
    if not clips_dir.is_dir():
        raise InputError(f"no clips folder at {clips_dir}")
    try:
        entries = list(clips_dir.iterdir())
    except OSError as exc:
        raise InputError(
            f"cannot list clips folder {clips_dir}: {exc.strerror or exc}"
        ) from exc
    found = (
        p
        for p in entries
        if p.suffix.lower() == cs_cut.CLIP_SUFFIX
        and p.is_file()
        and not p.name.startswith(".")
        and not p.name.endswith(cs_cut.PART_SUFFIX)
    )
    return tuple(sorted(found, key=lambda p: natural_key(p.name)))


def _require(path: Path, what: str) -> None:
    """InputError naming `path` when it is not a file."""
    if not path.is_file():
        raise InputError(f"no {what} at {path}")


def _sources(
    plan: cs_plan.Plan, files: Sequence[Path], rows: dict[str, SplitsRow]
) -> tuple[tuple[ClipSource, ...], tuple[Path, ...]]:
    """The clips a row names, in tape order, and the files no row names."""
    clips = [
        ClipSource(
            path=path,
            tape_slug=plan.slug,
            tape_name=plan.tape.name,
            index=row.index,
            start=row.start,
            end=row.end,
            stamp_box=plan.stamp_box,
        )
        for path in files
        if (row := rows.get(path.name)) is not None
    ]
    unmatched = tuple(path for path in files if path.name not in rows)
    return tuple(sorted(clips, key=lambda clip: clip.start)), unmatched


def _latest_signals(run_dir: Path) -> Path:
    """Highest-numbered sibling `run-NN/signals.json`, or `run_dir / signals.json`."""
    default = run_dir / SIGNALS_NAME
    own = _RUN_RE.match(run_dir.name)
    if own is None or not run_dir.parent.is_dir():
        return default
    best_num = int(own.group(1))
    best_path = default
    try:
        siblings = list(run_dir.parent.iterdir())
    except OSError:
        return default
    for entry in siblings:
        match = _RUN_RE.match(entry.name)
        if match is None or entry.is_symlink() or not entry.is_dir():
            continue
        num = int(match.group(1))
        candidate = entry / SIGNALS_NAME
        if num > best_num and not candidate.is_symlink() and candidate.is_file():
            best_num = num
            best_path = candidate
    return best_path


def load_tape_inputs(
    clips_dir: Path,
    *,
    plan: Path | None,
    splits: Path | None,
    use_latest_signals: bool = False,
) -> TapeInputs:
    """Everything categorize reads for `clips_dir`; InputError or UsageError naming why not.

    `plan` and `splits` are the command line's choices, or None to find them. When
    `use_latest_signals` is True, the highest-numbered sibling `run-NN/signals.json`
    beside the plan's run folder is used when one exists.
    """
    # Resolved first, so "." has a real parent and a real name to match splits cells by.
    clips_dir = clips_dir.resolve()
    plan_path = plan.resolve() if plan is not None else clips_dir.parent / PLAN_NAME
    splits = splits.resolve() if splits is not None else None
    _require(plan_path, "plan (pass --plan to name one)")
    signals_path = (
        _latest_signals(plan_path.parent)
        if use_latest_signals
        else plan_path.parent / SIGNALS_NAME
    )
    _require(signals_path, "signals file beside the plan")
    loaded = cs_plan.load_plan(plan_path)
    saved = cs_signals.load_signals(signals_path)
    if saved.tape != loaded.tape:
        raise InputError(f"{signals_path} was read from another tape than {plan_path}")
    files = clip_files(clips_dir)
    found = _find_rows(clips_dir, plan_path.parent, splits, [p.name for p in files])
    clips, unmatched = _sources(loaded, files, found.rows)
    return TapeInputs(
        clips_dir=clips_dir,
        plan_path=plan_path,
        signals_path=signals_path,
        splits_path=found.chosen,
        splits_read=found.read,
        readings=tuple(saved.signals.clock),
        clips=clips,
        unmatched=unmatched,
    )
