"""dk_manifest: a dock manifest loaded whole, or refused with a message naming why.

Every manifest is written into a temporary folder from an invented document (see
``_dk_fixtures``), and every item is an invented file or folder under the same folder.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_fixtures import (  # noqa: E402 - puts the kit's src/ on sys.path
    SAMPLE,
    ManifestCase,
    sample_document,
    sample_summary,
)
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported


class LoadTests(ManifestCase):
    """A valid manifest loads whole, every field typed."""

    def test_round_trip(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(manifest.name, "lyricstool")
        self.assertEqual(manifest.action_title, "Find lyrics")
        self.assertEqual(manifest.accepts, dk_manifest.Accepts(True, ()))
        self.assertEqual(manifest.command, tuple(SAMPLE["command"]))
        self.assertEqual(manifest.tool_dir, self.tool_dir)
        self.assertEqual(manifest.timeout_seconds, 3600.0)
        self.assertIsInstance(manifest.timeout_seconds, float)
        self.assertEqual(manifest.summary.pattern.pattern, SAMPLE["summary"]["pattern"])
        self.assertEqual(manifest.summary.template, SAMPLE["summary"]["template"])
        self.assertEqual(
            dict(manifest.summary.sums),
            {"got": ("synced", "unsynced"), "look": ("not_found", "errors", "flagged")},
        )
        self.assertEqual(manifest.undo, tuple(SAMPLE["undo"]))

    def test_sums_are_read_only(self) -> None:
        manifest = self.load(SAMPLE)
        with self.assertRaises(TypeError):
            manifest.summary.sums["new"] = ()  # type: ignore[index]

    def test_undo_absent_is_none(self) -> None:
        document = sample_document()
        del document["undo"]
        self.assertIsNone(self.load(document).undo)

    def test_undo_null_is_none(self) -> None:
        self.assertIsNone(self.load(sample_document(undo=None)).undo)

    def test_extensions_kept_in_order(self) -> None:
        accepts = {"folders": False, "extensions": [".mp3", ".tar.gz"]}
        manifest = self.load(sample_document(accepts=accepts))
        self.assertEqual(
            manifest.accepts, dk_manifest.Accepts(False, (".mp3", ".tar.gz"))
        )

    def test_fractional_timeout(self) -> None:
        self.assertEqual(
            self.load(sample_document(timeout_seconds=0.5)).timeout_seconds, 0.5
        )


class FileRefusalTests(ManifestCase):
    """A file the loader cannot read as one JSON object is refused."""

    def test_missing_file(self) -> None:
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_manifest.load_manifest(self.tool_dir / "absent.json")
        self.assertIn("cannot read", str(caught.exception))

    def test_oversized_file_refused_before_parsing(self) -> None:
        # Not JSON at all, so only a size check made before parsing can name the size.
        path = self.tool_dir / "manifest.json"
        path.write_bytes(b"x" * (dk_manifest.MAX_MANIFEST_BYTES + 1))
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_manifest.load_manifest(path)
        self.assertIn("larger than", str(caught.exception))

    def test_file_at_the_cap_is_parsed(self) -> None:
        text = json.dumps(SAMPLE)
        padded = text + " " * (dk_manifest.MAX_MANIFEST_BYTES - len(text.encode()))
        path = self.tool_dir / "manifest.json"
        path.write_text(padded, encoding="utf-8", newline="\n")
        self.assertEqual(dk_manifest.load_manifest(path).name, "lyricstool")

    def test_not_json(self) -> None:
        path = self.tool_dir / "manifest.json"
        path.write_text("{not json", encoding="utf-8", newline="\n")
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_manifest.load_manifest(path)
        self.assertIn("not valid JSON", str(caught.exception))

    def test_not_utf8(self) -> None:
        path = self.tool_dir / "manifest.json"
        path.write_bytes(b'{"name": "\xff"}')
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_manifest.load_manifest(path)
        self.assertIn("not valid JSON", str(caught.exception))

    def test_not_an_object(self) -> None:
        self.assertIn("JSON object", self.refused([1, 2]))

    def _refused_raw(self, raw: bytes) -> str:
        """The ManifestError message a manifest file holding *raw* is refused with."""
        path = self.tool_dir / "manifest.json"
        path.write_bytes(raw)
        self.assertLessEqual(len(raw), dk_manifest.MAX_MANIFEST_BYTES)
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_manifest.load_manifest(path)
        return str(caught.exception)

    def test_integer_literal_over_the_digit_limit(self) -> None:
        # Past the interpreter's int-string digit limit json.loads raises plain ValueError.
        raw = b'{"timeout_seconds": ' + b"1" * 5000 + b"}"
        self.assertIn("not valid JSON", self._refused_raw(raw))

    def test_deeply_nested_json(self) -> None:
        # As deep as the size cap allows: 3.12's parser runs out of recursion on it, while
        # a newer one parses it into a list. Either way it is a refusal, never a crash.
        depth = dk_manifest.MAX_MANIFEST_BYTES // 2
        self._refused_raw(b"[" * depth + b"]" * depth)

    def test_recursion_error_is_refused(self) -> None:
        # The parser's own RecursionError, raised on demand so every interpreter reaches it.
        with mock.patch.object(dk_manifest.json, "loads", side_effect=RecursionError):
            self.assertIn("not valid JSON", self._refused_raw(b"[]"))


class KeyRefusalTests(ManifestCase):
    """Every key present, of its type, and no other key."""

    def test_each_missing_key(self) -> None:
        for key in sorted(set(SAMPLE) - {"undo"}):
            with self.subTest(key=key):
                document = sample_document()
                del document[key]
                self.assertIn(f"missing key(s): {key}", self.refused(document))

    def test_unknown_key(self) -> None:
        self.assertIn("unknown key(s): extra", self.refused(sample_document(extra=1)))

    def test_wrong_types(self) -> None:
        cases: list[tuple[str, object]] = [
            ("name", 3),
            ("action_title", None),
            ("accepts", []),
            ("command", "python run"),
            ("command", ["{item}", 3]),
            ("timeout_seconds", "60"),
            ("timeout_seconds", True),
            ("summary", "x"),
            ("undo", "x"),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.assertIn(key, self.refused(sample_document(**{key: value})))

    def test_empty_strings(self) -> None:
        for key in ("name", "action_title"):
            with self.subTest(key=key):
                self.assertIn("is empty", self.refused(sample_document(**{key: ""})))

    def test_accepts_keys_and_types(self) -> None:
        cases: list[tuple[object, str]] = [
            ({"folders": True}, "missing key(s): extensions"),
            ({"folders": True, "extensions": [], "x": 1}, "unknown key(s): x"),
            ({"folders": 1, "extensions": []}, "accepts.folders"),
            ({"folders": True, "extensions": ".mp3"}, "accepts.extensions"),
            ({"folders": True, "extensions": [3]}, "accepts.extensions"),
        ]
        for accepts, message in cases:
            with self.subTest(accepts=accepts):
                self.assertIn(message, self.refused(sample_document(accepts=accepts)))

    def test_summary_keys_and_types(self) -> None:
        summary = sample_summary()
        del summary["sums"]
        cases: list[tuple[object, str]] = [
            (summary, "missing key(s): sums"),
            (sample_summary(x=1), "unknown key(s): x"),
            (sample_summary(pattern=3), "summary.pattern"),
            (sample_summary(template=3), "summary.template"),
            (sample_summary(sums=[]), "summary.sums"),
            (sample_summary(sums={"got": "synced"}), "summary.sums"),
            (sample_summary(sums={"got": ["synced", 3]}), "summary.sums"),
        ]
        for value, message in cases:
            with self.subTest(summary=value):
                self.assertIn(message, self.refused(sample_document(summary=value)))


class ValueRefusalTests(ManifestCase):
    """Each rule on a value, refused with a message naming it."""

    def test_name_is_one_path_part(self) -> None:
        for name in ("a/b", ".", "..", "/abs", "a\\b", "a\x00b"):
            with self.subTest(name=name):
                self.assertIn("one path part", self.refused(sample_document(name=name)))

    def test_extension_shape(self) -> None:
        for extension in (
            "mp3",
            ".",
            ".MP3",
            "./x",
            ".a/b",
            "",
            "..",
            ". ",
            ".a.",
            ".m p3",
        ):
            with self.subTest(extension=extension):
                accepts = {"folders": True, "extensions": [extension]}
                self.assertIn(
                    "extension", self.refused(sample_document(accepts=accepts))
                )

    def test_accepts_nothing(self) -> None:
        accepts = {"folders": False, "extensions": []}
        self.assertIn("accepts nothing", self.refused(sample_document(accepts=accepts)))

    def test_command_placeholders(self) -> None:
        cases: list[tuple[list[str], str]] = [
            (["{python}", "run"], "{item} exactly once"),
            (["{python}", "{item}", "{item}"], "{item} exactly once"),
            (["{python}", "{python}", "{item}"], "{python} at most once"),
            (["{python}", "--album={item}"], "whole argv part"),
            (["python{python}", "{item}"], "whole argv part"),
            ([], "{item} exactly once"),
        ]
        for command, message in cases:
            with self.subTest(command=command):
                self.assertIn(message, self.refused(sample_document(command=command)))

    def test_undo_follows_the_command_rules(self) -> None:
        self.assertIn("undo", self.refused(sample_document(undo=["{python}", "x"])))

    def test_command_without_python_is_kept(self) -> None:
        manifest = self.load(sample_document(command=["/bin/echo", "{item}"]))
        self.assertEqual(manifest.command, ("/bin/echo", "{item}"))

    def test_timeout_is_positive_and_finite(self) -> None:
        for timeout in (0, -1, 0.0):
            with self.subTest(timeout=timeout):
                self.assertIn(
                    "positive", self.refused(sample_document(timeout_seconds=timeout))
                )

    def test_timeout_infinite(self) -> None:
        # json.dumps writes Infinity, which json.loads reads back as a float.
        self.assertIn(
            "positive", self.refused(sample_document(timeout_seconds=float("inf")))
        )

    def test_timeout_too_large_for_a_float(self) -> None:
        # A JSON integer past float's range overflows on conversion.
        self.assertIn(
            "positive and finite",
            self.refused(sample_document(timeout_seconds=10**400)),
        )

    def test_pattern_compiles(self) -> None:
        summary = sample_summary(pattern="(unclosed")
        self.assertIn(
            "does not compile", self.refused(sample_document(summary=summary))
        )

    def test_sum_names_are_groups(self) -> None:
        cases: list[tuple[dict[str, object], str]] = [
            ({"got": ["synced", "nope"]}, "not a pattern group: nope"),
            ({"got": []}, "adds no groups"),
            ({"synced": ["synced", "unsynced"]}, "already a pattern group"),
            ({"not ok": ["synced"]}, "not a field name"),
        ]
        for sums, message in cases:
            with self.subTest(sums=sums):
                summary = sample_summary(sums=sums, template="{synced}")
                self.assertIn(message, self.refused(sample_document(summary=summary)))

    def test_template_names(self) -> None:
        cases: list[tuple[str, str]] = [
            ("{nope} got", "neither a group nor a sum: nope"),
            ("{} got", "neither a group nor a sum: (empty)"),
            ("{0} got", "neither a group nor a sum: 0"),
            ("{got.real}", "an attribute or index: got.real"),
            ("{got[0]}", "an attribute or index: got[0]"),
            ("{got:>5}", _ONLY_FIELDS),
            ("{got!r}", _ONLY_FIELDS),
            ("{got!r:one|many}", _ONLY_FIELDS),
            ("{got", "not a valid template"),
        ]
        for template, message in cases:
            with self.subTest(template=template):
                summary = sample_summary(template=template)
                self.assertIn(message, self.refused(sample_document(summary=summary)))

    def test_count_words_are_two_plain_non_empty_words(self) -> None:
        for template in (
            "{look:needs|}",
            "{look:|need}",
            "{look:a|b|c}",
            "{look:a:b|c}",
            "{look:a{got}|b}",
            "{look:|}",
        ):
            with self.subTest(template=template):
                summary = sample_summary(template=template)
                self.assertIn(
                    _ONLY_FIELDS, self.refused(sample_document(summary=summary))
                )

    def test_count_words_name_a_group_or_a_sum_too(self) -> None:
        summary = sample_summary(template="{nope:is|are}")
        self.assertIn(
            "neither a group nor a sum: nope",
            self.refused(sample_document(summary=summary)),
        )

    def test_a_template_may_hold_count_words(self) -> None:
        template = "{got} got lyrics, {look} {look:needs|need} a look"
        summary = sample_summary(template=template)
        loaded = self.load(sample_document(summary=summary))
        self.assertEqual(loaded.summary.template, template)

    def test_template_may_name_a_group_and_hold_literal_braces(self) -> None:
        summary = sample_summary(template="{synced} synced {{ok}}")
        self.assertEqual(
            self.load(sample_document(summary=summary)).summary.template,
            summary["template"],
        )


#: The refusal every field other than {name} or {name:singular|plural} gets.
_ONLY_FIELDS = "allows only {name} and {name:singular|plural} fields"

_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)


def _mutations() -> st.SearchStrategy[dict[str, Any]]:
    """SAMPLE with one top-level key replaced by arbitrary JSON, or removed.

    `settings` and `collapsed_groups` are among the keys, so a declaration's refusals are
    reached from the top level too.
    """
    keys = st.sampled_from(sorted(SAMPLE) + ["extra", "settings", "collapsed_groups"])

    def mutate(key: str, value: object, drop: bool) -> dict[str, Any]:
        document = sample_document()
        if drop:
            document.pop(key, None)
        else:
            document[key] = value
        return document

    return st.builds(mutate, keys, _JSON, st.booleans())


class ToolDirTests(unittest.TestCase):
    """A relative tool folder still yields absolute argv parts."""

    def test_relative_tool_dir_is_made_absolute(self) -> None:
        manifest = dk_manifest.parse_manifest(sample_document(), Path("tool"))
        self.assertTrue(manifest.tool_dir.is_absolute())
        argv = dk_manifest.item_argv(manifest, Path("/item"), "py")
        self.assertTrue(Path(argv[1]).is_absolute())


#: Raw manifest bytes: arbitrary bytes, JSON-ish text, and the shapes that broke the reader.
_RAW = st.one_of(
    st.binary(max_size=256),
    st.text(alphabet='{}[]",:0123456789.eE-+ truefalsn\\', max_size=256).map(
        str.encode
    ),
    st.integers(min_value=1, max_value=60000).map(lambda depth: b"[" * depth),
    st.integers(min_value=1, max_value=6000).map(lambda digits: b"9" * digits),
    _JSON.map(lambda value: json.dumps(value).encode()),
)


class LoadManifestFuzzTests(unittest.TestCase):
    """`load_manifest` never raises anything but ManifestError on any file bytes."""

    @given(_RAW)
    def test_fuzz_load_manifest(self, raw: bytes) -> None:
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "manifest.json"
            path.write_bytes(raw)
            try:
                manifest = dk_manifest.load_manifest(path)
            except dk_manifest.ManifestError:
                return
        self.assertEqual(manifest.command.count("{item}"), 1)


class ParseManifestFuzzTests(unittest.TestCase):
    """`parse_manifest` never raises anything but ManifestError on any JSON value."""

    @given(st.one_of(_JSON, _mutations()))
    def test_fuzz_parse_manifest(self, document: object) -> None:
        try:
            manifest = dk_manifest.parse_manifest(document, Path("tool"))
        except dk_manifest.ManifestError:
            return
        # What it keeps holds the command rules.
        self.assertEqual(manifest.command.count("{item}"), 1)
        self.assertLessEqual(manifest.command.count("{python}"), 1)
        self.assertGreater(manifest.timeout_seconds, 0)


#: Template text built from the pieces that matter to its parser: braces, the two
#: separators, a conversion mark, field names (good and bad) and plain words.
_TEMPLATE = st.lists(
    st.sampled_from(
        ["{", "}", ":", "|", "!", "r", ".", "[0]", "got", "look", "nope", " ", "a"]
    ),
    max_size=16,
).map("".join) | st.text(max_size=24)

#: One count word: non-empty, free of every character the field syntax uses.
_WORD = st.text(
    alphabet=st.characters(blacklist_characters="{}|:", blacklist_categories=["Cs"]),
    min_size=1,
    max_size=8,
)


class TemplateFuzzTests(unittest.TestCase):
    """Any template is loaded or refused, and a loaded one always renders."""

    @given(_TEMPLATE)
    def test_fuzz_parse_manifest(self, template: str) -> None:
        summary = sample_summary(template=template)
        try:
            manifest = dk_manifest.parse_manifest(
                sample_document(summary=summary), Path("tool")
            )
        except dk_manifest.ManifestError:
            return
        values = {"got": "1", "look": "2"}
        self.assertIsInstance(
            dk_manifest.fill_template(manifest.summary.template, values), str
        )


class FillTemplateFuzzTests(unittest.TestCase):
    """A count word is the singular for exactly 1 and the plural for any other count."""

    @given(_WORD, _WORD, st.integers(min_value=0, max_value=10**6))
    def test_fuzz_fill_template(self, singular: str, plural: str, count: int) -> None:
        template = f"{{look}} {{look:{singular}|{plural}}}"
        filled = dk_manifest.fill_template(template, {"look": str(count)})
        word = singular if count == 1 else plural
        self.assertEqual(filled, f"{count} {word}")


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
