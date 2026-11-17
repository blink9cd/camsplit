"""Tests for cs_truth: reading a reviewed boundary list, checking its tape, and scoring.

Every list here is synthetic: invented tape names, sizes, digests, and judgments.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_truth  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap
from cs_truth import Entry, TruthScore  # noqa: E402 - same bootstrap
from cs_types import Boundary  # noqa: E402 - same bootstrap

#: A made-up digest, the shape of a SHA-256 and nothing more.
DIGEST = "ab" * 32
#: The first two list entries as a refusal names them, by their position from 1.
# prose: ignore[entry-tag] a list entry's position in an error message, not a pointer
FIRST, SECOND = "entry 1", "entry 2"


def sample_doc() -> dict[str, Any]:
    """A valid reviewed boundary list with one entry of each verdict."""
    return {
        "schema": 1,
        "kind": "camsplit-reviewed-boundaries",
        "tape": {"name": "tape.mp4", "size": 123, "sha256": DIGEST},
        "entries": [
            {"start": 2.0, "end": 2.0, "verdict": "real", "judged_by": "assisted",
             "evidence": "picture cut, clock jumps"},
            {"start": 5.0, "end": 6.5, "verdict": "not_real", "judged_by": "self",
             "evidence": ""},
            {"start": 9.0, "end": 9.0, "verdict": "likely", "judged_by": "assisted",
             "evidence": "date jump"},
            {"start": 12.0, "end": 12.0, "verdict": "unsure", "judged_by": "self",
             "evidence": "dark frames"},
        ],
    }  # fmt: skip


def _text(doc: object) -> str:
    """`doc` as the JSON text a list file holds."""
    return json.dumps(doc)


def _boundary(start: float, end: float) -> Boundary:
    """A plan boundary over [start, end]."""
    return Boundary(start, end, "cut", "high", "")


def _entry(start: float, end: float, verdict: str) -> Entry:
    """A list entry judged with assistance, with no evidence."""
    return Entry(start, end, verdict, "assisted", "")


class ParseTests(unittest.TestCase):
    def test_a_valid_list_parses_to_its_tape_and_entries(self) -> None:
        got = cs_truth.parse_truth(_text(sample_doc()))
        self.assertEqual(got.tape, cs_truth.TapeRef("tape.mp4", 123, DIGEST))
        self.assertEqual(
            got.entries[0],
            Entry(2.0, 2.0, "real", "assisted", "picture cut, clock jumps"),
        )
        self.assertEqual(
            [e.verdict for e in got.entries], ["real", "not_real", "likely", "unsure"]
        )

    def test_unknown_keys_on_an_entry_or_the_list_are_ignored(self) -> None:
        doc = sample_doc()
        doc["entries"][0]["superseded"] = {"verdict": "unsure", "judged_by": "assisted"}
        doc["note"] = "kept for the reviewer"
        got = cs_truth.parse_truth(_text(doc))
        self.assertEqual(got, cs_truth.parse_truth(_text(sample_doc())))

    def test_an_empty_list_of_entries_is_valid(self) -> None:
        doc = sample_doc()
        doc["entries"] = []
        self.assertEqual(cs_truth.parse_truth(_text(doc)).entries, ())

    def test_an_uppercase_digest_is_read_as_lowercase(self) -> None:
        doc = sample_doc()
        doc["tape"]["sha256"] = DIGEST.upper()
        self.assertEqual(cs_truth.parse_truth(_text(doc)).tape.sha256, DIGEST)

    def test_a_point_entry_and_equal_starts_are_allowed(self) -> None:
        doc = sample_doc()
        doc["entries"][1]["start"] = 2.0
        got = cs_truth.parse_truth(_text(doc))
        self.assertEqual((got.entries[0].start, got.entries[1].start), (2.0, 2.0))

    def test_each_malformed_list_is_refused_naming_the_problem(self) -> None:
        cases: list[tuple[str, Any, str]] = [
            ("kind", "camsplit-plan", "kind must be"),
            ("schema", 2, "schema must be 1"),
            ("schema", True, "schema must be 1"),
            ("tape", "tape.mp4", "tape must be an object"),
            ("tape.name", "", "tape.name must be"),
            ("tape.size", -1, "tape.size must be"),
            ("tape.size", 1.5, "tape.size must be"),
            ("tape.size", False, "tape.size must be"),
            ("tape.sha256", "abc", "tape.sha256 must be"),
            ("tape.sha256", 7, "tape.sha256 must be"),
            ("entries", {}, "entries must be a list"),
            ("entries.0", "real", f"{FIRST} must be an object"),
            ("entries.0.start", -0.5, f"{FIRST}: start must be"),
            ("entries.0.start", "2", f"{FIRST}: start must be"),
            ("entries.0.end", float("inf"), "the list holds Infinity"),
            ("entries.0.end", True, f"{FIRST}: end must be"),
            ("entries.0.start", 3.0, f"{FIRST}: start is after its end"),
            ("entries.0.verdict", "maybe", f"{FIRST}: unknown verdict 'maybe'"),
            ("entries.0.judged_by", "robot", f"{FIRST}: judged_by must be"),
            ("entries.0.evidence", None, f"{FIRST}: evidence must be a string"),
            ("entries.1.start", 1.0, f"{SECOND} starts before {FIRST}"),
        ]
        for field, value, want in cases:
            with self.subTest(field=field, value=value):
                with self.assertRaises(InputError) as caught:
                    cs_truth.parse_truth(_malformed(field, value))
                self.assertIn(want, str(caught.exception))

    def test_text_that_is_not_one_json_object_is_refused(self) -> None:
        for text, want in (
            ("not json", "not valid JSON"),
            ("[]", "the list must be an object"),
        ):
            with self.subTest(text=text), self.assertRaises(InputError) as caught:
                cs_truth.parse_truth(text)
            self.assertIn(want, str(caught.exception))

    def test_a_key_given_twice_in_one_object_is_refused(self) -> None:
        text = _text(sample_doc()).replace('"schema": 1', '"schema": 1, "schema": 1')
        with self.assertRaises(InputError) as caught:
            cs_truth.parse_truth(text)
        self.assertIn("key 'schema' appears twice", str(caught.exception))

    def test_nan_or_infinity_is_refused_even_in_an_ignored_key(self) -> None:
        for word in ("NaN", "Infinity", "-Infinity"):
            doc = sample_doc()
            doc["note"] = "placeholder"
            text = _text(doc).replace('"placeholder"', word)
            with self.subTest(word=word), self.assertRaises(InputError) as caught:
                cs_truth.parse_truth(text)
            self.assertIn(word, str(caught.exception))

    def test_a_missing_field_is_named(self) -> None:
        for path, key in (
            ((), "kind"),
            (("tape",), "size"),
            (("entries", 0), "verdict"),
        ):
            doc = sample_doc()
            target: Any = doc
            for step in path:
                target = target[step]
            del target[key]
            with self.subTest(key=key), self.assertRaises(InputError) as caught:
                cs_truth.parse_truth(_text(doc))
            self.assertIn(f"{key} is missing", str(caught.exception))

    def test_a_huge_integer_time_is_refused_not_overflowed(self) -> None:
        with self.assertRaises(InputError):
            cs_truth.parse_truth(_malformed("entries.0.end", 10**400))


class JudgeWordTests(unittest.TestCase):
    """`judged_by` reads self and assisted, and the legacy owner and session as those."""

    def test_self_and_assisted_are_read_as_written(self) -> None:
        got = cs_truth.parse_truth(_text(sample_doc()))
        self.assertEqual(
            [e.judged_by for e in got.entries], ["assisted", "self", "assisted", "self"]
        )

    def test_owner_is_read_as_self_and_session_as_assisted(self) -> None:
        doc = sample_doc()
        for entry, legacy in zip(
            doc["entries"], ("session", "owner", "session", "owner"), strict=True
        ):
            entry["judged_by"] = legacy
        got = cs_truth.parse_truth(_text(doc))
        self.assertEqual(got, cs_truth.parse_truth(_text(sample_doc())))

    def test_another_word_is_refused_naming_the_accepted_words(self) -> None:
        for word in ("robot", "Self", "OWNER", ""):
            with self.subTest(word=word), self.assertRaises(InputError) as caught:
                cs_truth.parse_truth(_malformed("entries.0.judged_by", word))
            message = str(caught.exception)
            self.assertIn(f"{FIRST}: judged_by must be self or assisted", message)
            self.assertIn("owner", message)
            self.assertIn("session", message)


def _malformed(field: str, value: Any) -> str:
    """The sample list's text with the dotted `field` set to `value`."""
    doc = sample_doc()
    *parents, last = field.split(".")
    target: Any = doc
    for step in parents:
        target = target[int(step)] if step.isdigit() else target[step]
    target[int(last) if last.isdigit() else last] = value
    return _text(doc)


_JSON = st.recursive(
    st.none() | st.booleans() | st.floats() | st.integers() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(), inner, max_size=3)
    ),
    max_leaves=10,
)
_LEAVES = [
    "kind", "schema", "tape", "tape.name", "tape.size", "tape.sha256", "entries",
    "entries.0", "entries.0.start", "entries.0.end", "entries.0.verdict",
    "entries.0.judged_by", "entries.0.evidence", "entries.1.start",
]  # fmt: skip


class FuzzTests(unittest.TestCase):
    @settings(max_examples=300, deadline=None)
    @given(st.sampled_from(_LEAVES), _JSON)
    def test_fuzz_parse_truth(self, field: str, value: object) -> None:
        # One field of a valid list becomes arbitrary JSON: the list is refused with an
        # InputError, or it parses to entries that are each well-formed and in order.
        try:
            got = cs_truth.parse_truth(_malformed(field, value))
        except InputError:
            return
        starts = [e.start for e in got.entries]
        self.assertEqual(starts, sorted(starts))
        for entry in got.entries:
            self.assertLessEqual(0.0, entry.start)
            self.assertLessEqual(entry.start, entry.end)
            self.assertIn(entry.verdict, cs_truth.VERDICTS)
            self.assertIn(entry.judged_by, {"self", "assisted"})

    @settings(max_examples=100, deadline=None)
    @given(st.text(max_size=60))
    def test_arbitrary_text_is_refused_or_parsed(self, text: str) -> None:
        try:
            cs_truth.parse_truth(text)
        except InputError:
            pass


class LoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.tmp / "tape.boundaries.json"

    def test_a_list_file_is_read(self) -> None:
        self.path.write_text(_text(sample_doc()), encoding="utf-8", newline="\n")
        got = cs_truth.load_truth(self.path)
        self.assertEqual((len(got.entries), got.file), (4, "tape.boundaries.json"))

    def test_a_problem_names_the_file(self) -> None:
        self.path.write_text(_malformed("schema", 9), encoding="utf-8", newline="\n")
        with self.assertRaises(InputError) as caught:
            cs_truth.load_truth(self.path)
        self.assertIn(str(self.path), str(caught.exception))
        self.assertIn("schema must be 1", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_a_missing_or_non_utf8_file_is_an_input_error(self) -> None:
        with self.assertRaises(InputError) as caught:
            cs_truth.load_truth(self.path)
        self.assertIn(str(self.path), str(caught.exception))
        self.path.write_bytes(b"\xff\xfe{")
        with self.assertRaises(InputError) as caught:
            cs_truth.load_truth(self.path)
        self.assertIn("UTF-8", str(caught.exception))


class CheckTapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = cs_truth.parse_truth(_text(sample_doc()))
        self.path, self.tape = Path("t.boundaries.json"), Path("in/tape.mp4")

    def test_the_same_size_and_digest_pass_whatever_the_tape_is_called(self) -> None:
        cs_truth.check_tape(
            self.truth,
            self.path,
            Path("renamed.mp4"),
            cs_area.InputPrint(123, 0, DIGEST),
        )

    def test_another_size_or_digest_is_refused_naming_both_files(self) -> None:
        prints = (
            cs_area.InputPrint(124, 0, DIGEST),
            cs_area.InputPrint(123, 0, "c" * 64),
        )
        for got in prints:
            with self.subTest(got=got), self.assertRaises(InputError) as caught:
                cs_truth.check_tape(self.truth, self.path, self.tape, got)
            message = str(caught.exception)
            self.assertIn(str(self.path), message)
            self.assertIn(str(self.tape), message)
            self.assertEqual(caught.exception.exit_code, 2)


class ScoreTests(unittest.TestCase):
    def test_each_boundary_is_matched_false_doubtful_or_unjudged(self) -> None:
        entries = (
            _entry(2.0, 2.0, "real"), _entry(5.0, 6.5, "not_real"),
            _entry(9.0, 9.0, "likely"), _entry(12.0, 12.0, "unsure"),
            _entry(20.0, 20.0, "real"),
        )  # fmt: skip
        boundaries = [_boundary(t, t) for t in (2.4, 7.2, 9.0, 12.9, 30.0)]
        got = cs_truth.score_truth(entries, boundaries, 1.0)
        self.assertEqual(
            got,
            TruthScore(
                recall=0.5, real=2, paired=(0, 1, 2, 3), missed=(4,),
                false=1, doubtful=2, unjudged=1,
            ),
        )  # fmt: skip

    def test_no_real_entries_is_full_recall(self) -> None:
        got = cs_truth.score_truth((_entry(1.0, 1.0, "not_real"),), [], 1.0)
        self.assertEqual((got.recall, got.real, got.missed), (1.0, 0, ()))

    def test_one_boundary_takes_one_entry_the_nearest(self) -> None:
        # One-to-one, as the hand cuts: the boundary is near both, and takes the real one.
        entries = (_entry(10.0, 10.0, "real"), _entry(10.9, 10.9, "not_real"))
        got = cs_truth.score_truth(entries, [_boundary(10.2, 10.2)], 1.0)
        self.assertEqual((got.paired, got.false, got.recall), ((0,), 0, 1.0))

    def test_a_boundary_losing_a_contested_entry_is_unjudged(self) -> None:
        # Both boundaries lie within tolerance of the one entry; the nearer takes it,
        # and the other, near only a taken entry, is unjudged, not matched, or false.
        got = cs_truth.score_truth(
            (_entry(10.0, 10.0, "real"),),
            [_boundary(10.1, 10.1), _boundary(10.8, 10.8)],
            1.0,
        )
        self.assertEqual(
            (got.paired, got.unjudged, got.false, got.doubtful), ((0,), 1, 0, 0)
        )

    def test_a_losing_boundary_falls_through_to_the_next_entry(self) -> None:
        # 10.8 loses the real entry to 10.1, then pairs with the not_real one 0.9 away.
        entries = (_entry(10.0, 10.0, "real"), _entry(11.7, 11.7, "not_real"))
        boundaries = [_boundary(10.1, 10.1), _boundary(10.8, 10.8)]
        got = cs_truth.score_truth(entries, boundaries, 1.0)
        self.assertEqual(
            (got.paired, got.false, got.unjudged, got.recall), ((0, 1), 1, 0, 1.0)
        )


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = (_entry(2.0, 2.0, "real"), _entry(5.0, 6.5, "real"),
                        _entry(9.0, 9.0, "unsure"))  # fmt: skip
        score = TruthScore(0.5, 2, (0, 2), (1,), 0, 1, 3)
        self.result = cs_truth.TruthResult("t.boundaries.json", self.entries, score)

    def test_the_lines_name_the_file_the_recall_each_miss_and_the_counts(self) -> None:
        self.assertEqual(
            cs_truth.truth_lines(self.result),
            [
                "truth list t.boundaries.json: recall 0.50 (1 of 2 real entries matched)",
                "missed real entry at 5.000-6.500 s",
                "false boundaries: 0, doubtful: 1, unjudged: 3",
            ],
        )

    def test_the_document_block_records_the_score_and_each_entry(self) -> None:
        self.assertEqual(
            cs_truth.truth_doc(self.result),
            {
                "file": "t.boundaries.json", "recall": 0.5, "real": 2, "matched": 1,
                "false": 0, "doubtful": 1, "unjudged": 3,
                "entries": [
                    {"start": 2.0, "end": 2.0, "verdict": "real", "matched": True},
                    {"start": 5.0, "end": 6.5, "verdict": "real", "matched": False},
                    {"start": 9.0, "end": 9.0, "verdict": "unsure", "matched": True},
                ],
            },
        )  # fmt: skip


if __name__ == "__main__":
    unittest.main()
