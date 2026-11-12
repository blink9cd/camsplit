"""Tests for cs_json_check: one set of validators, each message naming its document.

The plan, signals, and truth suites test each format's own fields; these test the
shared guards themselves, and that every document refuses the same inputs alike.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

from cs_errors import InputError  # noqa: E402 - import follows the sys.path bootstrap above
from cs_json_check import JsonCheck  # noqa: E402 - same bootstrap

#: A checker for a made-up document, so each message shows where its words come from.
CHECK = JsonCheck(document="memo", allows="memo.json", field="memo field ")
#: The same document, but one that reads a SHA-256 in either case.
ANY_CASE = JsonCheck(
    document="memo", allows="memo.json", field="memo field ", lowercase_hex=False
)
#: A document nested far past the JSON parser's recursion limit.
DEEP_NESTING = '{"a":' * 200_000 + "1" + "}" * 200_000
DIGEST = "ab" * 32


class CheckCase(unittest.TestCase):
    def assert_message(self, call: object, want: str) -> None:
        """Calling `call` raises InputError whose message is exactly `want`."""
        assert callable(call)
        with self.assertRaises(InputError) as caught:
            call()
        self.assertEqual(str(caught.exception), want)


class LoadTests(CheckCase):
    def test_an_object_is_returned_as_parsed(self) -> None:
        self.assertEqual(CHECK.load_object('{"a": [1, 2.5]}', "memo"), {"a": [1, 2.5]})

    def test_text_that_is_not_json_is_refused(self) -> None:
        with self.assertRaisesRegex(InputError, "^memo is not valid JSON: "):
            CHECK.load_object("{nope", "memo")

    def test_nesting_too_deep_to_parse_is_refused(self) -> None:
        with self.assertRaisesRegex(InputError, "^memo is not valid JSON: "):
            CHECK.load_object(DEEP_NESTING, "memo")

    def test_a_key_given_twice_is_refused(self) -> None:
        self.assert_message(
            lambda: CHECK.load_object('{"b": {"a": 1, "a": 1}}', "memo"),
            "memo key 'a' appears twice in one object",
        )

    def test_nan_and_infinity_are_refused(self) -> None:
        for word in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(word=word):
                self.assert_message(
                    lambda word=word: CHECK.load_object(f'{{"a": {word}}}', "memo"),
                    f"memo holds {word}, which is not a number memo.json allows",
                )

    def test_a_document_that_is_not_an_object_names_the_top(self) -> None:
        self.assert_message(
            lambda: CHECK.load_object("[]", "the memo"),
            "memo field the memo must be an object",
        )


class FieldTests(CheckCase):
    def test_get_names_the_missing_field(self) -> None:
        self.assertEqual(CHECK.get({"a": 1}, "a", "x."), 1)
        self.assert_message(
            lambda: CHECK.get({}, "a", "x."), "memo field x.a is missing"
        )

    def test_check_keys_names_the_first_unknown_key_in_order(self) -> None:
        CHECK.check_keys({"a": 1}, ("a", "b"), "")
        self.assert_message(
            lambda: CHECK.check_keys({"z": 1, "c": 2, "a": 3}, ("a",), "x."),
            "memo field x.c is not a known field",
        )

    def test_each_type_check_names_the_type(self) -> None:
        cases = [
            (CHECK.as_obj, [], "an object"),
            (CHECK.as_list, {}, "a list"),
            (CHECK.as_str, 1, "a string"),
        ]
        for check, value, kind in cases:
            with self.subTest(kind=kind):
                self.assert_message(
                    lambda check=check, value=value: check(value, "f"),
                    f"memo field f must be {kind}",
                )
        self.assertEqual(
            (CHECK.as_obj({}, "f"), CHECK.as_list([], "f"), CHECK.as_str("s", "f")),
            ({}, [], "s"),
        )

    def test_a_field_failure_opens_with_the_field_words(self) -> None:
        bare = JsonCheck(document="the list", allows="a list", field="")
        self.assertEqual(str(CHECK.fail("f", "is odd")), "memo field f is odd")
        self.assertEqual(str(bare.fail("tape.size", "is odd")), "tape.size is odd")


class NumberTests(CheckCase):
    def test_a_whole_number_is_at_least_its_minimum_and_never_a_bool(self) -> None:
        self.assertEqual(CHECK.as_int(3, "n", 3), 3)
        for value in (2, True, 1.0, "3"):
            with self.subTest(value=value):
                self.assert_message(
                    lambda value=value: CHECK.as_int(value, "n", 3),
                    "memo field n must be a whole number of at least 3",
                )

    def test_a_number_is_finite_and_never_a_bool(self) -> None:
        self.assertEqual(CHECK.as_number(-2, "n"), -2.0)
        for odd in (True, "1", None):
            with self.subTest(value=odd):
                self.assert_message(
                    lambda value=odd: CHECK.as_number(value, "n"),
                    "memo field n must be a number",
                )
        for value in (10**400, float("inf"), float("nan")):
            with self.subTest(value=value):
                self.assert_message(
                    lambda value=value: CHECK.as_number(value, "n"),
                    "memo field n must be a finite number",
                )

    def test_a_time_is_a_finite_number_of_at_least_0(self) -> None:
        self.assertEqual(CHECK.as_time(0, "t"), 0.0)
        for value in (-0.5, True, "1", 10**400, float("inf"), float("nan")):
            with self.subTest(value=value):
                self.assert_message(
                    lambda value=value: CHECK.as_time(value, "t"),
                    "memo field t must be a number of at least 0",
                )


class ShapeTests(CheckCase):
    def test_a_slug_is_lowercase_runs_joined_by_single_underscores(self) -> None:
        self.assertEqual(CHECK.as_slug("tape_2"), "tape_2")
        for value in ("Tape", "a__b", "_a", "", 7):
            with self.subTest(value=value):
                self.assert_message(
                    lambda value=value: CHECK.as_slug(value),
                    "memo field slug must be lowercase letters, digits, and single "
                    "underscores",
                )

    def test_a_digest_is_64_lowercase_hex_digits_by_default(self) -> None:
        self.assertEqual(CHECK.as_sha256(DIGEST, "h"), DIGEST)
        for value in (DIGEST.upper(), "ab", DIGEST + "a"):
            with self.subTest(value=value):
                self.assert_message(
                    lambda value=value: CHECK.as_sha256(value, "h"),
                    "memo field h must be 64 lowercase hex digits",
                )
        self.assert_message(
            lambda: CHECK.as_sha256(7, "h"), "memo field h must be a string"
        )

    def test_a_document_may_read_a_digest_in_either_case(self) -> None:
        self.assertEqual(ANY_CASE.as_sha256(DIGEST.upper(), "h"), DIGEST.upper())
        self.assert_message(
            lambda: ANY_CASE.as_sha256("xy" * 32, "h"),
            "memo field h must be 64 hex digits",
        )

    def test_a_box_is_null_or_four_whole_numbers_at_their_minima(self) -> None:
        self.assertIsNone(CHECK.as_box(None))
        self.assertEqual(CHECK.as_box([0, 0, 1, 1]), (0, 0, 1, 1))
        self.assert_message(
            lambda: CHECK.as_box([1, 2, 3]),
            "memo field stamp_box must hold four numbers or be null",
        )
        self.assert_message(
            lambda: CHECK.as_box([0, 0, 0, 1]),
            "memo field stamp_box[2] must be a whole number of at least 1",
        )


if __name__ == "__main__":
    unittest.main()
