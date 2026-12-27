"""The boundary rules: one tape's detector signals in, the parts of its plan out.

Out come its boundaries, rejected cuts, clips, and dropped spans.

Pure: no IO, no clock, no randomness. Every threshold is a `DecideConfig` field. Times are
seconds from the tape's start, rounded to `_TIME_DECIMALS` places wherever one is computed
from another, so a sample on the 0.1 s grid compares equal to a run edge derived from it.

The order of work in `decide`: merge field junk into runs (leading, trailing, gaps, glitches),
reject each short black gap the stable clock ticks on through (a fade) and each snow gap the
stamp's date is still read in and the stable stamp does not change across, merge the cut
candidates and drop each merged cut made only of glitches no detector cut lies near
(`cs_prune` holds both rules) and each whose detector cuts are all flashes the picture
holds through (`cs_flash`) or motion the optical flow explains (`cs_motion`), judge every
cut left against the stable clock readings and stable days around it, add the clock jumps
and then the day changes nothing else explains (`cs_ticks` holds the clock rules and
`cs_days` the day rules), each date mark moved onto the strongest picture change between
its readings when the frame scores show one (`cs_snap`, never onto a flash or motion
frame), each pair of clock jumps or of day changes whose stamp changes back within
`revert_window_s` rejected as a misread (`cs_marks` places the marks and `cs_revert`
drops the reverted ones), and each clock jump left that one misread digit explains
rejected too (`misread_digits`, `cs_misread`), then cut the content into spans, trim each
span's junk edges, number what is left, and record each span under `min_clip_s` as
dropped (`cs_clips`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

import cs_clips
import cs_cuts
import cs_days
import cs_flash
import cs_hold_gate
import cs_marks
import cs_motion
import cs_prune
import cs_snap
import cs_ticks
from cs_pair_rule import PairRule
from cs_ticks import stable_readings
from cs_types import (
    Boundary,
    ClockReading,
    CutCandidate,
    Decision,
    FrameScores,
    JunkSample,
    Rejected,
    Signals,
)

# Decimal places kept on every computed time; `cs_days` holds it, for the day vote too.
_TIME_DECIMALS = cs_days.TIME_DECIMALS
# Only a flat field (snow, blue, black, gray) is a gap; `unstable` feeds the edge trim alone.
FIELD_KINDS = frozenset({"snow", "blue", "black", "gray"})
GLITCH_SOURCE = cs_prune.GLITCH_SOURCE
REASON_UNREADABLE = "cut, clock unreadable"
REASON_CONTINUOUS = "clock continuous"
REASON_TAPE_EDGE = "at the tape's edge"
# The fade rule: a camera fades to black inside a recording; snow and blue come between them.
FADE_KIND = "black"
#: The cut rule at the detector's defaults, for a decide call that names none.
DEFAULT_RULE = cs_cuts.DEFAULT_RULE


@dataclass(frozen=True)
class DecideConfig:
    """Every threshold the boundary rules use, each with its default.

    Four were tuned by a calibration on the owner's tapes, which do not ship
    with camsplit; camsplit.md's *Limitations* says what they were tuned on.
    """

    min_gap_s: float = 0.3
    jump_forward_s: float = 2.0
    jump_backward_s: float = 1.0
    clock_window_s: float = 3.0
    stable_tolerance_s: float = 1.5
    edge_cap_s: float = 1.5
    short_clip_s: float = 2.0
    # Calibrated on real tapes: sub-second dim-snow fragments between two gaps were left as
    # clips.
    min_clip_s: float | None = 1.0
    # A detector's timing slop at a junk edge: a cut this close to a gap, leading or
    # trailing run is that run's own edge, not a second boundary.
    # It stays under the synth recipe's 1.2 s between its last real cut and the trailing
    # snow, so that cut is kept. Calibrated on real tapes: dim snow onsets no rule labels put
    # the gap 0.6 to 0.9 s after the cut.
    junk_edge_s: float = 1.0
    # A stable clock run spanning less than this is an island misread when the
    # readings on either side of it agree with each other.
    min_stable_span_s: float = 1.0
    # Cut candidates at most this far apart are one event seen twice. Calibrated on real
    # tapes: motion bursts and title animation threw candidates 0.3 to 0.83 s apart.
    cut_merge_s: float = 1.0
    # Parsed days this near a reading vote on its day; 20 s by a sweep on real tapes.
    day_vote_s: float = 20.0
    # The fade rule: a black gap shorter than this that the clock ticks on through is a fade
    # inside one recording, so it is rejected, not taken as a gap; 0 turns the rule off.
    # Kept at 3.0 by a sweep on real tapes, which no bound from 1.5 to 5 s changed.
    fade_gap_s: float = 3.0
    # The date snap: a date mark moves to the strongest frame between its readings whose
    # change reaches this share of the cut thresholds; 0 keeps every mark midway.
    # Calibrated by a replay on real tapes: the snaps that recovered a missed real boundary
    # measured 0.72 to 0.83, and those onto a not-real entry at most 0.60, so 0.7 keeps
    # every recovery and none of those snaps.
    date_snap_floor: float = 0.7
    # The revert rule: a date or clock stamp that changes and changes back within
    # this many seconds, with no cut or gap between, is a misread (`cs_revert`); 0 is off.
    revert_window_s: float = 60.0
    # The stamped-snow rule: a snow gap in which at least this many readings parse a date
    # (with or without a clock) is picture, not snow (`cs_prune`); 0 turns the rule off.
    snow_stamp_readings: int = 1
    # The glitch rule: a cut made only of glitch candidates is kept only when a
    # detector cut candidate lies within this many seconds of one (`cs_prune`); 0 keeps
    # every glitch.
    glitch_support_s: float = 1.0
    # The flash rule: a `pairs` single-frame-only cut whose pair's skip share is under
    # the first and whose picture holds over the second is a flash (`cs_flash`); a skip
    # share bound of 0 turns the rule off. Each is the midpoint of the gap the owner's tapes
    # left between real and false cuts (calibration in camsplit.md).
    flash_skip_share_max: float = 0.885
    flash_hold_min: float = 0.734
    # The motion rule: a `pairs` cut whose flow-compensated step residual is at or under
    # this is motion, not a camera stop (`cs_motion`); 0 or less turns the rule off. The
    # owner's tapes do not separate real from false cuts by it: real cuts measured 0.908
    # and up, but most false ones overlap them. Below the lowest real lie 5 false cuts,
    # the highest at 0.881; 0.80 drops the 4 under 0.76 and keeps a 0.1 margin under the
    # real cuts, and a replay found no cleaner bound.
    motion_residual_max: float = 0.80
    # The misread rule: a clock jump no cut claimed that differs
    # from the reading before it, carried on by the tape time between them within 1 s, in
    # at least 1 and at most this many year, month, day, hour, and minute digits, and that
    # comes within 2 s of a minute rollover (both readings showing their seconds) or 2 s
    # of a nonzero whole number of days, is a misread glyph, not a recording change
    # (`cs_misread`); it judges only the jumps the revert rule kept, and 0 or less
    # turns it off.
    # Calibrated on the owner's tapes: no real jump differs in fewer than 2 such digits,
    # and the 3 false ones in exactly 1. A real short pause mid-minute can differ in 1,
    # which is why the rollover or whole-days shape is also required.
    misread_digits: int = 1
    # Gap picture-hold gate (`cs_hold_gate`): reject a surviving gap when peak-frame hold
    # is over `gap_hold_max` and peak content score is under `gap_score_max`.
    gap_hold_max: float = 0.40
    gap_score_max: float = 26.0
    # Combined picture-hold cut gate (`cs_hold_gate`): reject an unconfirmed `cut` whose
    # peak-frame hold is over `cut_hold_max` when a high-score burst frame lies within 5 s
    # or its audio spectral step is under `cut_audio_step_min`.
    cut_hold_max: float = 0.70
    cut_audio_step_min: float = 0.06
    # Plausible OCR year bounds (`cs_days.filter_plausible_years`): drop misread years;
    # min_year <= 0 disables lower bound; max_year == 0 uses current year, < 0 disables.
    min_year: int = 1975
    max_year: int = 0
    # Date-only picture-hold gate (`cs_hold_gate.filter_held_dates`).
    date_hold_max: float = 0.60


@dataclass(frozen=True)
class Run:
    """Consecutive field-junk samples: start of the first to one step past the last."""

    start: float
    end: float
    kind: str


@dataclass(frozen=True)
class _Junk:
    """A tape's junk runs sorted into the roles the rules give them."""

    content_start: float
    content_end: float
    absorbers: tuple[Run, ...]
    gaps: tuple[Run, ...]
    glitches: tuple[CutCandidate, ...]


def _round(t: float) -> float:
    """A computed time, rounded to the shared precision."""
    return round(t, _TIME_DECIMALS)


def _close_run(samples: Sequence[JunkSample], step: float) -> Run:
    """One run over `samples`, named for its most common field kind (the first on a tie)."""
    kind = Counter(str(s.kind) for s in samples).most_common(1)[0][0]
    return Run(samples[0].t, _round(samples[-1].t + step), kind)


def junk_runs(junk: Sequence[JunkSample], step: float) -> list[Run]:
    """Merge consecutive field-kind samples (any mix of snow, blue, black) into runs."""
    runs: list[Run] = []
    current: list[JunkSample] = []
    for sample in sorted(junk, key=lambda s: s.t):
        if sample.kind in FIELD_KINDS:
            current.append(sample)
            continue
        if current:
            runs.append(_close_run(current, step))
            current = []
    if current:
        runs.append(_close_run(current, step))
    return runs


Pair = cs_ticks.Pair
Readings = Sequence[ClockReading]


def _judge(
    t: float, readings: Readings, days: Readings, cfg: DecideConfig
) -> tuple[Boundary | Rejected, Pair | None]:
    """Judge one cut; also return the clock jump it claimed, so no clock boundary repeats it.

    A cut the clock cannot judge is judged by the stable days, and a cut neither can judge
    is still kept.
    """
    verdict = cs_ticks.judge_span(t, t, readings, cfg)
    if verdict.jump is not None:
        reason = f"cut and clock jump {cs_ticks.span_text(*verdict.jump)}"
        return Boundary(t, t, "cut+clock", "high", reason), verdict.jump
    if verdict.continuous:
        return Rejected(t, REASON_CONTINUOUS), None
    unreadable = Boundary(t, t, "cut", "medium", REASON_UNREADABLE)
    readable = verdict.before or verdict.after
    return cs_days.judge_day(t, days, cfg, readable) or unreadable, None


def judge_cut(
    t: float, readings: Readings, cfg: DecideConfig, days: Readings = ()
) -> Boundary | Rejected:
    """Judge one cut candidate against the stable readings and stable days in its clock window."""
    return _judge(t, readings, days, cfg)[0]


def _classify_runs(signals: Signals, runs: Sequence[Run], cfg: DecideConfig) -> _Junk:
    """Sort runs into leading, trailing, gaps, and glitches; find where content begins and ends.

    Assumes at least one content sample: `decide` returns early on a tape without one.
    """
    content = [s.t for s in signals.junk if s.kind is None]
    # Judged against content samples, not any sample, so `unstable` frames beside the
    # edge junk cannot turn it into a gap.
    leading = [r for r in runs if r.end <= content[0]]
    trailing = [r for r in runs if r.start > content[-1]]
    interior = [r for r in runs if r not in leading and r not in trailing]
    gaps = tuple(r for r in interior if _round(r.end - r.start) >= cfg.min_gap_s)
    glitches = tuple(
        CutCandidate(_round((r.start + r.end) / 2), GLITCH_SOURCE)
        for r in interior
        if r not in gaps
    )
    return _Junk(
        content_start=max((r.end for r in leading), default=0.0),
        content_end=min((r.start for r in trailing), default=signals.duration),
        absorbers=(*leading, *trailing, *gaps),
        gaps=gaps,
        glitches=glitches,
    )


def _short_blacks(junk: _Junk, cfg: DecideConfig) -> list[Run]:
    """The black gaps under `fade_gap_s`: the runs that may be a fade inside one recording."""
    return [
        r
        for r in junk.gaps
        if r.kind == FADE_KIND and _round(r.end - r.start) < cfg.fade_gap_s
    ]


def _reject_fades(
    junk: _Junk, stable: Readings, cfg: DecideConfig
) -> tuple[_Junk, list[Rejected]]:
    """Take each black gap under `fade_gap_s` the clock ticks on through out of the gaps.

    Only a stable clock reading on both sides of it, with no jump between, can reject one,
    so on a date-only tape every gap stays a gap. A rejected run still absorbs the cuts at
    its edges and is no glitch: one fade is one rejection, and its frames stay in the clip.
    """
    fades = [
        r
        for r in _short_blacks(junk, cfg)
        if cs_ticks.judge_span(r.start, r.end, stable, cfg).continuous
    ]
    reasons = [
        Rejected(
            r.start, f"{r.kind} gap of {r.end - r.start:.1f} s, {REASON_CONTINUOUS}"
        )
        for r in fades
    ]
    kept = tuple(r for r in junk.gaps if r not in fades)
    return replace(junk, gaps=kept), reasons


def _reject_stamped_snow(
    junk: _Junk, clock: Readings, stable: tuple[Readings, Readings], cfg: DecideConfig
) -> tuple[_Junk, list[Rejected]]:
    """Take each snow gap the stamp is still read in out of the gaps: the stamped-snow rule.

    Like a fade, a rejected run still absorbs the cuts at its edges and its frames stay in
    the clip: it is picture, so nothing of it is trimmed but at a clip's own edge. So a run
    the stable stamp changes across stays a gap: rejected, it would hide that change and
    join two recordings into one clip.
    """
    changes = cs_prune.stamp_changes(*stable, cfg)
    found = [
        (r, n)
        for r, n in cs_prune.stamped_snow(junk.gaps, clock, cfg.snow_stamp_readings)
        if not cs_prune.changes_across(r, stable[0], changes, cfg)
    ]
    runs = [r for r, _ in found]
    kept = tuple(r for r in junk.gaps if r not in runs)
    reasons = [Rejected(r.start, cs_prune.stamped_reason(r, n)) for r, n in found]
    return replace(junk, gaps=kept), reasons


def _supported_cuts(
    signals: Signals,
    junk: _Junk,
    cfg: DecideConfig,
    found: tuple[Collection[int], Collection[int]],
) -> tuple[list[float], list[Rejected]]:
    """The coalesced cut times the flash, glitch, and motion rules keep.

    `found` is the flash frames and the motion frames. Each group whose detector cuts are
    all flashes or motion is rejected, at the group's own time, and its glitches are left
    to the glitch rule, which those cuts then do not support. A rejection
    a junk run absorbs is silent, as an absorbed cut is in `_judge_cuts`.
    """
    groups = _groups((*signals.cuts, *junk.glitches), cfg)
    seconds = signals.frames.seconds if signals.frames is not None else ()
    flashes = cs_flash.cuts_on(signals.cuts, seconds, found[0])
    moving = cs_flash.cuts_on(signals.cuts, seconds, found[1])
    held, flashy = cs_flash.split_flashes(groups, flashes | moving)
    support = [c for c in signals.cuts if c not in flashes | moving]
    radius = cfg.glitch_support_s
    kept, lone = cs_prune.split_unsupported(held, support, radius)
    whys = (cs_flash.reason(cfg), cs_motion.reason(cfg))
    dropped = [(g, cs_motion.group_reason(g, flashes, moving, whys)) for g in flashy]
    dropped += [(g, cs_prune.glitch_reason(radius)) for g in lone]
    picked = [(_chosen(g).t, why) for g, why in dropped]
    rejected = [
        Rejected(t, why) for t, why in picked if not _absorbed(t, junk.absorbers, cfg)
    ]
    return [_chosen(g).t for g in kept], rejected


def _flash_frames(
    frames: FrameScores | None, rule: PairRule, cfg: DecideConfig
) -> frozenset[int]:
    """The frame indexes the flash rule calls a flash; none without frame scores."""
    if frames is None:
        return frozenset()
    return frozenset(cs_flash.flash_frames(frames, rule, cfg))


def _motion_frames(frames: FrameScores | None, cfg: DecideConfig) -> frozenset[int]:
    """The frame indexes the motion rule calls motion; none without frame scores."""
    if frames is None:
        return frozenset()
    return frozenset(cs_motion.motion_frames(frames, cfg))


def _absorbed(t: float, absorbers: Sequence[Run], cfg: DecideConfig) -> bool:
    """True when t lies in a gap, leading or trailing run, or within `junk_edge_s` of one."""
    return any(
        r.start - cfg.junk_edge_s <= t <= r.end + cfg.junk_edge_s for r in absorbers
    )


def _judge_cuts(
    times: Sequence[float],
    junk: _Junk,
    stable: tuple[Readings, Readings],
    duration: float,
    cfg: DecideConfig,
) -> tuple[list[Boundary], list[Rejected], list[Pair]]:
    """Judge each coalesced cut time no junk run absorbs; also return the jumps claimed."""
    boundaries: list[Boundary] = []
    rejected: list[Rejected] = []
    claimed: list[Pair] = []
    for t in times:
        if _absorbed(t, junk.absorbers, cfg):
            continue
        if not cfg.junk_edge_s < t < duration - cfg.junk_edge_s:
            rejected.append(Rejected(t, REASON_TAPE_EDGE))
            continue
        result, pair = _judge(t, *stable, cfg)
        claimed += [pair] if pair else []
        if isinstance(result, Boundary):
            boundaries.append(result)
        else:
            rejected.append(result)
    return boundaries, rejected, claimed


def _groups(
    candidates: Sequence[CutCandidate], cfg: DecideConfig
) -> list[list[CutCandidate]]:
    """Chains of candidates at most `cut_merge_s` apart, each one event seen more than once.

    Inclusive, on the rounded difference, so a pair exactly `cut_merge_s` apart merges
    even where floating point puts it a hair over.
    """
    groups: list[list[CutCandidate]] = []
    for cand in sorted(candidates, key=lambda c: c.t):
        if groups and _round(cand.t - groups[-1][-1].t) <= cfg.cut_merge_s:
            groups[-1].append(cand)
        else:
            groups.append([cand])
    return groups


def _chosen(group: Sequence[CutCandidate]) -> CutCandidate:
    """The candidate a group's cut lies at.

    A detector's beats a glitch's midpoint, then the earliest.
    """
    return min(group, key=lambda c: (c.source == GLITCH_SOURCE, c.t))


def _validate(signals: Signals) -> None:
    """Refuse a non-positive sample step or a negative duration."""
    if signals.step <= 0:
        raise ValueError(f"sample step must be positive, got {signals.step}")
    if signals.duration < 0:
        raise ValueError(f"duration must not be negative, got {signals.duration}")


# fuzz-target
def decide(
    signals: Signals, cfg: DecideConfig, rule: PairRule = DEFAULT_RULE
) -> Decision:
    """Turn one tape's signals into its decision.

    Its boundaries, rejected candidates, numbered clips, and dropped spans.

    `rule` is the cut rule the frame scores were found by, whose thresholds a date mark's
    snap measures each frame's change against and whose single-frame hits the flash rule
    judges.
    """
    _validate(signals)
    if all(s.kind is not None for s in signals.junk):
        # No content sample at all: nothing to split, so no boundary, rejection, or clip.
        return Decision((), (), ())
    runs = junk_runs(signals.junk, signals.step)
    junk = _classify_runs(signals, runs, cfg)
    # A fade dims the stamp with the picture, so one reading before it may stand alone:
    # the short black runs bridge the chain, so it can vouch for the fade.
    bridges = [(r.start, r.end) for r in _short_blacks(junk, cfg)]
    clock = cs_days.filter_plausible_years(signals.clock, cfg.min_year, cfg.max_year)
    stable = stable_readings(clock, cfg, bridges)
    days = cs_days.stable_days(clock, cfg)
    junk, fades = _reject_fades(junk, stable, cfg)
    junk, snowy = _reject_stamped_snow(junk, clock, (stable, days), cfg)
    kept_gaps, held_gaps = cs_hold_gate.filter_held_gaps(junk.gaps, signals.frames, cfg)
    junk = replace(junk, gaps=kept_gaps)
    gaps = [
        Boundary(
            r.start, r.end, "gap", "high", f"{r.kind} gap of {r.end - r.start:.1f} s"
        )
        for r in junk.gaps
    ]
    flashes = _flash_frames(signals.frames, rule, cfg)
    moving = _motion_frames(signals.frames, cfg)
    times, lone = _supported_cuts(signals, junk, cfg, (flashes, moving))
    cuts, rejected, claimed = _judge_cuts(
        times, junk, (stable, days), signals.duration, cfg
    )
    cuts, held_cuts = cs_hold_gate.filter_held_cuts(cuts, signals.frames, cfg)
    taken = [(r.start, r.end) for r in runs] + [(b.start, b.end) for b in gaps + cuts]
    # stamp_marks extends `taken` in place (misreads/reverts too) so snap stays clear.
    clocks, dates, reverts = cs_marks.stamp_marks(
        (stable, days), claimed, taken, gaps + cuts, cfg
    )
    snapped = cs_snap.snap_dates(
        dates, signals.frames, rule, taken, cfg.date_snap_floor, flashes | moving
    )
    snapped, held_dates = cs_hold_gate.filter_held_dates(
        snapped, signals.frames, cfg, spans=[s for _, s in dates]
    )
    marks = [b for b, _ in clocks] + snapped
    boundaries = sorted(gaps + cuts + marks, key=lambda b: (b.start, b.end))
    edges = (junk.content_start, junk.content_end)
    gap_spans = [(b.start, b.end) for b in gaps]
    spans = cs_clips.content_spans(edges, gap_spans, [b.start for b in cuts + marks])
    junk_edges = cs_clips.junk_edges(edges, gap_spans, signals.duration)
    clips, dropped = cs_clips.make_clips(
        spans, signals.junk, signals.step, (stable, days), cfg, junk_edges
    )
    rejected = sorted(
        fades + snowy + held_gaps + lone + rejected + held_cuts + reverts + held_dates,
        key=lambda r: r.t,
    )
    return Decision(tuple(boundaries), tuple(rejected), tuple(clips), tuple(dropped))
