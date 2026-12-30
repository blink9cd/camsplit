"""Tests for cs_recipe: a `synth --recipe` JSON list, parsed and validated into Segments."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_recipe  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import UsageError  # noqa: E402 - import follows the sys.path bootstrap above
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above

# Values a hand-written recipe entry plausibly holds, right and wrong, for the property test.
_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-3, 10),
    st.floats(allow_nan=True, allow_infinity=True),
    st.sampled_from(["rec", "snow", "blue", "black", "plaid", "1997-06-14T15:41:07"]),
    st.text(max_size=8),
)
_ENTRIES = st.dictionaries(
    st.sampled_from(["kind", "seconds", "epoch", "pattern", "tint"]), _VALUES
)
_RECIPES = st.one_of(st.text(), st.lists(_ENTRIES, max_size=4).map(json.dumps))


class ParseRecipeTests(unittest.TestCase):
    def test_valid_recipe(self) -> None:
        text = json.dumps(
            [
                {"kind": "rec", "seconds": 6, "epoch": "1997-06-14T15:41:07"},
                {"kind": "snow", "seconds": 1.5},
                {"kind": "rec", "seconds": 2, "epoch": "2001-01-01", "pattern": 3},
            ]
        )
        self.assertEqual(
            cs_recipe.parse_recipe(text),
            (
                Segment("rec", 6.0, datetime(1997, 6, 14, 15, 41, 7), 0),
                Segment("snow", 1.5),
                Segment("rec", 2.0, datetime(2001, 1, 1), 3),
            ),
        )

    def test_unknown_kind_is_usage_error(self) -> None:
        with self.assertRaisesRegex(UsageError, "kind"):
            cs_recipe.parse_recipe('[{"kind": "plaid", "seconds": 1}]')

    def test_non_positive_seconds_is_usage_error(self) -> None:
        with self.assertRaisesRegex(UsageError, "seconds"):
            cs_recipe.parse_recipe('[{"kind": "snow", "seconds": 0}]')

    def test_a_segment_over_the_cap_is_refused_naming_it(self) -> None:
        self.assertEqual(cs_recipe.MAX_RECIPE_S, 24 * 60 * 60)
        with self.assertRaisesRegex(UsageError, "recipe segment 1 .* cap of 86400 s"):
            cs_recipe.parse_recipe('[{"kind": "snow", "seconds": 86401}]')

    def test_a_recipe_over_the_cap_in_total_is_refused_naming_it(self) -> None:
        text = json.dumps([{"kind": "snow", "seconds": 50000}] * 2)
        with self.assertRaisesRegex(UsageError, "totals 100000 s, over the cap"):
            cs_recipe.parse_recipe(text)

    def test_a_recipe_of_exactly_the_cap_is_allowed(self) -> None:
        text = json.dumps([{"kind": "snow", "seconds": 43200}] * 2)
        self.assertEqual(len(cs_recipe.parse_recipe(text)), 2)

    def test_every_other_malformed_recipe_is_usage_error(self) -> None:
        bad = [
            "not json",
            "{}",
            "[]",
            "[3]",
            '[{"kind": "snow", "seconds": "2"}]',
            '[{"kind": "snow", "seconds": true}]',
            '[{"kind": "snow", "seconds": NaN}]',
            '[{"kind": "snow", "seconds": Infinity}]',
            '[{"kind": "rec", "seconds": 1}]',
            '[{"kind": "rec", "seconds": 1, "epoch": "soon"}]',
            '[{"kind": "rec", "seconds": 1, "epoch": "2000-01-01T00:00:00+00:00"}]',
            '[{"kind": "rec", "seconds": 1, "epoch": 5}]',
            '[{"kind": "snow", "seconds": 1, "epoch": "2000-01-01T00:00:00"}]',
            '[{"kind": "rec", "seconds": 1, "epoch": "2000-01-01", "pattern": -1}]',
            '[{"kind": "rec", "seconds": 1, "epoch": "2000-01-01", "pattern": 1.5}]',
            '[{"kind": "rec", "seconds": 1, "epoch": "2000-01-01", "pattern": true}]',
            '[{"kind": "snow", "seconds": 1, "tint": 2}]',
        ]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(UsageError):
                cs_recipe.parse_recipe(text)

    @given(_RECIPES)
    def test_fuzz_parse_recipe(self, text: str) -> None:
        # Never any other exception; whatever parses is a valid, renderable recipe.
        try:
            recipe = cs_recipe.parse_recipe(text)
        except UsageError:
            return
        self.assertTrue(recipe)
        for seg in recipe:
            self.assertGreater(seg.seconds, 0)
            self.assertGreaterEqual(seg.pattern, 0)
            self.assertEqual(seg.epoch is None, seg.kind != "rec")


if __name__ == "__main__":
    unittest.main()
