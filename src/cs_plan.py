"""The plan file: what `analyze` decided for one tape, hand-editable, and what `cut` applies.

`save_plan` publishes a fresh plan.json and never writes over an existing file;
`load_plan` reads one back and validates every field, because you may have edited
it by hand (deleted a clip, moved an end). Clips are renumbered in start order on load, so
a deleted clip leaves no hole. `check_plan_matches` refuses a plan made for a different
tape before anything is cut.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, get_args

import cs_plan_check as chk
from cs_clips import CLIP_FLAGS
from cs_errors import InputError, UsageError
from cs_publish import publish_bytes
from cs_types import (
    Boundary,
    BoundaryKind,
    Confidence,
    Decision,
    Dropped,
    ProbeFacts,
    Rejected,
)

SCHEMA_VERSION = 1
# How much of the tape's head is hashed: enough to tell two tapes apart, small enough that
# identifying a tape of many gigabytes costs a fraction of a second.
HEAD_HASH_BYTES = 16 * 1024 * 1024
# The read size while hashing, so a large head is never held in memory at once.
_READ_CHUNK = 1024 * 1024
#: Maximum plan.json byte size read from disk (16 MiB).
MAX_PLAN_BYTES: Final = 16 * 1024 * 1024
#: Chunk size for bounded file reads.
_BOUNDED_CHUNK_BYTES: Final = 64 * 1024
# Text to the Literal it names, so a checked lookup yields the Literal type itself.
_KINDS: dict[str, BoundaryKind] = {k: k for k in get_args(BoundaryKind)}
_CONFIDENCES: dict[str, Confidence] = {c: c for c in get_args(Confidence)}
# The keys each object in plan.json may hold; `settings` is free-form and is not listed.
_TOP_KEYS = (
    "schema",
    "tool_version",
    "tape",
    "slug",
    "stamp_box",
    "settings",
    "boundaries",
    "rejected",
    "dropped",
    "clips",
)
_TAPE_KEYS = ("name", "size", "duration", "head_sha256")
_BOUNDARY_KEYS = ("start", "end", "kind", "confidence", "reason")
_REJECTED_KEYS = ("t", "reason")
_DROPPED_KEYS = ("start", "end", "reason")
_CLIP_KEYS = ("index", "start", "end", "trim_head", "trim_tail", "flags", "first_stamp")

type _Doc = chk.Doc
type _ItemParser[T] = Callable[[_Doc, str, float], T]


@dataclass(frozen=True)
class TapeId:
    """What identifies a tape: its file name, size, duration, and the hash of its head."""

    name: str
    size: int
    duration: float
    head_sha256: str


@dataclass(frozen=True)
class PlanClip:
    """One clip as plan.json holds it; its first stamp is ISO text or None."""

    index: int
    start: float
    end: float
    flags: tuple[str, ...]
    first_stamp: str | None
    trim_head: float = 0.0
    trim_tail: float = 0.0


@dataclass(frozen=True)
class Plan:
    """A whole plan.json: the tape, the stamp box, the settings, and the decision."""

    tape: TapeId
    slug: str
    stamp_box: tuple[int, int, int, int] | None
    settings: dict[str, object] = field(hash=False)
    boundaries: tuple[Boundary, ...]
    rejected: tuple[Rejected, ...]
    clips: tuple[PlanClip, ...]
    tool_version: str
    # After tool_version and defaulted: a plan may hold no dropped spans at all.
    dropped: tuple[Dropped, ...] = ()


def tape_id(path: Path, facts: ProbeFacts) -> TapeId:
    """Identify the tape at `path`, reading it only; `facts` supplies its duration."""
    return TapeId(path.name, path.stat().st_size, facts.duration, _head_sha256(path))


def tape_matches_file(recorded: TapeId, path: Path) -> bool:
    """True when `path` is a regular file with the same name, size, and head SHA-256."""
    if not path.is_file():
        return False
    return (
        recorded.name == path.name
        and recorded.size == path.stat().st_size
        and recorded.head_sha256 == _head_sha256(path)
    )


def _head_sha256(path: Path) -> str:
    """The SHA-256 of the first HEAD_HASH_BYTES of `path`, or all of it if shorter."""
    digest = hashlib.sha256()
    left = HEAD_HASH_BYTES
    with path.open("rb") as handle:
        while left > 0:
            chunk = handle.read(min(_READ_CHUNK, left))
            if not chunk:
                break
            digest.update(chunk)
            left -= len(chunk)
    return digest.hexdigest()


def build_plan(
    tape: TapeId,
    slug: str,
    box: tuple[int, int, int, int] | None,
    decision: Decision,
    settings: dict[str, object],
    tool_version: str,
) -> Plan:
    """Assemble the Plan for one tape from analyze's decision and the settings it used."""
    ordered = sorted(decision.clips, key=lambda c: (c.start, c.end))
    clips = tuple(
        PlanClip(
            index=idx,
            start=c.start,
            end=c.end,
            flags=c.flags,
            first_stamp=None
            if c.first_stamp is None
            else chk.format_stamp(c.first_stamp),
            trim_head=c.trim_head,
            trim_tail=c.trim_tail,
        )
        for idx, c in enumerate(ordered, start=1)
    )
    return Plan(
        tape,
        slug,
        box,
        settings,
        decision.boundaries,
        decision.rejected,
        clips,
        tool_version,
        decision.dropped,
    )


def write_json_atomic(path: Path, data: object) -> None:
    """Publish `data` as JSON at `path`, whole or not at all, never over an existing file.

    The data is serialized before any file is opened; cs_publish does the rest and raises
    FileExistsError when the name is taken.
    """
    publish_bytes(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"))


def save_plan(path: Path, plan: Plan) -> None:
    """Write `plan` to `path`; raise UsageError if `path` exists, since nothing is overwritten."""
    try:
        write_json_atomic(path, plan_to_doc(plan))
    except FileExistsError as exc:
        raise UsageError(f"{path} already exists; a plan is never overwritten") from exc


def plan_to_doc(plan: Plan) -> _Doc:
    """The JSON document for `plan`, in the layout camsplit.md documents."""
    t = plan.tape
    return {
        "schema": SCHEMA_VERSION,
        "tool_version": plan.tool_version,
        "tape": {
            "name": t.name,
            "size": t.size,
            "duration": t.duration,
            "head_sha256": t.head_sha256,
        },
        "slug": plan.slug,
        "stamp_box": None if plan.stamp_box is None else list(plan.stamp_box),
        "settings": plan.settings,
        "boundaries": [
            {
                "start": b.start,
                "end": b.end,
                "kind": b.kind,
                "confidence": b.confidence,
                "reason": b.reason,
            }
            for b in plan.boundaries
        ],
        "rejected": [{"t": r.t, "reason": r.reason} for r in plan.rejected],
        "dropped": [
            {"start": d.start, "end": d.end, "reason": d.reason} for d in plan.dropped
        ],
        "clips": [
            _clip_doc(_with_index(c, idx))
            for idx, c in enumerate(
                sorted(plan.clips, key=lambda c: (c.start, c.end)), start=1
            )
        ],
    }


def _clip_doc(clip: PlanClip) -> _Doc:
    """One clip's JSON object."""
    return {
        "index": clip.index,
        "start": clip.start,
        "end": clip.end,
        "trim_head": clip.trim_head,
        "trim_tail": clip.trim_tail,
        "flags": list(clip.flags),
        "first_stamp": clip.first_stamp,
    }


def read_regular_bytes(path: Path, *, max_bytes: int) -> bytes:
    """Read a regular, non-symlinked file at *path* up to *max_bytes* bytes.

    Refuses symlinks, Windows reparse points, and non-regular files via ``lstat`` up
    front, opens with ``O_NOFOLLOW`` and ``O_NONBLOCK`` where available, verifies the open
    descriptor is a regular file via ``fstat`` (and matches ``lstat`` identity when
    ``O_NOFOLLOW`` is absent), and refuses files larger than *max_bytes*.
    """
    linfo = os.lstat(path)
    reparse = bool(
        getattr(linfo, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )
    if stat.S_ISLNK(linfo.st_mode) or reparse:
        raise OSError(errno.ELOOP, "symbolic link not followed", str(path))
    if not stat.S_ISREG(linfo.st_mode):
        raise OSError(errno.EINVAL, "not a regular file", str(path))
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    flags = (
        os.O_RDONLY
        | no_follow
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        if not no_follow and (
            linfo.st_ino == 0
            or info.st_ino == 0
            or (linfo.st_dev, linfo.st_ino) != (info.st_dev, info.st_ino)
        ):
            raise OSError(errno.ELOOP, "file changed during open", str(path))
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(_BOUNDED_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > max_bytes:
        raise ValueError(f"{path.name} exceeds {max_bytes} bytes")
    return data


def load_plan(path: Path) -> Plan:
    """Read and validate the plan at `path` with O_NOFOLLOW and a byte cap."""
    try:
        text = read_regular_bytes(path, max_bytes=MAX_PLAN_BYTES).decode("utf-8")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read plan {path}: {exc}") from exc
    return plan_from_text(text)


# fuzz-target
def plan_from_text(text: str) -> Plan:
    """Parse and validate plan.json's text; raise InputError naming the first bad field."""
    doc = chk.load_json_object(text)
    chk.check_keys(doc, _TOP_KEYS, "")
    schema = chk.get(doc, "schema", "")
    if isinstance(schema, bool) or schema != SCHEMA_VERSION:
        raise InputError(f"schema must be {SCHEMA_VERSION}, found {schema!r}")
    tape = _parse_tape(chk.as_obj(chk.get(doc, "tape", ""), "tape"))
    return Plan(
        tape=tape,
        slug=chk.as_slug(chk.get(doc, "slug", "")),
        stamp_box=chk.as_box(chk.get(doc, "stamp_box", "")),
        settings=chk.as_obj(chk.get(doc, "settings", ""), "settings"),
        boundaries=tuple(_parse_items(doc, "boundaries", _parse_boundary, tape)),
        rejected=tuple(_parse_items(doc, "rejected", _parse_rejected, tape)),
        clips=_renumber(_parse_items(doc, "clips", _parse_clip, tape)),
        tool_version=chk.as_str(chk.get(doc, "tool_version", ""), "tool_version"),
        # Optional: a plan may have no "dropped" key.
        dropped=tuple(_parse_items(doc, "dropped", _parse_dropped, tape))
        if "dropped" in doc
        else (),
    )


def _parse_tape(doc: _Doc) -> TapeId:
    """The tape object."""
    chk.check_keys(doc, _TAPE_KEYS, "tape.")
    return TapeId(
        name=chk.as_str(chk.get(doc, "name", "tape."), "tape.name"),
        size=chk.as_int(chk.get(doc, "size", "tape."), "tape.size"),
        duration=chk.as_time(chk.get(doc, "duration", "tape."), "tape.duration"),
        head_sha256=chk.as_sha256(
            chk.get(doc, "head_sha256", "tape."), "tape.head_sha256"
        ),
    )


def _parse_items[T](
    doc: _Doc, key: str, parse: _ItemParser[T], tape: TapeId
) -> list[T]:
    """Each object in the list `doc[key]`, parsed by `parse` with its `key[i].` prefix."""
    items = chk.as_list(chk.get(doc, key, ""), key)
    return [
        parse(chk.as_obj(v, f"{key}[{i}]"), f"{key}[{i}].", tape.duration)
        for i, v in enumerate(items)
    ]


def _time(doc: _Doc, key: str, pre: str, duration: float) -> float:
    """The time `doc[key]`: a number of at least 0 and not past the tape's duration."""
    name = pre + key
    return chk.within_tape(chk.as_time(chk.get(doc, key, pre), name), duration, name)


def _parse_boundary(doc: _Doc, pre: str, duration: float) -> Boundary:
    """One boundary object; its kind and confidence must be ones camsplit writes."""
    chk.check_keys(doc, _BOUNDARY_KEYS, pre)
    kind = _KINDS.get(chk.as_str(chk.get(doc, "kind", pre), pre + "kind"))
    if kind is None:
        raise InputError(f"plan field {pre}kind must be one of {', '.join(_KINDS)}")
    conf = _CONFIDENCES.get(
        chk.as_str(chk.get(doc, "confidence", pre), pre + "confidence")
    )
    if conf is None:
        raise InputError(
            f"plan field {pre}confidence must be one of {', '.join(_CONFIDENCES)}"
        )
    start = _time(doc, "start", pre, duration)
    end = _time(doc, "end", pre, duration)
    if end < start:
        raise InputError(f"plan field {pre}end must not be before {pre}start")
    reason = chk.as_str(chk.get(doc, "reason", pre), pre + "reason")
    return Boundary(start, end, kind, conf, reason)


def _parse_rejected(doc: _Doc, pre: str, duration: float) -> Rejected:
    """One rejected-candidate object."""
    chk.check_keys(doc, _REJECTED_KEYS, pre)
    return Rejected(
        t=_time(doc, "t", pre, duration),
        reason=chk.as_str(chk.get(doc, "reason", pre), pre + "reason"),
    )


def _parse_dropped(doc: _Doc, pre: str, duration: float) -> Dropped:
    """One dropped-span object; like a boundary, its end must not be before its start."""
    chk.check_keys(doc, _DROPPED_KEYS, pre)
    start = _time(doc, "start", pre, duration)
    end = _time(doc, "end", pre, duration)
    if end < start:
        raise InputError(f"plan field {pre}end must not be before {pre}start")
    return Dropped(start, end, chk.as_str(chk.get(doc, "reason", pre), pre + "reason"))


def _parse_clip(doc: _Doc, pre: str, duration: float) -> PlanClip:
    """One clip object; its trims are optional and must fit inside its span."""
    chk.check_keys(doc, _CLIP_KEYS, pre)
    start = _time(doc, "start", pre, duration)
    end = _time(doc, "end", pre, duration)
    if end <= start:
        raise InputError(f"plan field {pre}end must be after {pre}start")
    head = chk.as_time(doc.get("trim_head", 0.0), pre + "trim_head")
    tail = chk.as_time(doc.get("trim_tail", 0.0), pre + "trim_tail")
    if head + tail > end - start:
        raise InputError(
            f"plan field {pre}trim_head plus trim_tail exceeds the clip's span"
        )
    flags = chk.as_list(chk.get(doc, "flags", pre), pre + "flags")
    return PlanClip(
        # The written index is checked but replaced: clips are renumbered in start order.
        index=chk.as_int(doc.get("index", 0), pre + "index"),
        start=start,
        end=end,
        flags=tuple(_flag(f, f"{pre}flags[{i}]") for i, f in enumerate(flags)),
        first_stamp=chk.as_stamp(chk.get(doc, "first_stamp", pre), pre + "first_stamp"),
        trim_head=head,
        trim_tail=tail,
    )


def _flag(value: object, name: str) -> str:
    """One clip flag: text, and one of the flags camsplit itself writes."""
    flag = chk.as_str(value, name)
    if flag not in CLIP_FLAGS:
        raise InputError(f"plan field {name} must be one of {', '.join(CLIP_FLAGS)}")
    return flag


def _renumber(clips: list[PlanClip]) -> tuple[PlanClip, ...]:
    """The clips sorted by start and numbered from 1; InputError if two overlap.

    The overlap error names the later clip by its position in the file, so you can
    find the entry you edited.
    """
    order = sorted(range(len(clips)), key=lambda i: (clips[i].start, clips[i].end))
    out: list[PlanClip] = []
    for number, pos in enumerate(order, start=1):
        clip = clips[pos]
        if out and clip.start < out[-1].end:
            raise InputError(
                f"plan field clips[{pos}].start overlaps the clip before it"
            )
        out.append(_with_index(clip, number))
    return tuple(out)


def _with_index(clip: PlanClip, index: int) -> PlanClip:
    """`clip` renumbered to `index`."""
    return PlanClip(
        index,
        clip.start,
        clip.end,
        clip.flags,
        clip.first_stamp,
        clip.trim_head,
        clip.trim_tail,
    )


def check_plan_matches(plan: Plan, path: Path, facts: ProbeFacts) -> None:
    """Raise InputError("plan is for a different tape") unless `path` is the plan's tape.

    The size, the duration to within one frame, and the head hash must all match; the
    file name may differ, since renaming a tape does not change it. The hash is read last,
    and only when the cheap checks pass.
    """
    if not math.isfinite(facts.fps) or facts.fps <= 0:
        raise InputError(f"cannot compare durations at frame rate {facts.fps}")
    if not math.isfinite(facts.duration):
        raise InputError(f"cannot compare a tape whose duration is {facts.duration}")
    tape = plan.tape
    if path.stat().st_size != tape.size:
        raise InputError("plan is for a different tape: its size differs")
    if abs(facts.duration - tape.duration) > 1.0 / facts.fps:
        raise InputError("plan is for a different tape: its duration differs")
    if _head_sha256(path) != tape.head_sha256:
        raise InputError("plan is for a different tape: its opening bytes differ")
