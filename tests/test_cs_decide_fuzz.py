"""The property test of cs_decide: random tapes and thresholds, and the invariants every decision keeps."""

from __future__ import annotations

import math
import sys
import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_days  # noqa: E402 - import follows the sys.path bootstrap above
import cs_hold_gate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_pair_rule  # noqa: E402 - import follows the sys.path bootstrap above
import cs_snap  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import (  # noqa: E402 - import follows the sys.path bootstrap above
    DEFAULT_RULE,
    DecideConfig,
    Run,
    _classify_runs,
    _short_blacks,
    decide,
    junk_runs,
    stable_readings,
)
from cs_ticks import (  # noqa: E402 - import follows the sys.path bootstrap above
    clock_delta,
    is_jump,
)
from cs_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    ClockReading,
    CutCandidate,
    Decision,
    FrameScores,
    JunkKind,
    JunkSample,
    Signals,
)
from test_cs_decide import SIX, STEP  # noqa: E402 - the shared fixtures, after bootstrap

# Mostly content, with the three field kinds the property test mixes in.
FUZZ_KINDS: list[JunkKind | None] = [None, None, None, "snow", "blue", "black"]
# Mostly one day, with a misread, a next day (a recording past midnight) and an
# unread reading among them.
FUZZ_DAYS: list[date | None] = [
    None,
    *[date(1997, 6, 14)] * 3,
    date(1997, 6, 15),
    date(1997, 7, 2),
]
# Per reading: no clock (date-only), the clock ticking on, or a clock jumped forward.
FUZZ_SHIFTS: list[int | None] = [None, None, 0, 0, 300]
# How the reason begins that a cut dropped as a flash the picture holds through is listed
# under; its bounds follow.
FLASH_HEAD = "flash or exposure: picture holds"
# How the reason of a mark dropped as a reverted stamp ends, at the default window.
REVERTED_TAIL = ", stamp reverted within 60 s"
# Frames a second in the property test's frame scores.
FUZZ_FPS = 10
# Float slack on the property test's distance checks, past the decide rounding.
FUZZ_SLACK = 1e-6
# The hold values a frame draws: unknown, a cut's, either side of the bound, a flash's.
FUZZ_HOLDS = [math.nan, 0.1, 0.5, 0.6, 0.95]


def _fuzz_stamp(t: int, shift: int | None) -> datetime | None:
    """A stamp ticking from `SIX`, `shift` seconds off it; None for a date-only reading."""
    return None if shift is None else SIX + timedelta(seconds=t + shift)


@st.composite
def random_frames(draw: st.DrawFn, duration: float) -> FrameScores | None:
    """None, or frame scores over `duration` at FUZZ_FPS: a background and random spikes."""
    if not draw(st.booleans()):
        return None
    n = int(duration * FUZZ_FPS) + 1
    values = [draw(st.floats(min_value=0.0, max_value=20.0))] * n
    for t, value in draw(
        st.lists(
            st.tuples(st.integers(0, n - 1), st.floats(min_value=0.0, max_value=80.0)),
            max_size=30,
        )
    ):
        values[t] = value
    skips = draw(st.lists(st.sampled_from([0.0, 60.0]), min_size=n, max_size=n))
    seconds = tuple(round(i / FUZZ_FPS, 6) for i in range(n))
    # No series (a file without one), or picture that holds or not, or
    # is unknown.
    hold = draw(
        st.none()
        | st.lists(st.sampled_from(FUZZ_HOLDS), min_size=n, max_size=n).map(tuple)
    )
    return FrameScores(tuple(values), tuple(skips), seconds, hold)


def _detected(frames: FrameScores) -> list[float]:
    """The times of the cuts the pairs detector finds on `frames` at its default rule."""
    found = cs_pair_rule.cut_frames(frames.scores, frames.skips, DEFAULT_RULE)
    return [frames.seconds[t] for t in found]


@st.composite
def random_signals(draw: st.DrawFn) -> Signals:
    """A tape of random content, snow, and blue samples, with random cut candidates."""
    duration = draw(st.floats(min_value=5.0, max_value=120.0))
    n = round(duration / STEP)
    kinds = draw(st.lists(st.sampled_from(FUZZ_KINDS), min_size=n, max_size=n))
    cuts = draw(st.lists(st.floats(min_value=0.0, max_value=duration), max_size=10))
    junk = tuple(JunkSample(round(i * STEP, 6), k) for i, k in enumerate(kinds))
    # Readings once a second, date-only or stamped and dated, ticking or jumping, so the
    # clock, day vote, cut+date and date rules all run, and meet.
    days = draw(st.lists(st.sampled_from(FUZZ_DAYS), max_size=int(duration)))
    shifts = draw(
        st.lists(st.sampled_from(FUZZ_SHIFTS), min_size=len(days), max_size=len(days))
    )
    clock = tuple(
        ClockReading(float(i), _fuzz_stamp(i, s), "", d)
        for i, (d, s) in enumerate(zip(days, shifts, strict=True))
    )
    frames = draw(random_frames(duration))
    # The pairs detector's own cuts on those frame scores, as analyze records them, so
    # the flash rule judges candidates that lie on its frames.
    detected = [] if frames is None else _detected(frames)
    found = tuple(
        sorted(
            [CutCandidate(t, "p") for t in cuts]
            + [CutCandidate(t, "pairs") for t in detected],
            key=lambda c: c.t,
        )
    )
    return Signals(duration, STEP, junk, found, clock, frames)


@st.composite
def random_config(draw: st.DrawFn) -> DecideConfig:
    """The defaults, with the stamped-snow, glitch, and flash rules each off, default, or other."""
    return DecideConfig(
        snow_stamp_readings=draw(st.integers(min_value=0, max_value=2)),
        glitch_support_s=draw(st.sampled_from([0.0, 1.0, 2.0])),
        flash_skip_share_max=draw(st.sampled_from([0.0, 0.885, 1.5])),
        flash_hold_min=draw(st.sampled_from([0.734, 0.9])),
    )


class DecideProperties(unittest.TestCase):
    # No deadline: one example's runtime varies with host load, and a loaded host hit
    # DeadlineExceeded on inputs that are fast on an idle one.
    @settings(deadline=None)
    @given(random_signals(), random_config())
    def test_fuzz_decide(self, sig: Signals, cfg: DecideConfig) -> None:
        result = decide(sig, cfg)
        spans = [(c.start, c.end) for c in result.clips]
        self.assertEqual(spans, sorted(spans))
        for (_, end_a), (start_b, _) in zip(spans, spans[1:], strict=False):
            self.assertLessEqual(end_a, start_b)
        for start, end in spans:
            self.assertTrue(0.0 <= start < end <= sig.duration)
        # Fades, stamp-read snow, and held-picture gaps stay inside their clip.
        faded = {
            r.t
            for r in result.rejected
            if r.reason.startswith(
                ("black gap", "snow gap", cs_hold_gate.REASON_GAP_HELD)
            )
        }
        for run in junk_runs(sig.junk, sig.step):
            # A fade the clock ticked on through, or stamp-read snow, stays in its clip.
            if run.end - run.start >= cfg.min_gap_s and run.start not in faded:
                for start, end in spans:
                    self.assertFalse(start < run.end and run.start < end)
        self.assertEqual(
            [c.index for c in result.clips], list(range(1, len(spans) + 1))
        )
        long_runs = [
            r for r in junk_runs(sig.junk, sig.step) if r.end - r.start >= cfg.min_gap_s
        ]
        for b in result.boundaries:
            if b.kind == "date":
                self.assertEqual((b.end, b.confidence), (b.start, "medium"))
                self.assertFalse(any(r.start <= b.start <= r.end for r in long_runs))
        changes = [
            (a.t, b.t)
            for (a, b), _ in cs_days.day_changes(cs_days.stable_days(sig.clock, cfg))
        ]
        for b in result.boundaries:
            if b.kind == "date":
                # Snapped or midway, a date mark lies strictly between its readings.
                self.assertTrue(any(lo < b.start < hi for lo, hi in changes), b)
        for a, b in zip(result.boundaries, result.boundaries[1:], strict=False):
            self.assertLess(a.end, b.start)
        # The snap never puts a date mark on a flash the flash rule rejected. Only a
        # snapped mark is held to it: a midpoint is no frame the snap chose,
        # and stays where its readings put it even should a flash share its time.
        flashed = {r.t for r in result.rejected if r.reason.startswith(FLASH_HEAD)}
        for b in result.boundaries:
            if b.kind == "date" and b.reason.endswith(cs_snap.SNAPPED_REASON):
                self.assertNotIn(b.start, flashed, b)
        self.assert_cuts_have_detector_support(sig, cfg, result)
        self.assert_glitch_support_only_removes_cuts(sig, cfg, result)
        self.assert_flash_rule_only_removes_cuts(sig, cfg, result)
        self.assert_stamped_snow_hides_no_stamp_change(sig, cfg, result)
        # A date is rejected only as a stamp that reverted.
        for r in result.rejected:
            if "date" in r.reason:
                self.assertTrue(r.reason.endswith(REVERTED_TAIL), r)

    def assert_cuts_have_detector_support(
        self, sig: Signals, cfg: DecideConfig, result: Decision
    ) -> None:
        """With the glitch rule on within --cut-merge, every cut is a detector cut's time.

        A glitch is kept only with a detector cut within the support radius, so with that
        radius at most --cut-merge the detector's cut joins the glitch's chain, and wins it.
        """
        if 0 < cfg.glitch_support_s <= cfg.cut_merge_s:
            detector = {c.t for c in sig.cuts}
            for b in result.boundaries:
                if b.kind.startswith("cut"):
                    self.assertIn(b.start, detector, b)

    def assert_glitch_support_only_removes_cuts(
        self, sig: Signals, cfg: DecideConfig, result: Decision
    ) -> None:
        """The cuts with the glitch rule on are a subset of those with it off."""
        off = decide(sig, replace(cfg, glitch_support_s=0.0))
        self.assertLessEqual(_cut_starts(result), _cut_starts(off))

    def assert_flash_rule_only_removes_cuts(
        self, sig: Signals, cfg: DecideConfig, result: Decision
    ) -> None:
        """The flash rule on adds no cut beyond a moved one, and off drops none.

        Groups are judged after coalescing, so dropping a flash never splits a chain and
        each group gives at most one cut either way: there are never more cuts with the
        rule on. A group's flashes go but its glitches stay for the glitch rule, so a
        kept remainder's cut moves to a glitch's time. So each cut the rule on keeps that
        it off did not is no detector candidate's time, and none is a flash it rejected.
        """
        off = decide(sig, replace(cfg, flash_skip_share_max=0.0))
        on_cuts, off_cuts = _cut_starts(result), _cut_starts(off)
        self.assertLessEqual(len(on_cuts), len(off_cuts))
        detector = {c.t for c in sig.cuts}
        self.assertFalse((on_cuts - off_cuts) & detector)
        flashed = {r.t for r in result.rejected if r.reason.startswith(FLASH_HEAD)}
        self.assertFalse(on_cuts & flashed)
        self.assertFalse(any(r.reason.startswith(FLASH_HEAD) for r in off.rejected))

    def assert_stamped_snow_hides_no_stamp_change(
        self, sig: Signals, cfg: DecideConfig, result: Decision
    ) -> None:
        """No stable clock jump or day change spans a snow run rejected as picture.

        That is the stamped-snow rule's veto.

        Rejected, the run would take that change as its own and no mark would show it.
        """
        starts = {r.t for r in result.rejected if r.reason.startswith("snow gap")}
        runs = junk_runs(sig.junk, sig.step)
        stamped = [r for r in runs if r.start in starts]
        # Only a tape with content rejects a run, and only such a tape can be classified.
        changes = _stamp_changes(sig, runs, cfg) if stamped else []
        for run in stamped:
            for lo, hi in changes:
                self.assertFalse(lo <= run.end and hi >= run.start, (run, lo, hi))


def _cut_starts(result: Decision) -> set[float]:
    """Where each boundary of a `cut` kind lies."""
    return {b.start for b in result.boundaries if b.kind.startswith("cut")}


def _stamp_changes(
    sig: Signals, runs: Sequence[Run], cfg: DecideConfig
) -> list[tuple[float, float]]:
    """Each stable clock jump's and marked day change's reading interval, as decide sees them."""
    bridges = [
        (r.start, r.end) for r in _short_blacks(_classify_runs(sig, runs, cfg), cfg)
    ]
    stable = stable_readings(sig.clock, cfg, bridges)
    days = cs_days.stable_days(sig.clock, cfg)
    jumps = [(a.t, b.t) for a, b in pairwise(stable) if is_jump(clock_delta(a, b), cfg)]
    return jumps + [(a.t, b.t) for (a, b), _ in cs_days.day_changes(days)]


if __name__ == "__main__":
    unittest.main()
