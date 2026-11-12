"""Tests for plan.json validation: every bad field or hand edit is refused by name."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_plan  # noqa: E402 - import follows the sys.path bootstrap above
from _plan_fixtures import TempCase, decision, sample_doc  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap
from cs_types import Decision  # noqa: E402 - same bootstrap


#: A document nested far past the JSON parser's recursion limit.
DEEP_NESTING = '{"a":' * 200_000 + "1" + "}" * 200_000


def build_from(dec: Decision) -> cs_plan.Plan:
    """A plan built from `dec` with the sample plan's tape and settings."""
    tape = cs_plan.TapeId("tape.mp4", 1234, 30.0, "ab" * 32)
    return cs_plan.build_plan(tape, "family", None, dec, {}, "0.1.0")


def _load(doc: object) -> cs_plan.Plan:
    """Parse `doc` as plan.json text."""
    return cs_plan.plan_from_text(json.dumps(doc))


class RefusalCase(unittest.TestCase):
    """A case that asserts a document is refused with a matching message."""

    def assert_refused(self, doc: object, pattern: str) -> None:
        """Loading `doc` raises InputError whose message matches `pattern`."""
        with self.assertRaisesRegex(InputError, pattern):
            _load(doc)

    def assert_text_refused(self, text: str, pattern: str) -> None:
        """Loading the raw `text` raises InputError whose message matches `pattern`."""
        with self.assertRaisesRegex(InputError, pattern):
            cs_plan.plan_from_text(text)


class FileErrorTests(TempCase):
    def test_malformed_json(self) -> None:
        self.path.write_text("{not json", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(InputError, "not valid JSON"):
            cs_plan.load_plan(self.path)

    def test_unreadable_file(self) -> None:
        with self.assertRaisesRegex(InputError, "cannot read"):
            cs_plan.load_plan(self.dir / "absent.json")


class TopLevelTests(RefusalCase):
    def test_missing_clips(self) -> None:
        doc = sample_doc()
        del doc["clips"]
        self.assert_refused(doc, "clips")

    def test_wrong_schema(self) -> None:
        doc = sample_doc()
        doc["schema"] = 2
        self.assert_refused(doc, "schema")

    def test_bool_schema_is_not_an_int(self) -> None:
        doc = sample_doc()
        doc["schema"] = True
        self.assert_refused(doc, "schema")

    def test_top_level_must_be_an_object(self) -> None:
        self.assert_refused([], "plan")

    def test_bad_field_types(self) -> None:
        cases: list[tuple[str, Any, str]] = [
            ("tool_version", 1, "tool_version"),
            ("stamp_box", [1, 2, 3], "stamp_box"),
            ("stamp_box", [1, 2, 3, 4.5], r"stamp_box\[3\]"),
            ("stamp_box", [1, 2, 0, 4], r"stamp_box\[2\]"),
            ("stamp_box", [1, 2, 3, 0], r"stamp_box\[3\]"),
            ("settings", [], "settings"),
            ("boundaries", {}, "boundaries"),
        ]
        for key, value, pattern in cases:
            with self.subTest(key=key, value=value):
                doc = sample_doc()
                doc[key] = value
                self.assert_refused(doc, pattern)

    def test_bad_slugs(self) -> None:
        for slug in ("../x", "a/b", "", "A", "a__b", "_a", 3):
            with self.subTest(slug=slug):
                doc = sample_doc()
                doc["slug"] = slug
                self.assert_refused(
                    doc,
                    "plan field slug must be lowercase letters, digits, and single "
                    "underscores",
                )

    def test_good_slug_is_kept(self) -> None:
        doc = sample_doc()
        doc["slug"] = "family_2000_a"
        self.assertEqual(_load(doc).slug, "family_2000_a")


class NumberTests(RefusalCase):
    def test_huge_integer_is_refused_not_a_crash(self) -> None:
        doc = sample_doc()
        doc["clips"][0]["end"] = int("1" + "0" * 400)
        self.assert_refused(doc, r"clips\[0\]\.end")

    def test_nan_and_infinity_are_refused(self) -> None:
        for word in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(word=word):
                text = json.dumps(sample_doc()).replace('"end": 10.0', f'"end": {word}')
                self.assert_text_refused(text, word)

    def test_duplicate_key_is_refused(self) -> None:
        text = json.dumps(sample_doc()).replace(
            '"slug": "family"', '"slug": "a", "slug": "b"'
        )
        self.assert_text_refused(text, "slug.*twice")

    def test_nesting_too_deep_to_parse_is_refused_not_a_crash(self) -> None:
        # Deep enough to exhaust the parser's recursion limit, which raises RecursionError.
        self.assert_text_refused(DEEP_NESTING, "not valid JSON")


class ObjectTests(RefusalCase):
    def test_bad_nested_fields(self) -> None:
        cases: list[tuple[str, Any, str]] = [
            ("size", "1", r"tape\.size"),
            ("duration", True, r"tape\.duration"),
            ("head_sha256", "xyz", r"tape\.head_sha256"),
            ("size", -1, r"tape\.size"),
        ]
        for field, value, pattern in cases:
            with self.subTest(field=field, value=value):
                doc = sample_doc()
                doc["tape"][field] = value
                self.assert_refused(doc, pattern)

    def test_unknown_keys_are_refused(self) -> None:
        cases: list[tuple[list[Any], str]] = [
            ([], "plan field extra is not a known field"),
            (["tape"], r"plan field tape\.extra is not a known field"),
            (
                ["boundaries", 0],
                r"plan field boundaries\[0\]\.extra is not a known field",
            ),
            (["rejected", 0], r"plan field rejected\[0\]\.extra is not a known field"),
            (["dropped", 0], r"plan field dropped\[0\]\.extra is not a known field"),
            (["clips", 0], r"plan field clips\[0\]\.extra is not a known field"),
        ]
        for keys, pattern in cases:
            with self.subTest(keys=keys):
                doc = sample_doc()
                target = doc
                for key in keys:
                    target = target[key]
                target["extra"] = 1
                self.assert_refused(doc, pattern)

    def test_settings_may_hold_any_keys(self) -> None:
        doc = sample_doc()
        doc["settings"] = {"anything": [1, {"b": None}]}
        self.assertEqual(_load(doc).settings, {"anything": [1, {"b": None}]})

    def test_list_item_must_be_an_object(self) -> None:
        doc = sample_doc()
        doc["clips"][0] = 3
        self.assert_refused(doc, r"clips\[0\]")


class ItemTests(RefusalCase):
    def test_bad_list_items(self) -> None:
        cases: list[tuple[str, str, Any, str]] = [
            ("boundaries", "kind", "splice", r"boundaries\[0\]\.kind"),
            ("boundaries", "confidence", "low", r"boundaries\[0\]\.confidence"),
            ("boundaries", "end", 9.0, r"boundaries\[0\]\.end"),
            ("boundaries", "end", 31.0, r"boundaries\[0\]\.end is past"),
            ("rejected", "reason", None, r"rejected\[0\]\.reason"),
            ("rejected", "t", 30.5, r"rejected\[0\]\.t is past"),
            ("dropped", "reason", None, r"dropped\[0\]\.reason"),
            ("dropped", "start", -1.0, r"dropped\[0\]\.start"),
            ("dropped", "end", 30.5, r"dropped\[0\]\.end is past"),
            ("dropped", "end", 10.0, r"dropped\[0\]\.end"),
            ("clips", "flags", "short", r"clips\[0\]\.flags"),
            ("clips", "flags", [1], r"clips\[0\]\.flags\[0\]"),
            ("clips", "first_stamp", "Christmas", r"clips\[0\]\.first_stamp"),
            ("clips", "first_stamp", 5, r"clips\[0\]\.first_stamp"),
            ("clips", "start", -1.0, r"clips\[0\]\.start"),
            ("clips", "trim_head", -0.5, r"clips\[0\]\.trim_head"),
            ("clips", "trim_head", 9.6, r"clips\[0\]\.trim_head"),
        ]
        for key, field, value, pattern in cases:
            with self.subTest(field=field, value=value):
                doc = sample_doc()
                doc[key][0][field] = value
                self.assert_refused(doc, pattern)

    def test_a_flag_camsplit_never_writes_is_refused_naming_the_accepted(self) -> None:
        # A flag reaches splits.csv; "=1+1" there is a formula to a spreadsheet.
        for flag in ("=1+1", "keep", ""):
            with self.subTest(flag=flag):
                doc = sample_doc()
                doc["clips"][0]["flags"] = ["short", flag]
                with self.assertRaisesRegex(
                    InputError, r"clips\[0\]\.flags\[1\] must be one of short$"
                ) as caught:
                    _load(doc)
                self.assertEqual(caught.exception.exit_code, 2)

    def test_the_flags_camsplit_writes_load(self) -> None:
        doc = sample_doc()
        doc["clips"][0]["flags"] = ["short"]
        self.assertEqual(_load(doc).clips[0].flags, ("short",))

    def test_end_not_after_start_names_the_clip(self) -> None:
        doc = sample_doc()
        doc["clips"][1]["end"] = 11.5
        self.assert_refused(doc, r"clips\[1\]\.end")

    def test_overlapping_clips(self) -> None:
        doc = sample_doc()
        doc["clips"][1]["start"] = 9.0
        self.assert_refused(doc, r"clips\[1\]\.start.*overlaps")

    def test_clip_end_past_the_tape(self) -> None:
        doc = sample_doc()
        doc["clips"][1]["end"] = 30.5
        self.assert_refused(
            doc, r"plan field clips\[1\]\.end is past the tape's duration \(30\.0 s\)"
        )

    def test_clip_start_past_the_tape(self) -> None:
        doc = sample_doc()
        doc["clips"][1].update(start=31.0, end=32.0)
        self.assert_refused(doc, r"clips\[1\]\.start is past the tape's duration")

    def test_clip_ending_at_the_tape_end_is_kept(self) -> None:
        self.assertEqual(_load(sample_doc()).clips[1].end, 30.0)


class DayStampTests(RefusalCase):
    """A date-only stamp's first_stamp is the day alone, `YYYY-MM-DD`."""

    def test_a_date_only_first_stamp_is_written_as_the_day(self) -> None:
        clip = replace(decision().clips[0], first_stamp=date(1997, 6, 14))
        built = build_from(replace(decision(), clips=(clip,)))
        self.assertEqual(built.clips[0].first_stamp, "1997-06-14")

    def test_a_day_and_a_full_stamp_both_load(self) -> None:
        for stamp in ("1997-06-14", "1997-06-14T15:41:07"):
            with self.subTest(stamp=stamp):
                doc = sample_doc()
                doc["clips"][0]["first_stamp"] = stamp
                self.assertEqual(_load(doc).clips[0].first_stamp, stamp)

    def test_a_day_that_does_not_exist_is_refused(self) -> None:
        doc = sample_doc()
        doc["clips"][0]["first_stamp"] = "1997-06-31"
        self.assert_refused(doc, r"clips\[0\]\.first_stamp")


if __name__ == "__main__":
    unittest.main()
