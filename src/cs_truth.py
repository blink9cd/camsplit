"""A reviewed boundary list: reading one, checking its tape, and scoring a plan by it.

A reviewed boundary list (`<tape stem>.boundaries.json`, read by `evaluate --truth`)
records, for one tape, each candidate boundary someone judged on the
footage: its span in tape seconds, the verdict (real, not_real, likely, or unsure),
who judged it (self or assisted), and the evidence. It is not `synth`'s ground truth
(`<tape>.truth.json`), which is another file entirely. The layout:

    {"schema": 1, "kind": "camsplit-reviewed-boundaries",
     "tape": {"name": "<file name>", "size": <bytes>, "sha256": "<64 hex>"},
     "entries": [{"start": 12.6, "end": 12.7, "verdict": "real",
                  "judged_by": "assisted", "evidence": "<short text>"}]}

Entries are sorted by start, and an entry's start is at most its end (a point has
both equal). A key this module does not know, on an entry or the list, is ignored, so
a reviewer may keep notes (a superseded verdict, say) beside an entry.

Scoring: a plan's boundaries pair with entries as they do with
hand cuts (cs_match). Recall counts only the real entries matched; a boundary on a
not_real entry is false, one on a likely or unsure entry is doubtful, and one on no entry
is unjudged.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

import cs_area
import cs_match
import cs_plan
from cs_errors import InputError
from cs_json_check import JsonCheck
from cs_types import Boundary

#: The list's `kind` and `schema`, both required to equal these.
KIND = "camsplit-reviewed-boundaries"
FILE_SCHEMA = 1
#: The suffix a list's name takes after the tape's stem, by convention only.
SUFFIX = ".boundaries.json"
#: The verdicts, and the two scoring counts as doubtful, neither real nor false.
REAL, NOT_REAL, LIKELY, UNSURE = "real", "not_real", "likely", "unsure"
VERDICTS = frozenset({REAL, NOT_REAL, LIKELY, UNSURE})
DOUBTFUL = frozenset({LIKELY, UNSURE})
#: Who judged an entry: you, on the footage, or someone or something else for you. The
#: field is recorded, never scored: every judge's verdict counts alike.
SELF, ASSISTED = "self", "assisted"
JUDGES = frozenset({SELF, ASSISTED})
#: The words lists written before `self` and `assisted` carry, each read as its current
#: word on load, so the rest of camsplit sees only the two in JUDGES.
LEGACY_JUDGES: Mapping[str, str] = MappingProxyType(
    {"owner": SELF, "session": ASSISTED}
)
#: What a refused `judged_by` is told: every word read, the legacy ones included.
_LEGACY_READS = ", ".join(f"{old} reads as {new}" for old, new in LEGACY_JUDGES.items())
_JUDGE_RULE = f"judged_by must be {SELF} or {ASSISTED} ({_LEGACY_READS})"
#: The validators a list is read with. A message names no file of its own, since
#: load_truth opens each with the list's path; a SHA-256 may be in either case, as a
#: hand-written list may copy it.
_CHECK = JsonCheck(
    document="the list",
    allows="a reviewed boundary list",
    field="",
    lowercase_hex=False,
)
# Times in the result are rounded to microseconds, as the plan's are.
_TIME_DECIMALS = 6


@dataclass(frozen=True)
class TapeRef:
    """The tape a list was judged on: its file name, size in bytes, and SHA-256."""

    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Entry:
    """One judged candidate: its span in tape seconds, verdict, judge, and evidence."""

    start: float
    end: float
    verdict: str
    judged_by: str
    evidence: str


@dataclass(frozen=True)
class TruthList:
    """A parsed reviewed boundary list; `file` is the name it was read from, if any."""

    tape: TapeRef
    entries: tuple[Entry, ...]
    file: str = ""


@dataclass(frozen=True)
class TruthScore:
    """How a plan's boundaries fall on a list's entries.

    `paired` indexes the entries a boundary matched, of any verdict, and `missed` the
    real entries none matched; `real` counts the real entries. `false`, `doubtful` and
    `unjudged` count boundaries: on a not_real entry, on a likely or unsure one, on none.
    """

    recall: float
    real: int
    paired: tuple[int, ...]
    missed: tuple[int, ...]
    false: int
    doubtful: int
    unjudged: int


@dataclass(frozen=True)
class TruthResult:
    """A list's score, with the file's name and its entries for the report."""

    file: str
    entries: tuple[Entry, ...]
    score: TruthScore


def _parse_tape(value: object) -> TapeRef:
    """The list's `tape` block."""
    tape = _CHECK.as_obj(value, "tape")
    name = _CHECK.get(tape, "name", "tape.")
    size = _CHECK.as_int(_CHECK.get(tape, "size", "tape."), "tape.size")
    digest = _CHECK.as_sha256(_CHECK.get(tape, "sha256", "tape."), "tape.sha256")
    if not isinstance(name, str) or not name:
        raise _CHECK.fail("tape.name", "must be a non-empty string")
    return TapeRef(name, size, digest.lower())


def _parse_entry(value: object, number: int) -> Entry:
    """Entry `number` (counted from 1) of the list."""
    where = f"entry {number}"
    doc, pre = _CHECK.as_obj(value, where), f"{where}: "
    start = _CHECK.as_time(_CHECK.get(doc, "start", pre), pre + "start")
    end = _CHECK.as_time(_CHECK.get(doc, "end", pre), pre + "end")
    verdict, judge = _CHECK.get(doc, "verdict", pre), _CHECK.get(doc, "judged_by", pre)
    evidence = _CHECK.as_str(_CHECK.get(doc, "evidence", pre), pre + "evidence")
    if start > end:
        raise InputError(f"{where}: start is after its end")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise InputError(
            f"{where}: unknown verdict {verdict!r} (one of {', '.join(sorted(VERDICTS))})"
        )
    judge = _current_judge(judge, where)
    return Entry(start, end, verdict, judge, evidence)


def _current_judge(value: object, where: str) -> str:
    """An entry's `judged_by` as a word in JUDGES, a legacy word read as its current one."""
    if isinstance(value, str):
        value = LEGACY_JUDGES.get(value, value)
    if not isinstance(value, str) or value not in JUDGES:
        raise InputError(f"{where}: {_JUDGE_RULE}")
    return value


def _parse_entries(value: object) -> tuple[Entry, ...]:
    """The list's entries, each checked, and checked to be sorted by start."""
    items = _CHECK.as_list(value, "entries")
    entries = tuple(_parse_entry(item, n) for n, item in enumerate(items, start=1))
    for n, (a, b) in enumerate(zip(entries, entries[1:], strict=False), start=1):
        if b.start < a.start:
            raise InputError(f"entry {n + 1} starts before entry {n}")
    return entries


# fuzz-target
def parse_truth(text: str) -> TruthList:
    """Parse a reviewed boundary list's text; InputError names the first problem."""
    doc = _CHECK.load_object(text, "the list")
    kind, schema = _CHECK.get(doc, "kind", ""), _CHECK.get(doc, "schema", "")
    if kind != KIND:
        raise InputError(f"kind must be {KIND!r}, not {kind!r}")
    if isinstance(schema, bool) or schema != FILE_SCHEMA:
        raise InputError(f"schema must be {FILE_SCHEMA}, not {schema!r}")
    tape = _parse_tape(_CHECK.get(doc, "tape", ""))
    return TruthList(tape, _parse_entries(_CHECK.get(doc, "entries", "")))


#: Maximum reviewed boundary list byte size read from disk (4 MiB).
MAX_TRUTH_BYTES: Final = 4 * 1024 * 1024


def load_truth(path: Path) -> TruthList:
    """Read and parse the list at `path`; InputError (exit 2) names the file."""
    try:
        text = cs_plan.read_regular_bytes(path, max_bytes=MAX_TRUTH_BYTES).decode(
            "utf-8"
        )
    except UnicodeDecodeError as exc:
        raise InputError(f"truth file {path} is not UTF-8 text") from exc
    except OSError as exc:
        raise InputError(
            f"cannot read truth file {path}: {exc.strerror or exc}"
        ) from exc
    except ValueError as exc:
        raise InputError(f"cannot read truth file {path}: {exc}") from exc
    try:
        parsed = parse_truth(text)
    except InputError as exc:
        raise InputError(f"truth file {path}: {exc}") from exc
    return dataclasses.replace(parsed, file=path.name)


def check_tape(
    truth: TruthList, path: Path, tape: Path, tape_print: cs_area.InputPrint
) -> None:
    """Refuse (InputError) a list whose tape's size or SHA-256 is not `tape`'s.

    `tape_print` is the fingerprint the run already took of the tape, to prove it
    unchanged, so the tape is hashed once. The name is not compared: a renamed tape is the
    same tape.
    """
    want = truth.tape
    if tape_print.size != want.size:
        raise InputError(
            f"truth file {path} is for another tape: {tape} is {tape_print.size} "
            f"bytes, the list's tape {want.size}"
        )
    if tape_print.sha256 != want.sha256:
        raise InputError(
            f"truth file {path} is for another tape: the SHA-256 of {tape} differs "
            "from the list's"
        )


def score_truth(
    entries: Sequence[Entry], boundaries: Sequence[Boundary], tolerance: float
) -> TruthScore:
    """Pair `boundaries` with `entries` (cs_match) and score them.

    Real and not-real entries count; doubtful ones are counted apart.
    """
    pairs = cs_match.pair_nearest(
        [(e.start, e.end) for e in entries], boundaries, tolerance
    )
    real = [i for i, e in enumerate(entries) if e.verdict == REAL]
    missed = tuple(i for i in real if i not in pairs)
    verdicts = [entries[i].verdict for i in pairs]
    return TruthScore(
        recall=(len(real) - len(missed)) / len(real) if real else 1.0,
        real=len(real),
        paired=tuple(sorted(pairs)),
        missed=missed,
        false=verdicts.count(NOT_REAL),
        doubtful=sum(v in DOUBTFUL for v in verdicts),
        unjudged=len(boundaries) - len(pairs),
    )


def truth_lines(result: TruthResult) -> list[str]:
    """The lines `evaluate` prints for a list: its recall, each miss, the counts."""
    s = result.score
    lines = [
        f"truth list {result.file}: recall {s.recall:.2f} "
        f"({s.real - len(s.missed)} of {s.real} real entries matched)"
    ]
    lines += [
        f"missed real entry at {result.entries[i].start:.3f}-{result.entries[i].end:.3f} s"
        for i in s.missed
    ]
    lines.append(
        f"false boundaries: {s.false}, doubtful: {s.doubtful}, unjudged: {s.unjudged}"
    )
    return lines


def truth_doc(result: TruthResult) -> dict[str, object]:
    """The `truth` block of evaluate.json, in the layout camsplit.md documents."""
    s = result.score
    return {
        "file": result.file,
        "recall": s.recall,
        "real": s.real,
        "matched": s.real - len(s.missed),
        "false": s.false,
        "doubtful": s.doubtful,
        "unjudged": s.unjudged,
        "entries": [
            {
                "start": round(e.start, _TIME_DECIMALS),
                "end": round(e.end, _TIME_DECIMALS),
                "verdict": e.verdict,
                "matched": i in s.paired,
            }
            for i, e in enumerate(result.entries)
        ],
    }
