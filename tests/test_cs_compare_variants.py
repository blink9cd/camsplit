"""Tests for cs_compare_variants: the built-in variants, --variants, and the filter allowlist."""

from __future__ import annotations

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
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import UsageError  # noqa: E402 - same bootstrap

# Values a hand-written variants list plausibly holds, right and wrong.
_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-3, 3),
    st.sampled_from(
        ["bwdif", "original", "a", "A", "-x", "hqdn3d=4", "movie=x", "a;b",
         "x[y]", "a,sendcmd=f", "mo\\vie=x", "'zmq'", "drawbox=t=fill", "",
         "metadata=mode=print:file=c.mp4", "drawbox=/color=x", "deshake=filename=x",
         "deshake=rx=8", "null, ", " ", "meta\\data=file=x", "crop=iw/2:ih",
         "hqdn3d\x00", "hqdn3d=4\udc80", "null\x1b", "\x7fnull"]
    ),
    st.text(max_size=12),
)  # fmt: skip
_ENTRIES = st.one_of(
    _VALUES,
    st.dictionaries(st.sampled_from(["name", "filter", "extra"]), _VALUES),
)
_LISTS = st.one_of(st.text(), _VALUES.map(json.dumps))
_VARIANT_TEXTS = st.one_of(_LISTS, st.lists(_ENTRIES, max_size=4).map(json.dumps))


def _variants_json(*pairs: tuple[object, object]) -> str:
    """A --variants list of {name, filter} objects, one per pair."""
    return json.dumps([{"name": n, "filter": f} for n, f in pairs])


def _one(filt: str) -> str:
    """The filter of a one-variant list holding `filt`, once it has parsed."""
    return cv.parse_variants(_variants_json(("a", filt)))[0].filter


class DefaultVariantTests(unittest.TestCase):
    def test_the_defaults_are_the_sixteen_named_filters_in_order(self) -> None:
        self.assertEqual(
            [(v.name, v.filter) for v in cv.DEFAULT_VARIANTS],
            [
                ("bwdif", "bwdif=mode=send_frame:parity=auto:deint=all"),
                ("band_8", "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill"),
                ("band_12", "drawbox=x=0:y=ih-ih/40:w=iw:h=ih/40:color=black:t=fill"),
                ("chroma_left_2", "chromashift=cbh=-2:crh=-2"),
                ("chroma_left_4", "chromashift=cbh=-4:crh=-4"),
                ("hqdn3d_light", "hqdn3d=2:1.5:3:2.25"),
                ("hqdn3d", "hqdn3d=4:3:6:4.5"),
                ("hqdn3d_strong", "hqdn3d=8:6:12:9"),
                ("hqdn3d_chroma", "hqdn3d=2:6:3:9"),
                ("atadenoise", "atadenoise"),
                ("fftdnoiz", "fftdnoiz=sigma=4"),
                ("bm3d", "bm3d=sigma=4"),
                ("nlmeans", "nlmeans=s=3"),
                ("deshake", "deshake"),
                ("levels", "normalize=smoothing=30:independence=0"),
                ("levels_cast", "normalize=smoothing=30:independence=1"),
            ],
        )

    def test_every_default_passes_its_own_validation(self) -> None:
        text = _variants_json(*[(v.name, v.filter) for v in cv.DEFAULT_VARIANTS])
        self.assertEqual(cv.parse_variants(text), cv.DEFAULT_VARIANTS)


class ParseVariantsTests(unittest.TestCase):
    def test_a_valid_list_parses_in_order(self) -> None:
        text = _variants_json(("a", "hqdn3d"), ("b-2_x", "crop=iw/2:ih"))
        self.assertEqual(
            cv.parse_variants(text),
            (Variant("a", "hqdn3d"), Variant("b-2_x", "crop=iw/2:ih")),
        )

    def test_the_longest_name_and_filter_and_the_most_variants_pass(self) -> None:
        name = "a" * cv.MAX_NAME_CHARS
        filt = "hqdn3d=" + "4" * (cv.MAX_FILTER_CHARS - len("hqdn3d="))
        self.assertEqual(len(cv.parse_variants(_variants_json((name, filt)))), 1)
        many = [(f"v{i}", "hqdn3d") for i in range(cv.MAX_VARIANTS)]
        self.assertEqual(len(cv.parse_variants(_variants_json(*many))), cv.MAX_VARIANTS)

    def test_a_malformed_list_is_refused(self) -> None:
        bad = [
            "not json",
            "{}",
            "[]",
            '"hqdn3d"',
            "[1]",
            '[{"name": "a"}]',
            '[{"filter": "hqdn3d"}]',
            '[{"name": "a", "filter": "hqdn3d", "strength": 2}]',
            "[" * 100_000,
            _variants_json(*[(f"v{i}", "hqdn3d") for i in range(33)]),
        ]
        for text in bad:
            with self.subTest(text=text[:40]), self.assertRaises(UsageError):
                cv.parse_variants(text)

    def test_a_bad_name_is_refused_naming_the_variant(self) -> None:
        for name in [5, None, "", "A", "-a", "_a", "a b", "a.b", "é", "a" * 41,
                     "original", "a\n"]:  # fmt: skip
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(UsageError, "variant 2"),
            ):
                cv.parse_variants(_variants_json(("ok", "hqdn3d"), (name, "x")))

    def test_a_repeated_name_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "variant 2 'a'.*twice"):
            cv.parse_variants(_variants_json(("a", "hqdn3d"), ("a", "deshake")))

    def test_a_bad_filter_is_refused_naming_the_variant(self) -> None:
        bad = [
            3,
            None,
            "",
            "x" * (cv.MAX_FILTER_CHARS + 1),
            "hqdn3d;movie=x",
            "[in]hqdn3d",
            "hqdn3d[out]",
            "hqdn3d\nmovie=x",
            "hqdn3d\rx",
            "hqdn3d\x00",
            "hqdn3d=4\x1b",
            "hqdn3d\x7f",
            "hqdn3d=4\udc80",
            "\ud800hqdn3d",
        ]
        for filt in bad:
            with (
                self.subTest(filter=str(filt)[:30]),
                self.assertRaisesRegex(UsageError, "variant 1 'a'"),
            ):
                cv.parse_variants(_variants_json(("a", filt)))

    @given(_VARIANT_TEXTS)
    def test_fuzz_parse_variants(self, text: str) -> None:
        # Never any other exception; whatever parses holds only valid variants, each
        # naming only allowed filters and reading no option from a file.
        try:
            variants = cv.parse_variants(text)
        except UsageError:
            return
        names = [v.name for v in variants]
        self.assertTrue(1 <= len(variants) <= cv.MAX_VARIANTS)
        self.assertEqual(len(set(names)), len(names))
        for v in variants:
            self.assertRegex(v.name, cv.NAME_PATTERN)
            self.assertNotEqual(v.name, cv.RESERVED_NAME)
            self.assertTrue(0 < len(v.filter) <= cv.MAX_FILTER_CHARS)
            self.assertFalse(set(v.filter) & set(cv.FORBIDDEN_CHARS))
            self.assertFalse([c for c in v.filter if not _passable(c)])
            for name, args in cv.filter_elements(v.filter):
                self.assertIn(name, cv.ALLOWED_FILTERS)
                keys = [cv.option_key(i) for i in cv.option_items(args or "")]
                self.assertFalse([k for k in keys if k and k.startswith("/")])


# Pieces a baseline or a variant filter plausibly holds, the tricky endings included:
# an unclosed quote, a trailing backslash, an escaped comma, an `@` suffix.
_PIECES = st.sampled_from(
    ["hqdn3d", "hqdn3d=4", "null", "crop=iw/2:ih", "deshake=rx=8", "eq=contrast='1",
     "'", "\\", ",", ":", "=", " ", "@x", "\\,", "filename=x", "metadata=file=x",
     "/color=x", "bwdif=mode=send_frame", "fps=60", "'a,b'", "drawbox=t=fill",
     "\x00", "\x1f", "\t", "\x7f", "\udc80", "\ud800"]
)  # fmt: skip
_CHAINS = st.one_of(st.lists(_PIECES, max_size=5).map("".join), st.text(max_size=12))


def _passable(char: str) -> bool:
    """Whether `char` can reach ffmpeg's argv: no control character, no surrogate."""
    code = ord(char)
    return code >= 0x20 and code != 0x7F and not 0xD800 <= code <= 0xDFFF


class BaselineTests(unittest.TestCase):
    def test_a_valid_chain_parses_as_written(self) -> None:
        for chain in ["bwdif=mode=send_frame:parity=auto:deint=all",
                      "bwdif,drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill",
                      "crop=iw/2:ih", "eq=contrast='1,2'"]:  # fmt: skip
            with self.subTest(chain=chain):
                self.assertEqual(cv.parse_baseline(chain), chain)

    def test_it_is_held_to_the_variants_own_checks_naming_the_option(self) -> None:
        cases = {
            "": "1 to 1000 characters",
            "x" * (cv.MAX_FILTER_CHARS + 1): "1 to 1000 characters",
            "hqdn3d;movie=x": "one chain",
            "[in]hqdn3d": "one chain",
            "hqdn3d\nmovie=x": "one chain",
            "metadata=mode=print:file=clip.mp4": "'metadata' is not one",
            "meta\\data=file=x": "'metadata' is not one",
            "drawbox=/color=x.txt": "reads an option from a file",
            "deshake=filename=x.log": "named options",
            "deshake=16:16": "named options",
            "null,,hqdn3d": "an empty filter",
            "hqdn3d\x00": "control character",
            "hqdn3d\udc80": "control character",
        }
        for chain, reason in cases.items():
            with (
                self.subTest(chain=chain[:30]),
                self.assertRaisesRegex(UsageError, f"^--baseline: .*{reason}"),
            ):
                cv.parse_baseline(chain)

    def test_a_chain_that_would_swallow_what_follows_it_is_refused(self) -> None:
        # Joined to a variant by a comma, an unclosed quote or a trailing backslash
        # would make the variant's text part of the baseline's last filter's options:
        # `deshake=rx=8\` then `null=x:filename=f` reads as deshake writing a file.
        for chain in ["deshake=rx=8\\", "eq=contrast='1", "hqdn3d='", "null=\\"]:
            with (
                self.subTest(chain=chain),
                self.assertRaisesRegex(UsageError, "^--baseline: .*what follows"),
            ):
                cv.parse_baseline(chain)

    def test_a_variant_that_would_swallow_what_follows_is_refused_too(self) -> None:
        # The same check holds a variant, which the render's graph follows with a split.
        with self.assertRaisesRegex(UsageError, "variant 1 'a': .*what follows"):
            _one("hqdn3d=4\\")

    def test_a_chain_follows_the_baseline_after_a_comma(self) -> None:
        self.assertEqual(cv.after_baseline(None, "hqdn3d"), "hqdn3d")
        self.assertEqual(cv.after_baseline("bwdif", "hqdn3d"), "bwdif,hqdn3d")

    @given(_CHAINS)
    def test_fuzz_parse_baseline(self, text: str) -> None:
        # Never any other exception; whatever parses names only allowed filters, reads
        # no option from a file, and ends where it seems to, so nothing joined after it
        # can be read as part of it.
        try:
            chain = cv.parse_baseline(text)
        except UsageError:
            return
        self.assertEqual(chain, text)
        self.assertFalse(set(chain) & set(cv.FORBIDDEN_CHARS))
        self.assertFalse([c for c in chain if not _passable(c)])
        elements = cv.filter_elements(chain)
        for name, args in elements:
            self.assertIn(name, cv.ALLOWED_FILTERS)
            keys = [cv.option_key(i) for i in cv.option_items(args or "")]
            self.assertFalse([k for k in keys if k and k.startswith("/")])
        self.assertEqual(
            cv.filter_elements(cv.after_baseline(chain, "null")),
            [*elements, ("null", None)],
        )

    @given(_CHAINS, _CHAINS)
    def test_a_baseline_then_a_variant_reads_as_the_two_chains_one_after_another(
        self, baseline: str, filt: str
    ) -> None:
        # The join opens no path: every element of it is one of the two checked chains'.
        try:
            chain = cv.parse_baseline(baseline)
            [variant] = cv.parse_variants(_variants_json(("a", filt)))
        except UsageError:
            return
        self.assertEqual(
            cv.filter_elements(cv.after_baseline(chain, variant.filter)),
            [*cv.filter_elements(chain), *cv.filter_elements(variant.filter)],
        )


class AllowlistTests(unittest.TestCase):
    def test_every_allowed_filter_passes_bare(self) -> None:
        for name in sorted(cv.ALLOWED_FILTERS):
            with self.subTest(name=name):
                self.assertEqual(_one(name), name)

    def test_alimiter_is_allowed_in_audio_rules(self) -> None:
        self.assertIn("alimiter", cv.ALLOWED_AUDIO_FILTERS)
        chain = "alimiter=limit=0.89:level=disabled"
        self.assertEqual(cv.parse_baseline(chain, cv.AUDIO_RULES), chain)

    def test_every_default_variant_uses_only_allowed_filters(self) -> None:
        used = {n for v in cv.DEFAULT_VARIANTS for n in cv.filter_names(v.filter)}
        self.assertLessEqual(used, cv.ALLOWED_FILTERS)

    def test_a_filter_outside_the_allowlist_is_refused_naming_it(self) -> None:
        cases = {
            # metadata's print mode writes to a file: on a copy it emptied the clip.
            "metadata=mode=print:file=clip.mp4": "metadata",
            "hqdn3d,metadata=mode=print:file=clip.mp4": "metadata",
            "signature=filename=x.bin": "signature",
            "drawtext=textfile=x.txt": "drawtext",
            "movie=x.mp4": "movie",
            "hqdn3d,sendcmd=f=cmds.txt": "sendcmd",
            "hqdn3d=4, azmq": "azmq",
            "movie@one=x.mp4": "movie",
            # Escapes and quotes are undone as ffmpeg undoes them, so neither hides one.
            "meta\\data=mode=print:file=clip.mp4": "metadata",
            "'metadata'=mode=print:file=clip.mp4": "metadata",
            "me'ta'data=file=x": "metadata",
            "eq=contrast='1,2',movie=x": "movie",
            "HQDN3D": "HQDN3D",
        }
        for filt, name in cases.items():
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(
                    UsageError, f"variant 1 'a': the filter '{name}' is not one"
                ),
            ):
                _one(filt)

    def test_an_allowed_name_inside_an_argument_is_not_a_filter(self) -> None:
        for filt in [
            "drawbox=color=movie",
            "eq=contrast='1,movie'",
            "hqdn3d=movie\\,x",
        ]:
            with self.subTest(filter=filt):
                self.assertEqual(_one(filt), filt)

    def test_an_option_read_from_a_file_is_refused_whatever_the_filter(self) -> None:
        for filt in [
            "drawbox=/color=x.txt",
            "drawbox= /color=x.txt",
            "hqdn3d=4,drawbox=t=fill:/color=x.txt",
            "drawbox='t=fill':/color=x.txt",
            "drawbox=/color\\=x.txt",
            "null=/x=y",
        ]:
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(UsageError, "reads an option from a file"),
            ):
                _one(filt)

    def test_a_slash_that_is_not_an_option_key_passes(self) -> None:
        for filt in ["crop=iw/2:ih", "pad=w=iw:h=ih+ih/2", "drawbox=y=ih-ih/60"]:
            with self.subTest(filter=filt):
                self.assertEqual(_one(filt), filt)

    def test_deshake_never_takes_its_log_file(self) -> None:
        for filt in [
            "deshake=filename=x.log",
            "deshake=rx=8: filename =x.log",
            "deshake=16:16",
            "deshake=-1:-1:-1:-1:16:16:3:8:125:0:x.log",
        ]:
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(UsageError, "deshake.*named options"),
            ):
                _one(filt)
        self.assertEqual(_one("deshake=rx=8:ry=8"), "deshake=rx=8:ry=8")
        self.assertEqual(_one("deshake="), "deshake=")

    def test_an_empty_element_is_refused(self) -> None:
        for filt in [" ", "null, ", "null,,hqdn3d", ",", "=x", "' '"]:
            with (
                self.subTest(filter=filt),
                self.assertRaisesRegex(UsageError, "an empty filter"),
            ):
                _one(filt)


class FilterNamesTests(unittest.TestCase):
    def test_each_element_gives_the_name_ffmpeg_reads(self) -> None:
        cases = {
            "hqdn3d": ["hqdn3d"],
            "hqdn3d=4:3, deshake ,atadenoise": ["hqdn3d", "deshake", "atadenoise"],
            "select='eq(n,1)',hqdn3d": ["select", "hqdn3d"],
            "drawtext=text=a\\,b,deshake": ["drawtext", "deshake"],
            "de\\shake": ["deshake"],
            "'de'shake": ["deshake"],
            "nlmeans@x=s=3": ["nlmeans"],
            "a\\ ,b": ["a ", "b"],
            "'a ' ,b": ["a ", "b"],
            "'unclosed  ": ["unclosed"],
            "a,,b": ["a", "", "b"],
            "a=": ["a"],
            "trail\\": ["trail\\"],
        }
        for chain, want in cases.items():
            with self.subTest(chain=chain):
                self.assertEqual(cv.filter_names(chain), want)

    def test_each_element_carries_its_arguments_unescaped(self) -> None:
        self.assertEqual(
            cv.filter_elements("a, b=x\\,y:'p:q' ,c="),
            [("a", None), ("b", "x,y:p:q"), ("c", "")],
        )


class OptionTests(unittest.TestCase):
    def test_option_items_split_at_each_colon_outside_quotes(self) -> None:
        self.assertEqual(
            cv.option_items("a=1:'b:c'=2: /x=y:p\\:q"),
            ["a=1", "'b:c'=2", " /x=y", "p\\:q"],
        )
        self.assertEqual(cv.option_items(""), [""])

    def test_option_key_is_the_name_before_an_equals_sign(self) -> None:
        cases = {
            "a=1": "a",
            "  /color = x": "/color",
            "x.y-z_1/=2": "x.y-z_1/",
            "=v": "",
            "4": None,
            "'a'=1": None,
            "\\/a=1": None,
            "a b=1": None,
        }
        for item, want in cases.items():
            with self.subTest(item=item):
                self.assertEqual(cv.option_key(item), want)


if __name__ == "__main__":
    unittest.main()
