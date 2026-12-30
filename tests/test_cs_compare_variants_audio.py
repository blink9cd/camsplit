"""Tests for cs_compare_variants' rules as a value: the audio allowlist and built-ins.

The picture rules' own suite is test_cs_compare_variants; this one holds the audio rules
to the same checks through the same functions, and holds each list closed to the other's
names.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_compare_variants as cv  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import UsageError  # noqa: E402 - same bootstrap

# Pieces an audio baseline or variant plausibly holds, the tricky endings included: an
# unclosed quote, a trailing backslash, an escaped comma, and loudnorm's file option in
# several spellings.
_PIECES = st.sampled_from(
    ["afftdn", "afftdn=nr=6", "anull", "highpass=f=80", "loudnorm=I=-16",
     "loudnorm=-16", "volume=volume='0.5", "'", "\\", ",", ":", "=", " ", "@x", "\\,",
     "stats_file=x", " stats_file = x", "stats\\_file=x", "ametadata=file=x",
     "/nr=x", "amovie=x", "hqdn3d", "null", "'a,b'", "dynaudnorm", "loudnorm",
     "\x00", "\x1f", "\t", "\x7f", "\udc80", "\ud800"]
)  # fmt: skip
_CHAINS = st.one_of(st.lists(_PIECES, max_size=5).map("".join), st.text(max_size=12))
# Values a hand-written audio variants list plausibly holds, right and wrong.
_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-3, 3),
    st.sampled_from(["afftdn", "original", "a", "A", "-x", ""]),
    _CHAINS,
)
_ENTRIES = st.one_of(
    _VALUES,
    st.dictionaries(st.sampled_from(["name", "filter", "extra"]), _VALUES),
)
_VARIANT_TEXTS = st.one_of(
    st.text(),
    _VALUES.map(json.dumps),
    st.lists(_ENTRIES, max_size=4).map(json.dumps),
)


def _variants_json(*pairs: tuple[object, object]) -> str:
    """A --variants list of {name, filter} objects, one per pair."""
    return json.dumps([{"name": n, "filter": f} for n, f in pairs])


def _one(filt: str, rules: cv.FilterRules = cv.AUDIO_RULES) -> str:
    """The filter of a one-variant list holding `filt`, once it has parsed under `rules`."""
    return cv.parse_variants(_variants_json(("a", filt)), rules)[0].filter


def _passable(char: str) -> bool:
    """Whether `char` can reach ffmpeg's argv: no control character, no surrogate."""
    code = ord(char)
    return code >= 0x20 and code != 0x7F and not 0xD800 <= code <= 0xDFFF


class RulesTests(unittest.TestCase):
    def test_the_picture_rules_are_the_three_picture_names(self) -> None:
        self.assertIs(cv.PICTURE_RULES.allowed, cv.ALLOWED_FILTERS)
        self.assertIs(cv.PICTURE_RULES.path_options, cv.PATH_OPTIONS)
        self.assertIs(cv.PICTURE_RULES.defaults, cv.DEFAULT_VARIANTS)

    def test_the_audio_rules_are_the_three_audio_names(self) -> None:
        self.assertIs(cv.AUDIO_RULES.allowed, cv.ALLOWED_AUDIO_FILTERS)
        self.assertIs(cv.AUDIO_RULES.path_options, cv.AUDIO_PATH_OPTIONS)
        self.assertIs(cv.AUDIO_RULES.defaults, cv.DEFAULT_AUDIO_VARIANTS)

    def test_the_audio_allowlist_is_the_checked_filters(self) -> None:
        self.assertEqual(
            cv.ALLOWED_AUDIO_FILTERS,
            frozenset(
                {"highpass", "bandreject", "afftdn", "adeclick", "adeclip",
                 "loudnorm", "dynaudnorm", "anull", "aresample", "lowpass",
                 "equalizer", "volume", "acompressor", "alimiter", "agate",
                 "speechnorm"}
            ),
        )  # fmt: skip
        self.assertEqual(cv.AUDIO_PATH_OPTIONS, {"loudnorm": "stats_file"})

    def test_rules_are_frozen(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            cv.AUDIO_RULES.allowed = cv.ALLOWED_FILTERS  # type: ignore[misc]  # the write under test

    def test_the_two_lists_share_no_name(self) -> None:
        self.assertFalse(cv.ALLOWED_AUDIO_FILTERS & cv.ALLOWED_FILTERS)

    def test_the_default_rules_are_the_picture_rules(self) -> None:
        self.assertEqual(cv.parse_baseline("hqdn3d"), "hqdn3d")
        self.assertEqual(_one("hqdn3d", cv.PICTURE_RULES), "hqdn3d")
        with self.assertRaisesRegex(UsageError, "'afftdn' is not one"):
            cv.parse_baseline("afftdn")
        with self.assertRaisesRegex(UsageError, "'afftdn' is not one"):
            cv.parse_variants(_variants_json(("a", "afftdn")))


class DefaultAudioVariantTests(unittest.TestCase):
    def test_the_defaults_are_the_nine_named_filters_in_order(self) -> None:
        hum = ",".join(f"bandreject=f={f}:width_type=q:w=10" for f in (60, 120, 180))
        self.assertEqual(
            [(v.name, v.filter) for v in cv.DEFAULT_AUDIO_VARIANTS],
            [
                ("highpass_80", "highpass=f=80"),
                ("hum_60", hum),
                ("afftdn_light", "afftdn=nr=6"),
                ("afftdn", "afftdn=nr=12"),
                ("afftdn_strong", "afftdn=nr=24"),
                ("adeclick", "adeclick"),
                ("adeclip", "adeclip"),
                ("loudnorm", "loudnorm=I=-16:TP=-1.5:LRA=11"),
                ("dynaudnorm", "dynaudnorm"),
            ],
        )

    def test_every_default_passes_the_audio_rules(self) -> None:
        text = _variants_json(*[(v.name, v.filter) for v in cv.DEFAULT_AUDIO_VARIANTS])
        self.assertEqual(
            cv.parse_variants(text, cv.AUDIO_RULES), cv.DEFAULT_AUDIO_VARIANTS
        )

    def test_anlmdn_is_refused_and_is_not_a_built_in(self) -> None:
        # ffmpeg 9.0.2's anlmdn faults on decoded samples: a memory-safety fault on
        # untrusted input, so it is not on a list of filters checked safe.
        for filt in ["anlmdn", "anlmdn=s=0.0001"]:
            with self.subTest(filter=filt):
                with self.assertRaisesRegex(UsageError, "'anlmdn' is not one"):
                    _one(filt, cv.AUDIO_RULES)
        self.assertNotIn(
            "anlmdn",
            {
                n
                for v in cv.DEFAULT_AUDIO_VARIANTS
                for n, _ in cv.filter_elements(v.filter)
            },
        )

    def test_the_default_names_are_unique_and_none_is_reserved(self) -> None:
        names = [v.name for v in cv.DEFAULT_AUDIO_VARIANTS]
        self.assertEqual(len(set(names)), len(names))
        self.assertNotIn(cv.RESERVED_NAME, names)

    def test_no_default_passes_the_picture_rules(self) -> None:
        for v in cv.DEFAULT_AUDIO_VARIANTS:
            with self.subTest(name=v.name), self.assertRaises(UsageError):
                _one(v.filter, cv.PICTURE_RULES)


class AudioAllowlistTests(unittest.TestCase):
    def test_every_audio_filter_passes_bare_under_the_audio_rules(self) -> None:
        for name in sorted(cv.ALLOWED_AUDIO_FILTERS):
            with self.subTest(name=name):
                self.assertEqual(_one(name), name)
                self.assertEqual(cv.parse_baseline(name, cv.AUDIO_RULES), name)

    def test_every_picture_filter_is_refused_under_the_audio_rules(self) -> None:
        for name in sorted(cv.ALLOWED_FILTERS):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(UsageError, f"'{name}' is not one"),
            ):
                _one(name)
            with (
                self.subTest(baseline=name),
                self.assertRaisesRegex(UsageError, f"^--baseline: .*'{name}' is not"),
            ):
                cv.parse_baseline(name, cv.AUDIO_RULES)

    def test_every_audio_filter_is_refused_under_the_picture_rules(self) -> None:
        for name in sorted(cv.ALLOWED_AUDIO_FILTERS):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(UsageError, f"'{name}' is not one"),
            ):
                _one(name, cv.PICTURE_RULES)
            with (
                self.subTest(baseline=name),
                self.assertRaisesRegex(UsageError, f"^--baseline: .*'{name}' is not"),
            ):
                cv.parse_baseline(name, cv.PICTURE_RULES)

    def test_an_audio_filter_outside_the_allowlist_is_refused_naming_it(self) -> None:
        cases = {
            # arnndn reads a model file; amovie and ametadata open files by name.
            "arnndn=m=model.rnnn": "arnndn",
            "atempo=2": "atempo",
            "atrim=end=5": "atrim",
            "amovie=x.wav": "amovie",
            "ametadata=mode=print:file=clip.mp4": "ametadata",
            "afftdn,ametadata=mode=print:file=clip.mp4": "ametadata",
            # Escapes and quotes are undone as ffmpeg undoes them, so neither hides one.
            "amo\\vie=x.wav": "amovie",
            "'ametadata'=file=x": "ametadata",
            "volume=volume='1,2',amovie=x": "amovie",
            "amovie@one=x.wav": "amovie",
            "AFFTDN": "AFFTDN",
        }
        for filt, name in cases.items():
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(
                    UsageError, f"variant 1 'a': the filter '{name}' is not one"
                ),
            ):
                _one(filt)

    def test_the_refusal_lists_the_names_of_the_rules_in_force(self) -> None:
        for rules in (cv.AUDIO_RULES, cv.PICTURE_RULES):
            with self.subTest(rules=sorted(rules.allowed)[0]):
                with self.assertRaises(UsageError) as caught:
                    cv.parse_baseline("movie=x", rules)
                self.assertTrue(
                    str(caught.exception).endswith(
                        "it allows " + ", ".join(sorted(rules.allowed))
                    )
                )

    def test_an_option_read_from_a_file_is_refused_in_an_audio_filter(self) -> None:
        for filt in [
            "afftdn=/nr=file",
            "afftdn= /nr=file",
            "highpass=f=80,afftdn=nr=6:/bn=x.txt",
            "anull=/x=y",
            "loudnorm=/stats_file=x",
        ]:
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(UsageError, "reads an option from a file"),
            ):
                _one(filt)

    def test_loudnorm_never_takes_its_stats_file(self) -> None:
        for filt in [
            "loudnorm=stats_file=x",
            "loudnorm=I=-16:stats_file=x.txt",
            # A positional value can reach the option by its place.
            "loudnorm=-16",
            "loudnorm=I=-16:-1.5",
            # Spellings ffmpeg's graph parser undoes into that key.
            "loudnorm='stats_file'=x",
            "loudnorm=stats\\_file=x",
            "loudnorm='stats_file=x'",
            # One whose escape survives to the option parser, which reads no key in it.
            "loudnorm=stats\\\\\\_file=x",
            # Whitespace around the key, which the option parser skips.
            "loudnorm= stats_file = x",
            "loudnorm=I=-16: stats_file = x",
            "afftdn=nr=6,loudnorm@n=stats_file=x",
        ]:
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(
                    UsageError, "loudnorm takes only named options here, never stats_"
                ),
            ):
                _one(filt)
        for filt in ["loudnorm=I=-16:TP=-1.5:LRA=11", "loudnorm=", "loudnorm"]:
            with self.subTest(filter=filt):
                self.assertEqual(_one(filt), filt)

    def test_only_loudnorm_is_held_to_named_options(self) -> None:
        # Under the audio rules deshake's rule is not in force, and no other audio
        # filter has a path option, so a positional value passes.
        for filt in ["volume=0.5", "highpass=80", "anull=stats_file=x"]:
            with self.subTest(filter=filt):
                self.assertEqual(_one(filt), filt)

    def test_a_chain_that_would_swallow_what_follows_it_is_refused(self) -> None:
        # Joined to a variant by a comma, `afftdn=nr=6\` then `anull=x:stats_file=f`
        # would read as one element; so would an unclosed quote.
        self.assertEqual(
            len(cv.filter_elements("afftdn=nr=6\\,anull=x:stats_file=f")), 1
        )
        for chain in ["afftdn=nr=6\\", "afftdn=nr='6", "loudnorm=I=-16\\", "anull='",
                      "anull=\\"]:  # fmt: skip
            with (
                self.subTest(chain=chain),
                self.assertRaisesRegex(UsageError, "^--baseline: .*what follows"),
            ):
                cv.parse_baseline(chain, cv.AUDIO_RULES)
            with (
                self.subTest(variant=chain),
                self.assertRaisesRegex(UsageError, "variant 1 'a': .*what follows"),
            ):
                _one(chain)

    def test_the_shape_checks_hold_under_the_audio_rules(self) -> None:
        cases = {
            "": "1 to 1000 characters",
            "afftdn=" + "1" * cv.MAX_FILTER_CHARS: "1 to 1000 characters",
            "afftdn;amovie=x": "one chain",
            "[in]afftdn": "one chain",
            "afftdn\namovie=x": "one chain",
            "anull,,afftdn": "an empty filter",
            "afftdn\x00": "control character",
            "afftdn\udc80": "control character",
        }
        for chain, reason in cases.items():
            with (
                self.subTest(chain=chain[:30]),
                self.assertRaisesRegex(UsageError, f"^--baseline: .*{reason}"),
            ):
                cv.parse_baseline(chain, cv.AUDIO_RULES)


class AudioFuzzTests(unittest.TestCase):
    def _assert_checked(self, chain: str) -> None:
        """Assert `chain` holds only what the audio rules let through."""
        self.assertFalse(set(chain) & set(cv.FORBIDDEN_CHARS))
        self.assertFalse([c for c in chain if not _passable(c)])
        for name, args in cv.filter_elements(chain):
            self.assertIn(name, cv.ALLOWED_AUDIO_FILTERS)
            items = [i for i in cv.option_items(args or "") if i.strip(" \n\t\r")]
            keys = [cv.option_key(i) for i in items]
            self.assertFalse([k for k in keys if k and k.startswith("/")])
            if name in cv.AUDIO_PATH_OPTIONS:
                self.assertNotIn(None, keys)
                self.assertNotIn(cv.AUDIO_PATH_OPTIONS[name], keys)

    @given(_VARIANT_TEXTS)
    def test_fuzz_parse_variants(self, text: str) -> None:
        # Never any other exception; whatever parses holds only valid variants, each
        # naming only allowed audio filters and reading no option from a file.
        try:
            variants = cv.parse_variants(text, cv.AUDIO_RULES)
        except UsageError:
            return
        names = [v.name for v in variants]
        self.assertTrue(1 <= len(variants) <= cv.MAX_VARIANTS)
        self.assertEqual(len(set(names)), len(names))
        for v in variants:
            self.assertRegex(v.name, cv.NAME_PATTERN)
            self.assertNotEqual(v.name, cv.RESERVED_NAME)
            self.assertTrue(0 < len(v.filter) <= cv.MAX_FILTER_CHARS)
            self._assert_checked(v.filter)

    @given(_CHAINS)
    def test_fuzz_parse_baseline(self, text: str) -> None:
        # Never any other exception; whatever parses names only allowed audio filters,
        # reads no option from a file, and ends where it seems to, so nothing joined
        # after it can be read as part of it.
        try:
            chain = cv.parse_baseline(text, cv.AUDIO_RULES)
        except UsageError:
            return
        self.assertEqual(chain, text)
        self._assert_checked(chain)
        self.assertEqual(
            cv.filter_elements(cv.after_baseline(chain, "anull")),
            [*cv.filter_elements(chain), ("anull", None)],
        )

    @given(_CHAINS, _CHAINS)
    def test_a_baseline_then_a_variant_reads_as_the_two_chains_one_after_another(
        self, baseline: str, filt: str
    ) -> None:
        # The join opens no path: every element of it is one of the two checked chains'.
        try:
            chain = cv.parse_baseline(baseline, cv.AUDIO_RULES)
            [variant] = cv.parse_variants(_variants_json(("a", filt)), cv.AUDIO_RULES)
        except UsageError:
            return
        joined = cv.after_baseline(chain, variant.filter)
        self.assertEqual(
            cv.filter_elements(joined),
            [*cv.filter_elements(chain), *cv.filter_elements(variant.filter)],
        )
        self._assert_checked(joined)


if __name__ == "__main__":
    unittest.main()
