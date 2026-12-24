"""Tests for cs_signals: signals.json written and read back unchanged, every refusal of a
malformed file, and the plan decided from a saved file."""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_decide  # noqa: E402 - import follows the sys.path bootstrap above
import cs_plan  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from cs_pair_rule import PairRule  # noqa: E402 - same bootstrap
from cs_types import (  # noqa: E402 - same bootstrap
    ClockReading,
    CutCandidate,
    FrameScores,
    JunkSample,
    Signals,
)
from test_cs_snap import AT_HALF, dated_tape, scores  # noqa: E402 - shared fixture builders

HEX = "cd" * 32
#: A document nested far past the JSON parser's recursion limit.
DEEP_NESTING = '{"a":' * 200_000 + "1" + "}" * 200_000
TAPE = cs_plan.TapeId("tape.mp4", 4321, 6.0, HEX)
FRAMES = FrameScores(
    (0.0, 4.25, 31.5, 4.0), (math.nan, 5.0, 33.125, math.nan), (0.0, 0.04, 0.08, 0.12)
)


def sample_signals(frames: FrameScores | None = FRAMES) -> Signals:
    """Every kind of entry: junk with and without a kind, cuts, and full, day-only, or unread stamps."""
    return Signals(
        duration=6.0,
        step=0.1,
        junk=(JunkSample(0.0, None), JunkSample(0.1, "snow"), JunkSample(0.2, "blue")),
        cuts=(CutCandidate(2.0, "pairs"), CutCandidate(4.4, "scenedetect")),
        clock=(
            ClockReading(0.5, datetime(1997, 6, 14, 15, 41, 7), "JUN 14 1997 3:41:07"),
            ClockReading(1.0, None, "JUN 14 1997", date(1997, 6, 14)),
            ClockReading(
                1.5, datetime(1997, 6, 14, 15, 41, 8, 250000), "x", date(1997, 6, 14)
            ),
            ClockReading(2.0, None, ""),
        ),
        frames=frames,
    )


def sample_file(frames: FrameScores | None = FRAMES) -> cs_signals.SignalsFile:
    """A whole signals file around the sample signals."""
    return cs_signals.SignalsFile(
        tape=TAPE,
        slug="family_tape_1",
        stamp_box=(40, 400, 220, 60),
        settings={"decide": {"min_gap_s": 1.0}, "cut_detector": "pairs"},
        tool_version="0.1.0",
        signals=sample_signals(frames),
    )


def sample_doc() -> dict[str, Any]:
    """The sample file's JSON document, as a hand-editor would see it."""
    doc: dict[str, Any] = json.loads(cs_signals.signals_to_text(sample_file()))
    return doc


def parse(doc: object) -> cs_signals.SignalsFile:
    """Parse `doc` written out as JSON text."""
    return cs_signals.signals_from_text(json.dumps(doc))


class RoundTripTests(unittest.TestCase):
    def test_a_file_reads_back_equal_frame_scores_and_unknown_skips_included(
        self,
    ) -> None:
        again = cs_signals.signals_from_text(cs_signals.signals_to_text(sample_file()))
        self.assertEqual(again, sample_file())
        frames = again.signals.frames
        assert frames is not None
        self.assertTrue(math.isnan(frames.skips[0]))

    def test_a_file_without_frame_scores_reads_back_with_none(self) -> None:
        text = cs_signals.signals_to_text(sample_file(frames=None))
        self.assertIsNone(json.loads(text)["signals"]["frames"])
        self.assertEqual(cs_signals.signals_from_text(text), sample_file(frames=None))

    def test_a_hold_series_reads_back_equal_unknown_values_included(self) -> None:
        held = FRAMES._replace(hold=(math.nan, 0.75, 0.5, math.nan))
        text = cs_signals.signals_to_text(sample_file(frames=held))
        self.assertEqual(
            json.loads(text)["signals"]["frames"]["hold"][:2], [None, 0.75]
        )
        self.assertEqual(cs_signals.signals_from_text(text), sample_file(frames=held))

    def test_no_hold_series_writes_no_hold_field(self) -> None:
        doc = sample_doc()
        self.assertNotIn("hold", doc["signals"]["frames"])
        frames = parse(doc).signals.frames
        assert frames is not None
        self.assertIsNone(frames.hold)

    def test_a_file_without_a_hold_series_loads(self) -> None:
        # No hold series: three lists and the same schema.
        doc = sample_doc()
        doc["signals"]["frames"] = {
            "scores": [0.0, 4.25],
            "skips": [None, None],
            "seconds": [0.0, 0.04],
        }
        frames = parse(doc).signals.frames
        assert frames is not None
        self.assertEqual((frames.scores, frames.hold), ((0.0, 4.25), None))

    def test_a_motion_series_reads_back_equal_unknown_values_included(self) -> None:
        moved = FRAMES._replace(
            hold=(math.nan, 0.75, 0.5, math.nan),
            motion=(math.nan, math.nan, 0.25, math.nan),
        )
        text = cs_signals.signals_to_text(sample_file(frames=moved))
        self.assertEqual(
            json.loads(text)["signals"]["frames"]["motion"], [None, None, 0.25, None]
        )
        self.assertEqual(cs_signals.signals_from_text(text), sample_file(frames=moved))

    def test_no_motion_series_writes_no_motion_field_and_reads_none(self) -> None:
        held = FRAMES._replace(hold=(math.nan, 0.75, 0.5, math.nan))
        doc = json.loads(cs_signals.signals_to_text(sample_file(frames=held)))
        self.assertNotIn("motion", doc["signals"]["frames"])
        frames = parse(doc).signals.frames
        assert frames is not None
        self.assertIsNone(frames.motion)

    def test_an_audio_step_series_reads_back_equal_unknown_values_included(
        self,
    ) -> None:
        stepped = FRAMES._replace(
            audio_step=(math.nan, math.nan, 0.04, math.nan),
        )
        text = cs_signals.signals_to_text(sample_file(frames=stepped))
        self.assertEqual(
            json.loads(text)["signals"]["frames"]["audio_step"],
            [None, None, 0.04, None],
        )
        self.assertEqual(
            cs_signals.signals_from_text(text), sample_file(frames=stepped)
        )

    def test_a_motion_series_without_a_hold_series_reads_back_equal(self) -> None:
        moved = FRAMES._replace(motion=(math.nan, 0.5, math.nan, math.nan))
        text = cs_signals.signals_to_text(sample_file(frames=moved))
        self.assertNotIn("hold", json.loads(text)["signals"]["frames"])
        self.assertEqual(cs_signals.signals_from_text(text), sample_file(frames=moved))

    def test_no_stamp_box_reads_back_as_none(self) -> None:
        bare = replace(sample_file(), stamp_box=None)
        text = cs_signals.signals_to_text(bare)
        self.assertEqual(cs_signals.signals_from_text(text), bare)

    def test_the_file_is_standard_json_an_unknown_skip_is_null(self) -> None:
        text = cs_signals.signals_to_text(sample_file())
        self.assertNotIn("NaN", text)
        doc = json.loads(text)
        self.assertEqual(doc["signals"]["frames"]["skips"][0], None)
        self.assertEqual((doc["schema"], doc["kind"]), (1, "camsplit-signals"))

    def test_any_frame_value_that_is_not_finite_is_written_as_null(self) -> None:
        odd = FrameScores((math.inf, 1.0), (-math.inf, math.nan), (0.0, 0.04))
        doc = json.loads(cs_signals.signals_to_text(sample_file(frames=odd)))
        self.assertEqual(doc["signals"]["frames"]["scores"], [None, 1.0])
        self.assertEqual(doc["signals"]["frames"]["skips"], [None, None])

    def test_a_nan_or_infinity_token_is_refused(self) -> None:
        text = json.dumps(sample_doc()).replace("null, 5.0", "NaN, 5.0")
        with self.assertRaises(InputError) as caught:
            cs_signals.signals_from_text(text)
        self.assertIn("NaN", str(caught.exception))

    def test_save_then_load_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.json"
            cs_signals.save_signals(path, sample_file())
            self.assertEqual(cs_signals.load_signals(path), sample_file())

    def test_save_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.json"
            path.write_text("kept", encoding="utf-8", newline="\n")
            with self.assertRaises(UsageError):
                cs_signals.save_signals(path, sample_file())
            self.assertEqual(path.read_text(encoding="utf-8"), "kept")


class RefusalTests(unittest.TestCase):
    def assert_refused(self, doc: object, words: str) -> None:
        """Parsing `doc` raises InputError whose message holds `words`."""
        with self.assertRaises(InputError) as caught:
            parse(doc)
        self.assertIn(words, str(caught.exception))

    def edited(self, *path: str | int, value: object) -> dict[str, Any]:
        """The sample document with the leaf at `path` set to `value`."""
        doc = sample_doc()
        target: Any = doc
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        return doc

    def test_a_missing_file_is_an_input_error_naming_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.json"
            with self.assertRaises(InputError) as caught:
                cs_signals.load_signals(path)
        self.assertIn(str(path), str(caught.exception))

    def test_text_that_is_not_json_is_refused(self) -> None:
        with self.assertRaises(InputError) as caught:
            cs_signals.signals_from_text("{not json")
        self.assertIn("not valid JSON", str(caught.exception))

    def test_nesting_too_deep_to_parse_is_refused_not_a_crash(self) -> None:
        with self.assertRaises(InputError) as caught:
            cs_signals.signals_from_text(DEEP_NESTING)
        self.assertIn("not valid JSON", str(caught.exception))

    def test_a_key_given_twice_in_one_object_is_refused(self) -> None:
        text = json.dumps(sample_doc()).replace(
            '"slug": "family_tape_1"', '"slug": "a", "slug": "b"'
        )
        with self.assertRaises(InputError) as caught:
            cs_signals.signals_from_text(text)
        self.assertIn("key 'slug' appears twice", str(caught.exception))

    def test_a_document_that_is_not_an_object_is_refused(self) -> None:
        self.assert_refused([1, 2], "must be an object")

    def test_an_unknown_schema_version_is_refused(self) -> None:
        self.assert_refused(self.edited("schema", value=2), "schema must be 1")
        self.assert_refused(self.edited("schema", value=True), "schema must be 1")

    def test_another_kind_of_file_is_refused(self) -> None:
        self.assert_refused(self.edited("kind", value="camsplit-plan"), "kind")

    def test_a_missing_field_is_refused_by_name(self) -> None:
        doc = sample_doc()
        del doc["signals"]["step"]
        self.assert_refused(doc, "signals.step is missing")

    def test_an_unknown_field_is_refused_by_name(self) -> None:
        self.assert_refused(self.edited("extra", value=1), "extra is not a known field")

    def test_bad_values_are_refused_by_name(self) -> None:
        cases: list[tuple[tuple[str | int, ...], object, str]] = [
            (("tool_version",), 3, "tool_version must be a string"),
            (("slug",), "Not A Slug", "slug"),
            (("stamp_box",), [1, 2], "stamp_box"),
            (("stamp_box",), [1, 2, 0, 4], "stamp_box[2]"),
            (("settings",), [], "settings must be an object"),
            (("tape", "size"), -1, "tape.size"),
            (("tape", "size"), 1.5, "tape.size"),
            (("tape", "head_sha256"), "xyz", "tape.head_sha256"),
            (("tape", "duration"), "6", "tape.duration"),
            (("signals", "step"), 0, "signals.step must be a number above 0"),
            (("signals", "duration"), -1.0, "signals.duration"),
            (("signals", "junk"), {}, "signals.junk must be a list"),
            (("signals", "junk", 0), 3, "signals.junk[0] must be an object"),
            (("signals", "junk", 1, "kind"), "fog", "signals.junk[1].kind"),
            (("signals", "junk", 1, "t"), True, "signals.junk[1].t"),
            (("signals", "junk", 1, "t"), 10**400, "signals.junk[1].t"),
            (("signals", "cuts", 0, "source"), None, "signals.cuts[0].source"),
            (("signals", "clock", 0, "stamp"), "June", "signals.clock[0].stamp"),
            (("signals", "clock", 0, "stamp"), 7, "signals.clock[0].stamp"),
            (("signals", "clock", 1, "day"), "1997-13-01", "signals.clock[1].day"),
            (("signals", "clock", 1, "text"), None, "signals.clock[1].text"),
            (("signals", "frames"), [], "signals.frames must be an object"),
            (("signals", "frames", "scores", 1), "4", "signals.frames.scores[1]"),
            (("signals", "frames", "scores"), [1.0], "same length"),
            (("signals", "frames", "seconds", 1), None, "seconds must be finite"),
            (("signals", "frames", "seconds", 2), 0.01, "and non-decreasing"),
            (("signals", "frames", "hold"), [0.5], "same length"),
            (("signals", "frames", "hold"), {}, "signals.frames.hold must be a list"),
            (("signals", "frames", "hold"), [0.5, "x", 1.0, 1.0], "frames.hold[1]"),
            (("signals", "frames", "motion"), [0.5], "same length"),
            (("signals", "frames", "motion"), {}, "frames.motion must be a list"),
            (("signals", "frames", "motion"), [0.5, "x", 1, 1], "frames.motion[1]"),
        ]
        for path, value, words in cases:
            with self.subTest(path=path, value=value):
                self.assert_refused(self.edited(*path, value=value), words)


class PlanFromSignalsTests(unittest.TestCase):
    def test_the_plan_is_the_decision_on_the_saved_signals(self) -> None:
        cfg = replace(DecideConfig(), min_clip_s=0.0)
        plan = cs_signals.plan_from_signals(sample_file(), cfg, {"k": 1}, "2.0.0")
        decision = cs_decide.decide(sample_signals(), cfg)
        want = cs_plan.build_plan(
            TAPE, "family_tape_1", (40, 400, 220, 60), decision, {"k": 1}, "2.0.0"
        )
        self.assertEqual(plan, want)
        self.assertTrue(plan.clips)

    def test_the_plan_snaps_dates_at_the_recorded_cut_thresholds(self) -> None:
        # The snap suite's sub-threshold cut: at the default thresholds it takes the date
        # mark; at the doubled thresholds analyze recorded, it is too weak to.
        dated = replace(sample_file(), signals=dated_tape(scores({93: 20.0})))
        doubled: dict[str, object] = {"cut_threshold": 6.0, "cut_pair_threshold": 12.0}
        for recorded, mark in (({}, 9.3), (doubled, 9.5)):
            saved = replace(dated, settings=recorded)
            plan = cs_signals.plan_from_signals(saved, AT_HALF, {}, "2.0.0")
            self.assertEqual([b.start for b in plan.boundaries], [mark])


class RecordedRuleTests(unittest.TestCase):
    def test_the_recorded_thresholds_make_the_rule(self) -> None:
        settings: dict[str, object] = {"cut_threshold": 2.0, "cut_pair_threshold": 4}
        self.assertEqual(cs_signals.recorded_rule(settings), PairRule(2.0, 4.0))

    def test_no_recorded_thresholds_are_the_detector_defaults(self) -> None:
        self.assertEqual(cs_signals.recorded_rule({}), PairRule())

    def test_a_bad_recorded_threshold_is_refused_by_name(self) -> None:
        for bad in ("3", 0, -1.0, True):
            with self.subTest(bad=bad), self.assertRaises(InputError) as caught:
                cs_signals.recorded_rule({"cut_pair_threshold": bad})
            self.assertIn("settings.cut_pair_threshold", str(caught.exception))


def _leaf_paths(
    value: object, path: tuple[str | int, ...] = ()
) -> list[tuple[str | int, ...]]:
    """Every path from the document's root to a leaf, an empty list, or an empty object."""
    if isinstance(value, dict) and value:
        return [p for k, v in value.items() for p in _leaf_paths(v, (*path, k))]
    if isinstance(value, list) and value:
        return [p for i, v in enumerate(value) for p in _leaf_paths(v, (*path, i))]
    return [path]


_JSON = st.recursive(
    st.none() | st.booleans() | st.floats() | st.integers() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(), inner, max_size=3)
    ),
    max_leaves=10,
)


def _replace(doc: Any, path: tuple[str | int, ...], value: object) -> Any:
    """`doc` with the leaf at `path` replaced by `value`."""
    target = doc
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return doc


class FuzzTests(unittest.TestCase):
    @settings(max_examples=300, deadline=None)
    @given(st.sampled_from(_leaf_paths(sample_doc())), _JSON)
    def test_fuzz_signals_from_text(
        self, path: tuple[str | int, ...], value: object
    ) -> None:
        # One leaf of a valid file becomes arbitrary JSON: it is refused by name, or it
        # reads as a file that writes out and reads back to itself.
        text = json.dumps(_replace(sample_doc(), path, value))
        try:
            saved = cs_signals.signals_from_text(text)
        except InputError:
            return
        again = cs_signals.signals_from_text(cs_signals.signals_to_text(saved))
        self.assertEqual(again, saved)

    @settings(max_examples=100, deadline=None)
    @given(_JSON)
    def test_arbitrary_json_is_refused(self, value: object) -> None:
        # Arbitrary JSON lacks the schema key, so it can only be refused, never crash.
        with self.assertRaises(InputError):
            cs_signals.signals_from_text(json.dumps(value))


if __name__ == "__main__":
    unittest.main()
