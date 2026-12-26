"""Score a plan against a hand-made split of its tape, a reviewed list, or both.

Each hand clip is located in the tape by its picture: the tape and the clip are decoded
to tiny gray frames (FP_W x FP_H at FP_FPS, area-scaled so encoding noise averages
out), and the clip's first FP_SECONDS are slid along the tape to the best match. The
junctions between consecutive located clips are the reference cuts, and a plan
boundary near one matches it. A reviewed boundary list is read and scored by cs_truth.
`evaluate` reads every input only, never changing one: the tape, the hand folder,
each hand clip, and the list are fingerprinted first and confirmed unchanged after. The
entry point assumes ffmpeg and ffprobe are on PATH.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

import cs_area
import cs_frames
import cs_match
import cs_plan
import cs_probe
import cs_proc
import cs_publish
import cs_truth
from cs_errors import InputChangedError, InputError, UsageError
from cs_types import Boundary

#: The fingerprint grid: frames per second, and the gray frame's size in pixels.
FP_FPS = 10.0
FP_W, FP_H = 32, 24
#: How much of each hand clip's opening is matched against the tape.
FP_SECONDS = 3.0
#: How many coarse candidates the whole-window pass scores.
COARSE_KEEP = 50
#: The fewest slots between two coarse candidates. Neighbors of a good
#: offset score almost as well as it does, and every slot of a static shot ties, so
#: without this the kept candidates crowd into one place; 3 slots keeps them distinct
#: places while the best of each neighborhood still reaches the whole-window pass.
COARSE_MIN_SPACING = 3
#: How far a located clip may reach back into its predecessor and still follow it: a
#: location is quantized to one fingerprint slot, so each of the two edges may be one
#: slot off. Container padding on a probed hand clip (an audio priming delay, a last
#: frame's duration) lengthens it past its picture and eats into this margin; real
#: hand clips are where to widen it if it proves too tight.
OVERLAP_SLACK_S = 2.0 / FP_FPS
#: A location error above this is printed as a weak match. Measured on synth tapes:
#: hand clips cut (re-encoded) from the default tape located in it at 0.84
#: to 3.69; a clip from a tape of another recipe whose picture differs located at 27.4.
#: The bar sits between the two. Synth pictures differ only by palette and stamp, which
#: 32 x 24 averages away, so a foreign clip of the same palette located at 0.2 to 0.6
#: and no threshold could flag it; real footage is where to re-measure.
WEAK_MATCH_ERROR = 10.0
#: The file suffixes counted as hand clips, compared case-insensitively.
VIDEO_SUFFIXES = frozenset(
    {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".mpg", ".mpeg", ".mts", ".ts", ".dv"}
)
#: The defaults of evaluate's --tolerance (seconds) and --min-recall options.
DEFAULT_TOLERANCE_S = 1.0
DEFAULT_MIN_RECALL = 1.0
#: The result file's name, numbered beside the plan as evaluate-2.json and on.
RESULT_STEM, RESULT_SUFFIX = "evaluate", ".json"
#: The result's schema: the hand clips' fields under `hand`, beside `truth`.
SCHEMA_VERSION = 2
# Times in the result are rounded to microseconds, as the plan's are.
_TIME_DECIMALS = 6
_DIGITS = re.compile(r"(\d+)")


@dataclass(frozen=True)
class Located:
    """Where one hand clip lies in the tape, in seconds, and how well it matched.

    `error` is the mean absolute gray difference per pixel, 0 to 255, over the window.
    """

    name: str
    start: float
    end: float
    error: float


@dataclass(frozen=True)
class Score:
    """How a plan's boundaries cover the reference cuts.

    `matched` and `missed` index the reference cuts; `extra` counts the boundaries that
    match none, and `extra_inside` those of them that touch the hand-split span, where
    every recording was cut by hand, so an extra there is a false split or a camera
    stop kept inside one clip; an extra outside it lies in footage never split.
    """

    recall: float
    matched: tuple[int, ...]
    missed: tuple[int, ...]
    extra: int
    extra_inside: int


@dataclass(frozen=True)
class HandResult:
    """The hand clips' half of an evaluation: the score, the clips, and the cuts."""

    score: Score
    located: tuple[Located, ...]
    reference: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Evaluation:
    """One run's scores: by the hand clips, by a reviewed boundary list, or both."""

    hand: HandResult | None
    truth: cs_truth.TruthResult | None

    @property
    def recall(self) -> float:
        """The recall --min-recall gates on: the list's when there is one, else the hand cuts'."""
        if self.truth is not None:
            return self.truth.score.recall
        if self.hand is not None:
            return self.hand.score.recall
        raise ValueError("an evaluation scores the hand clips, a list, or both")


# fuzz-target
def natural_key(name: str) -> tuple[object, ...]:
    """A sort key that orders digit runs by number: 1, 2, 10, not 1, 10, 2.

    Text runs compare case-insensitively. The parts sit in their own tuple, so a key
    whose parts are a prefix of another's sorts first rather than comparing a number
    with text, and the name itself breaks a tie ("01" against "1").
    """
    parts = _DIGITS.split(name)
    key = tuple(
        int(part) if index % 2 else part.casefold() for index, part in enumerate(parts)
    )
    return (key, name)


def locate(fingerprint: np.ndarray, raw: np.ndarray) -> tuple[int, float]:
    """The slot in `raw` where `fingerprint` matches best, and its error there.

    Both are stacks of gray frames; a float32 `raw` is used without a copy. A coarse
    pass scores every slot the window could start at by its first, middle, and last
    frames, and keeps the COARSE_KEEP best that lie COARSE_MIN_SPACING apart; each of
    those is scored over the whole window, and the lowest mean absolute difference wins,
    the earliest on a tie.
    """
    count, last = len(fingerprint), len(raw) - len(fingerprint)
    if count == 0:
        raise InputError("it has no frames to match")
    if last < 0:
        raise InputError("it is longer than the tape")
    window = fingerprint.astype(np.float32)
    tape = raw.astype(np.float32, copy=False)
    candidates = _coarse_candidates(window, tape, last + 1)
    errors = [float(np.mean(np.abs(tape[o : o + count] - window))) for o in candidates]
    best = int(np.argmin(errors))
    return candidates[best], errors[best]


def _coarse_candidates(window: np.ndarray, tape: np.ndarray, starts: int) -> list[int]:
    """The best-scoring start slots of `window` in `tape`, spaced apart, in tape order.

    A slot's score sums the mean absolute difference of the window's first, middle,
    and last frames from the tape frames they would lie on: a static opening ties on its
    first frame alone, but not on all three.
    """
    picks = sorted({0, len(window) // 2, len(window) - 1})
    coarse = sum(
        np.mean(np.abs(tape[k : k + starts] - window[k]), axis=(1, 2)) for k in picks
    )
    kept: list[int] = []
    for offset in np.argsort(coarse, kind="stable").tolist():
        if all(abs(offset - other) >= COARSE_MIN_SPACING for other in kept):
            kept.append(offset)
            if len(kept) == COARSE_KEEP:
                break
    return sorted(kept)


def reference_cuts(located: Sequence[Located]) -> list[tuple[float, float]]:
    """The span between each pair of consecutive clips, earlier edge first."""
    return [
        (min(a.end, b.start), max(a.end, b.start))
        for a, b in zip(located, located[1:], strict=False)
    ]


def check_sequence(located: Sequence[Located]) -> None:
    """Raise InputError, naming both files, when a clip does not follow its predecessor.

    The hand clips are taken in name order, so a clip located before the one named
    ahead of it, or overlapping it past OVERLAP_SLACK_S, means the names or the clips
    are not what they seem: refused, never scored.
    """
    for a, b in zip(located, located[1:], strict=False):
        if b.start < a.start:
            raise InputError(f"hand clip {b.name} is located before {a.name}")
        if b.start < a.end - OVERLAP_SLACK_S:
            raise InputError(f"hand clip {b.name} overlaps {a.name}")


def score(
    reference: Sequence[tuple[float, float]],
    boundaries: Sequence[Boundary],
    tolerance: float,
    *,
    span: tuple[float, float] | None = None,
) -> Score:
    """Pair reference cuts and boundaries one-to-one, nearest first (cs_match).

    A boundary left with only taken cuts, or none within `tolerance`, is `extra`. An
    extra touching `span` (closed) is also counted in `extra_inside`; with no span,
    every extra is.
    """
    pairs = cs_match.pair_nearest(reference, boundaries, tolerance)
    taken_boundaries = set(pairs.values())
    matched = tuple(sorted(pairs))
    missed = tuple(i for i in range(len(reference)) if i not in pairs)
    extras = [b for j, b in enumerate(boundaries) if j not in taken_boundaries]
    inside = [
        b
        for b in extras
        if span is None or cs_match.span_gap(span, (b.start, b.end)) == 0.0
    ]
    recall = len(matched) / len(reference) if reference else 1.0
    return Score(recall, matched, missed, len(extras), len(inside))


def hand_clips(hand_dir: Path) -> list[Path]:
    """The video files in `hand_dir`, in natural name order; InputError if none.

    Hidden files are skipped: a `._name.mp4` is the metadata twin some volumes keep.
    """
    try:
        entries = list(hand_dir.iterdir())
    except OSError as exc:
        raise InputError(f"cannot read the hand folder {hand_dir}: {exc}") from exc
    clips = [
        p
        for p in entries
        if p.suffix.lower() in VIDEO_SUFFIXES
        and not p.name.startswith(".")
        and p.is_file()
    ]
    if not clips:
        raise InputError(f"no hand clips in {hand_dir}")
    return sorted(clips, key=lambda p: natural_key(p.name))


def _gray_frames(path: Path, duration: float) -> np.ndarray:
    """Every fingerprint frame of `path`, stacked; `duration` sizes the timeout."""
    timeout = cs_proc.cap_timeout(
        max(
            cs_frames.MIN_STREAM_TIMEOUT_S,
            duration * cs_frames.STREAM_TIMEOUT_PER_SECOND,
        )
    )
    frames = [
        plane
        for _, plane in cs_frames.iter_planes(
            path, fps=FP_FPS, width=FP_W, height=FP_H, pix_fmt="gray",
            scale_flags="area", timeout=timeout,
        )
    ]  # fmt: skip
    return np.stack(frames) if frames else np.empty((0, FP_H, FP_W), np.uint8)


def _locate_clip(clip: Path, raw: np.ndarray) -> Located:
    """Find the hand clip `clip` in the tape's frames `raw`."""
    duration = cs_probe.probe(clip).duration
    # The whole clip is decoded and its opening kept: a stream stopped early would
    # leave its ffmpeg to be killed, and at this size decoding is the cheap part.
    window = _gray_frames(clip, duration)[: round(FP_SECONDS * FP_FPS)]
    try:
        offset, error = locate(window, raw)
    except InputError as exc:
        raise InputError(f"cannot locate hand clip {clip.name}: {exc}") from exc
    start = offset / FP_FPS
    return Located(clip.name, start, start + duration, error)


def _confirm_inputs(
    hand_dir: Path | None, clips: list[Path], before: dict[Path, cs_area.InputPrint]
) -> None:
    """Raise InputChangedError if any input, or the hand folder's clip list, changed."""
    for path, print_before in before.items():
        cs_area.confirm_unchanged(path, print_before)
    if hand_dir is not None and hand_clips(hand_dir) != clips:
        raise InputChangedError(f"input changed during the run: {hand_dir}")


def _score_hand(
    tape: Path,
    duration: float,
    clips: Sequence[Path],
    plan: cs_plan.Plan,
    tolerance: float,
) -> HandResult:
    """Locate every hand clip in `tape` and score the plan's boundaries against them."""
    # Converted once here, so locate compares every hand clip without a copy.
    raw = _gray_frames(tape, duration).astype(np.float32)
    located = [_locate_clip(clip, raw) for clip in clips]
    check_sequence(located)
    # hand_clips refuses an empty folder, so located holds at least one clip.
    span = (located[0].start, located[-1].end)
    reference = reference_cuts(located)
    result = score(reference, plan.boundaries, tolerance, span=span)
    return HandResult(result, tuple(located), tuple(reference))


def _load_truth(
    path: Path, tape: Path, before: dict[Path, cs_area.InputPrint]
) -> cs_truth.TruthList:
    """The list at `path`, refused (InputError) unless it is for `tape`.

    The tape's size and SHA-256 come from the fingerprint `before` already holds.
    """
    truth = cs_truth.load_truth(path)
    cs_truth.check_tape(truth, path, tape, before[tape])
    return truth


def evaluate(
    tape: Path,
    plan_path: Path,
    tolerance: float,
    *,
    hand_dir: Path | None = None,
    truth_path: Path | None = None,
) -> Evaluation:
    """Score the plan at `plan_path` against the hand clips, the list, or both.

    The plan must be for this tape, and the list too, by size and SHA-256 (checked
    before anything is decoded). A clip out of order, or overlapping its predecessor,
    raises InputError; an input that changed raises InputChangedError; neither a hand
    folder nor a list raises UsageError. Only the hand clips need the tape decoded.
    """
    if hand_dir is None and truth_path is None:
        raise UsageError(
            "evaluate needs a hand folder, a reviewed boundary list, or both"
        )
    clips = [] if hand_dir is None else hand_clips(hand_dir)
    watched = [tape, *clips, *([] if truth_path is None else [truth_path])]
    before = {path: cs_area.fingerprint_input(path) for path in watched}
    truth = None if truth_path is None else _load_truth(truth_path, tape, before)
    plan = cs_plan.load_plan(plan_path)
    facts = cs_probe.probe(tape)
    cs_plan.check_plan_matches(plan, tape, facts)
    hand = None
    if hand_dir is not None:
        hand = _score_hand(tape, facts.duration, clips, plan, tolerance)
    judged = None
    if truth is not None:
        found = cs_truth.score_truth(truth.entries, plan.boundaries, tolerance)
        judged = cs_truth.TruthResult(truth.file, truth.entries, found)
    _confirm_inputs(hand_dir, clips, before)
    return Evaluation(hand, judged)


def hand_lines(hand: HandResult) -> list[str]:
    """The lines `evaluate` prints for the hand clips: each clip, recall, misses, extras."""
    result, reference = hand.score, hand.reference
    lines: list[str] = []
    for c in hand.located:
        lines.append(
            f"located {c.name} at {c.start:.3f}-{c.end:.3f} s (error {c.error:.2f})"
        )
        if c.error > WEAK_MATCH_ERROR:
            lines.append(f"warning: {c.name} matches weakly (error {c.error:.2f})")
    lines.append(
        f"recall {result.recall:.2f} "
        f"({len(result.matched)} of {len(reference)} reference cuts matched)"
    )
    lines += [
        f"missed reference cut at {reference[i][0]:.3f}-{reference[i][1]:.3f} s"
        for i in result.missed
    ]
    lines.append(
        f"extra boundaries: {result.extra} "
        f"({result.extra_inside} inside the hand-split span)"
    )
    return lines


def summary_lines(evaluation: Evaluation) -> list[str]:
    """Every line `evaluate` prints: the hand clips' block, then the list's."""
    lines = [] if evaluation.hand is None else hand_lines(evaluation.hand)
    if evaluation.truth is not None:
        lines += cs_truth.truth_lines(evaluation.truth)
    return lines


def hand_doc(hand: HandResult) -> dict[str, object]:
    """The `hand` block of evaluate.json, in the layout camsplit.md documents."""
    result = hand.score
    return {
        "recall": result.recall,
        "extra": result.extra,
        "extra_inside": result.extra_inside,
        "located": [
            {
                "name": c.name,
                "start": round(c.start, _TIME_DECIMALS),
                "end": round(c.end, _TIME_DECIMALS),
                "error": round(c.error, _TIME_DECIMALS),
                "weak": c.error > WEAK_MATCH_ERROR,
            }
            for c in hand.located
        ],
        "reference_cuts": [
            {"start": start, "end": end, "matched": i in result.matched}
            for i, (start, end) in enumerate(hand.reference)
        ],
    }


def result_doc(
    evaluation: Evaluation,
    *,
    tape: Path,
    plan: Path,
    tolerance: float,
    min_recall: float,
    tool_version: str,
) -> dict[str, object]:
    """The evaluate.json document (or evaluate-2.json, and so on, when that name is taken).

    Its `recall` and `passed` are the gating recall's.
    """
    hand, truth = evaluation.hand, evaluation.truth
    return {
        "schema": SCHEMA_VERSION,
        "tool_version": tool_version,
        "tape": tape.name,
        "plan": plan.name,
        "tolerance": tolerance,
        "min_recall": min_recall,
        "recall": evaluation.recall,
        "passed": evaluation.recall >= min_recall,
        "hand": None if hand is None else hand_doc(hand),
        "truth": None if truth is None else cs_truth.truth_doc(truth),
    }


def publish_result(folder: Path, doc: dict[str, object]) -> Path:
    """Publish `doc` as the first free evaluate JSON in `folder`; return its path.

    A name another program claims first is skipped (cs_area.claim_first_free).
    """
    payload = (json.dumps(doc, indent=2) + "\n").encode("utf-8")
    return cs_area.claim_first_free(
        lambda: cs_area.next_free(folder, RESULT_STEM, RESULT_SUFFIX),
        lambda target: cs_publish.publish_bytes(target, payload),
    )


def nonnegative(text: str) -> float:
    """An argparse type: a finite number of at least 0; ValueError otherwise."""
    value = float(text)
    if not (math.isfinite(value) and value >= 0):
        raise ValueError(f"must be a finite number of at least 0, not {text}")
    return value


def fraction(text: str) -> float:
    """An argparse type: a number from 0 to 1; ValueError otherwise."""
    value = float(text)
    if not 0 <= value <= 1:
        raise ValueError(f"must be from 0 to 1, not {text}")
    return value
