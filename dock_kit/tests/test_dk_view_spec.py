"""dk_view_spec: a manifest's `app`, `record` and `tracks` sections parsed, or refused.

Every document is invented (see ``_dk_phase2_fixtures``); the icon files `app` names are
written into a temporary folder, and nothing outside it is read.
"""

from __future__ import annotations

import copy
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_fixtures import SAMPLE, ManifestCase, sample_document  # noqa: E402
from _dk_phase2_fixtures import (  # noqa: E402
    APP,
    RECORD,
    TRACKS,
    phase2_document,
    write_icons,
)
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_fixtures is imported


def _with(section: dict[str, Any], **changes: object) -> dict[str, Any]:
    """A deep copy of *section* with *changes* applied."""
    copied = copy.deepcopy(section)
    copied.update(changes)
    return copied


def _without(section: dict[str, Any], key: str) -> dict[str, Any]:
    """A deep copy of *section* without *key*."""
    copied = copy.deepcopy(section)
    del copied[key]
    return copied


class AppTests(ManifestCase):
    """The `app` section: names, a help line, and icons inside the manifest's folder."""

    def setUp(self) -> None:
        super().setUp()
        write_icons(self.tool_dir)

    def parse(self, value: object) -> dk_view_spec.AppSpec:
        """*value* parsed against the tool folder."""
        return dk_view_spec.parse_app(value, self.tool_dir)

    def refused_app(self, value: object) -> str:
        """The message *value* is refused with."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.parse(value)
        return str(caught.exception)

    def test_round_trip(self) -> None:
        app = self.parse(copy.deepcopy(APP))
        self.assertEqual(app.display_name, "Lyricstool")
        self.assertEqual(app.icon, self.tool_dir / "icon" / "app-icon.svg")
        self.assertEqual(app.small_icon, self.tool_dir / "icon" / "app-icon-small.svg")
        self.assertEqual(app.menu_icon, self.tool_dir / "icon" / "menu-icon.svg")
        self.assertEqual(app.help_line, APP["help_line"])

    def test_menu_icon_is_optional(self) -> None:
        self.assertIsNone(self.parse(_without(APP, "menu_icon")).menu_icon)
        self.assertIsNone(self.parse(_with(APP, menu_icon=None)).menu_icon)

    def test_choose_label_is_kept(self) -> None:
        app = self.parse(_with(APP, choose_label="Choose Albums\u2026"))
        self.assertEqual(app.choose_label, "Choose Albums\u2026")

    def test_choose_label_is_optional(self) -> None:
        self.assertIsNone(self.parse(copy.deepcopy(APP)).choose_label)
        self.assertIsNone(self.parse(_with(APP, choose_label=None)).choose_label)

    def test_choose_label_at_its_bound_is_kept(self) -> None:
        label = "C" * dk_view_spec.MAX_CHOOSE_LABEL
        self.assertEqual(self.parse(_with(APP, choose_label=label)).choose_label, label)

    def test_choose_label_refusals(self) -> None:
        over = "C" * (dk_view_spec.MAX_CHOOSE_LABEL + 1)
        cases: list[tuple[object, str]] = [
            (3, "app.choose_label must be a string"),
            ("", "app.choose_label is empty"),
            ("a\nb", "app.choose_label holds a line break"),
            ("a\u2028b", "app.choose_label holds a line break"),
            ("a\tb", "app.choose_label holds a control character"),
            ("a\x1bb", "app.choose_label holds a control character"),
            ("a\u202eb", "app.choose_label holds a control character"),
            (over, f"app.choose_label is over {dk_view_spec.MAX_CHOOSE_LABEL}"),
            # Past the shared one-line bound too: the label's own bound is named.
            ("C" * 201, f"app.choose_label is over {dk_view_spec.MAX_CHOOSE_LABEL}"),
        ]
        for label, message in cases:
            with self.subTest(label=label):
                self.assertIn(message, self.refused_app(_with(APP, choose_label=label)))

    def test_refusals(self) -> None:
        outside = self.root / "outside.svg"
        outside.write_text("<svg/>", encoding="utf-8", newline="\n")
        cases: list[tuple[object, str]] = [
            ([], "app must be a JSON object"),
            (_without(APP, "icon"), "app is missing key(s): icon"),
            (_with(APP, extra=1), "app has unknown key(s): extra"),
            (_with(APP, display_name=3), "app.display_name must be a string"),
            (_with(APP, display_name=""), "app.display_name is empty"),
            (_with(APP, display_name="a/b"), "app.display_name must be one path part"),
            (_with(APP, display_name="a:b"), "app.display_name must be one path part"),
            (_with(APP, display_name=".."), "app.display_name must be one path part"),
            (_with(APP, display_name="."), "app.display_name must be one path part"),
            (_with(APP, display_name="a\\b"), "app.display_name must be one path part"),
            (_with(APP, display_name="a\nb"), "app.display_name holds a control"),
            (_with(APP, display_name="a\tb"), "app.display_name holds a control"),
            (_with(APP, display_name="a\x1bb"), "app.display_name holds a control"),
            (_with(APP, display_name="a\x7f"), "app.display_name holds a control"),
            (_with(APP, display_name="a\x85b"), "app.display_name holds a control"),
            (_with(APP, display_name="a\u202eb"), "app.display_name holds a control"),
            (_with(APP, display_name="a\u200bb"), "app.display_name holds a control"),
            (_with(APP, help_line=""), "app.help_line is empty"),
            (_with(APP, icon=3), "app.icon must be a string"),
            (_with(APP, icon=""), "app.icon is empty"),
            (_with(APP, icon="../../outside.svg"), "app.icon must be inside"),
            (_with(APP, icon=str(outside)), "app.icon must be inside"),
            (
                _with(APP, small_icon="./icon/absent.svg"),
                "app.small_icon is not a file",
            ),
            (_with(APP, menu_icon="./icon"), "app.menu_icon is not a file"),
            (_with(APP, menu_icon="a\x00b"), "app.menu_icon"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, self.refused_app(value))


class AppNameTests(ManifestCase):
    """With an `app`, the manifest's name must fit a bundle id and a URL scheme."""

    def setUp(self) -> None:
        super().setUp()
        write_icons(self.tool_dir)

    def test_a_good_name_loads(self) -> None:
        for name in ("lyricstool", "Tool-2", "a", "a" * 64):
            with self.subTest(name=name):
                manifest = self.load(phase2_document(name=name))
                self.assertIsNotNone(manifest.app)

    def test_a_bad_name_is_refused(self) -> None:
        for name in ("-tool", "two words", "tool_x", "a" * 65, "tööl", "tool\n"):
            with self.subTest(name=name):
                message = self.refused(phase2_document(name=name))
                self.assertIn("with an app, name must match", message)

    def test_a_name_starting_with_a_digit_is_refused(self) -> None:
        # The name becomes a URL scheme, which must start with a letter (RFC 3986).
        for name in ("2tool", "9", "0-dock"):
            with self.subTest(name=name):
                message = self.refused(phase2_document(name=name))
                self.assertIn("with an app, name must match", message)

    def test_without_an_app_any_path_part_loads(self) -> None:
        document = phase2_document(name="two words")
        del document["app"]
        self.assertIsNone(self.load(document).app)
        self.assertEqual(self.load(sample_document(name="two words")).name, "two words")


class RecordTests(unittest.TestCase):
    """The `record` section: one `dir` group and one plain file name."""

    def test_round_trip(self) -> None:
        record = dk_view_spec.parse_record(copy.deepcopy(RECORD))
        self.assertEqual(record.file, "manifest.json")
        match = record.pattern.search("backup: .lyricstool/run-1/ kept")
        assert match is not None
        self.assertEqual(match.group("dir"), ".lyricstool/run-1")

    def test_refusals(self) -> None:
        cases: list[tuple[object, str]] = [
            ("x", "record must be a JSON object"),
            (_without(RECORD, "file"), "record is missing key(s): file"),
            (_with(RECORD, x=1), "record has unknown key(s): x"),
            (_with(RECORD, pattern=3), "record.pattern must be a string"),
            (_with(RECORD, pattern="("), "record.pattern does not compile"),
            (_with(RECORD, pattern="^x"), "exactly one group, named dir"),
            (_with(RECORD, pattern="(x)"), "exactly one group, named dir"),
            (_with(RECORD, pattern="(?P<run>x)"), "exactly one group, named dir"),
            (_with(RECORD, pattern="(?P<dir>x)(y)"), "exactly one group, named dir"),
            (_with(RECORD, file=3), "record.file must be a string"),
            (_with(RECORD, file=""), "record.file is empty"),
        ]
        for name in ("a/b", "..", ".", "a\\b", "/abs", "a\x00b"):
            cases.append((_with(RECORD, file=name), "record.file must be one plain"))
        for value, message in cases:
            with self.subTest(value=value):
                with self.assertRaises(dk_manifest.ManifestError) as caught:
                    dk_view_spec.parse_record(value)
                self.assertIn(message, str(caught.exception))


class TracksTests(unittest.TestCase):
    """The `tracks` section: dotted paths into a run record, and a tone per outcome."""

    def test_round_trip(self) -> None:
        tracks = dk_view_spec.parse_tracks(copy.deepcopy(TRACKS))
        self.assertEqual((tracks.schema_field, tracks.schema_value), ("schema", 1))
        self.assertEqual(tracks.list_field, "tracks")
        self.assertEqual(tracks.name_field, "path")
        self.assertEqual(tracks.outcome_field, "after.status")
        self.assertEqual(tracks.unreached_field, "after")
        self.assertEqual(
            tracks.detail_fields,
            (("Source", "after.source"), ("Kind", "after.kind")),
        )
        self.assertEqual(tracks.look_if_nonempty, ("after.check.flags",))
        self.assertEqual(dict(tracks.outcomes), TRACKS["outcomes"])
        with self.assertRaises(TypeError):
            tracks.outcomes["new"] = "done"  # type: ignore[index]

    def test_empty_lists_are_allowed(self) -> None:
        tracks = dk_view_spec.parse_tracks(
            _with(TRACKS, details=[], look_if_nonempty=[], outcomes={})
        )
        self.assertEqual((tracks.detail_fields, tracks.look_if_nonempty), ((), ()))

    def test_refusals(self) -> None:
        cases: list[tuple[object, str]] = [
            (3, "tracks must be a JSON object"),
            (_without(TRACKS, "unreached"), "tracks is missing key(s): unreached"),
            (_with(TRACKS, x=1), "tracks has unknown key(s): x"),
            (_with(TRACKS, schema=1), "tracks.schema must be a JSON object"),
            (_with(TRACKS, schema={"field": "schema"}), "missing key(s): equals"),
            (_with(TRACKS, schema={"field": "s", "equals": True}), "a whole number"),
            (_with(TRACKS, schema={"field": "s", "equals": "1"}), "a whole number"),
            (
                _with(TRACKS, schema={"field": "a b", "equals": 1}),
                "tracks.schema.field",
            ),
            (_with(TRACKS, list=3), "tracks.list must be a string"),
            (_with(TRACKS, details="x"), "tracks.details must be a list"),
            (_with(TRACKS, details=[["Source"]]), "tracks.details entry must be"),
            (_with(TRACKS, details=["ab"]), "tracks.details entry must be"),
            (_with(TRACKS, details=[[3, "a"]]), "tracks.details entry must be"),
            (_with(TRACKS, details=[["", "a"]]), "tracks.details title is empty"),
            (_with(TRACKS, details=[["S", "a..b"]]), "tracks.details path"),
            (_with(TRACKS, look_if_nonempty="a"), "tracks.look_if_nonempty must be"),
            (_with(TRACKS, look_if_nonempty=["1a"]), "tracks.look_if_nonempty path"),
            (_with(TRACKS, outcomes=[]), "tracks.outcomes must be a JSON object"),
            (
                _with(TRACKS, outcomes={"x": "loud"}),
                "tone must be done, quiet, or look",
            ),
            (_with(TRACKS, outcomes={"x": 1}), "tone must be done, quiet, or look"),
        ]
        for path in ("", "a..b", ".a", "a.", "1a", "a b", "a-b", "a.\n"):
            cases.append((_with(TRACKS, outcome=path), "not a dotted path"))
        for value, message in cases:
            with self.subTest(value=value):
                with self.assertRaises(dk_manifest.ManifestError) as caught:
                    dk_view_spec.parse_tracks(value)
                self.assertIn(message, str(caught.exception))


_OVERRIDE = {"path": "a.b", "equals": "X", "outcome": "stopped", "tone": "quiet"}
_REASON = {"path": "after.error", "text": "failed at {stage}: {message}"}
_COVER = {"files": ["cover.jpg", "folder.jpg"], "embedded": True}


def _refused_tracks(**changes: object) -> str:
    """The message `tracks` with *changes* is refused with."""
    try:
        dk_view_spec.parse_tracks(_with(TRACKS, **changes))
    except dk_manifest.ManifestError as error:
        return str(error)
    raise AssertionError(f"not refused: {changes!r}")


class TracksExtrasTests(unittest.TestCase):
    """`tracks`' optional overrides, reasons and notes."""

    def test_tracks_without_the_new_keys_still_load(self) -> None:
        tracks = dk_view_spec.parse_tracks(copy.deepcopy(TRACKS))
        self.assertEqual(
            (tracks.overrides, tracks.reasons, dict(tracks.notes)), ((), (), {})
        )
        both = _with(TRACKS, overrides=[_OVERRIDE], reasons=[_REASON], notes={"x": "y"})
        tracks = dk_view_spec.parse_tracks(both)
        self.assertEqual(tracks.overrides, (dk_view_spec.OutcomeOverride(**_OVERRIDE),))
        self.assertEqual(tracks.reasons, (dk_view_spec.ReasonSource(**_REASON),))
        self.assertEqual(dict(tracks.notes), {"x": "y"})

    def test_an_override_needs_a_known_tone(self) -> None:
        message = _refused_tracks(overrides=[_with(_OVERRIDE, tone="loud")])
        self.assertIn("tracks.overrides[0].tone must be done, quiet, or look", message)

    def test_overrides_are_capped_at_eight(self) -> None:
        self.assertIn("at most 8", _refused_tracks(overrides=[_OVERRIDE] * 9))
        self.assertIn("at most 8", _refused_tracks(reasons=[_REASON] * 9))

    def test_a_reason_placeholder_must_be_a_plain_name(self) -> None:
        for text in ("{0}", "{a.b}", "{A}", "{a!r}", "{a:x}", "{", "{}"):
            with self.subTest(text=text):
                message = _refused_tracks(reasons=[_with(_REASON, text=text)])
                self.assertIn("tracks.reasons[0].text", message)

    def test_a_reason_text_over_200_characters_is_refused(self) -> None:
        dk_view_spec.parse_tracks(
            _with(TRACKS, reasons=[_with(_REASON, text="a" * 200)])
        )
        message = _refused_tracks(reasons=[_with(_REASON, text="a" * 201)])
        self.assertIn("tracks.reasons[0].text is over 200 characters", message)

    def test_other_refusals(self) -> None:
        cases: list[tuple[dict[str, object], str]] = [
            ({"overrides": {}}, "tracks.overrides must be a list"),
            ({"overrides": [3]}, "tracks.overrides[0] must be a JSON object"),
            ({"overrides": [_without(_OVERRIDE, "tone")]}, "missing key(s): tone"),
            ({"overrides": [_with(_OVERRIDE, path="a b")]}, "not a dotted path"),
            ({"overrides": [_with(_OVERRIDE, equals=1)]}, "equals must be a string"),
            ({"overrides": [_with(_OVERRIDE, outcome="")]}, "outcome is empty"),
            ({"reasons": [_with(_REASON, x=1)]}, "unknown key(s): x"),
            ({"reasons": [_with(_REASON, text="a\nb")]}, "holds a line break"),
            ({"notes": []}, "tracks.notes must be a JSON object"),
            ({"notes": {"x": ""}}, "tracks.notes.x is empty"),
            ({"notes": {"x": "a" * 201}}, "tracks.notes.x is over 200"),
            ({"notes": {"x": "a\rb"}}, "tracks.notes.x holds a line break"),
            ({"notes": {str(n): "a" for n in range(33)}}, "at most 32"),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                self.assertIn(message, _refused_tracks(**changes))


class CoverTests(ManifestCase):
    """`app.cover`: plain file names to try, then whether to try the embedded picture."""

    def refused_cover(self, cover: object) -> str:
        """The message `app` with *cover* is refused with."""
        write_icons(self.tool_dir)
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_view_spec.parse_app(_with(APP, cover=cover), self.tool_dir)
        return str(caught.exception)

    def test_a_cover_round_trips_and_is_optional(self) -> None:
        write_icons(self.tool_dir)
        app = dk_view_spec.parse_app(_with(APP, cover=_COVER), self.tool_dir)
        self.assertEqual(
            app.cover, dk_view_spec.CoverSpec(("cover.jpg", "folder.jpg"), True)
        )
        self.assertIsNone(
            dk_view_spec.parse_app(copy.deepcopy(APP), self.tool_dir).cover
        )

    def test_a_cover_file_name_with_a_slash_is_refused(self) -> None:
        for name in ("a/b.jpg", "..", ".", "", 3):
            with self.subTest(name=name):
                message = self.refused_cover(_with(_COVER, files=[name]))
                self.assertIn("app.cover.files[0]", message)

    def test_a_cover_needs_one_file(self) -> None:
        for files in ([], ["a"] * 17, "a"):
            with self.subTest(files=files):
                message = self.refused_cover(_with(_COVER, files=files))
                self.assertIn("app.cover.files must be a list of 1 to 16", message)

    def test_other_cover_refusals(self) -> None:
        self.assertIn("app.cover must be a JSON object", self.refused_cover([]))
        missing = self.refused_cover(_without(_COVER, "embedded"))
        self.assertIn("app.cover is missing key(s): embedded", missing)
        wrong = self.refused_cover(_with(_COVER, embedded=1))
        self.assertIn("app.cover.embedded must be true or false", wrong)

    def test_of_two_bad_flags_the_same_one_is_always_named(self) -> None:
        class Backward(frozenset[str]):
            """The flags in an order a run's string hashing could give them."""

            def __iter__(self) -> Iterator[str]:
                return iter(sorted(super().__iter__(), reverse=True))

        flags = dk_view_spec._COVER_FLAGS  # noqa: SLF001 - its order is the subject
        bad = _with(_COVER, show_on_finished=1, show_squareness=1)
        for order in (flags, Backward(flags)):
            with mock.patch.object(dk_view_spec, "_COVER_FLAGS", order):
                message = self.refused_cover(bad)
            self.assertIn("app.cover.show_on_finished must be true or false", message)


class ManifestSectionsTests(ManifestCase):
    """A manifest carries each section it holds, and None for each it does not."""

    def test_a_phase_two_manifest_carries_all_three(self) -> None:
        write_icons(self.tool_dir)
        manifest = self.load(phase2_document())
        assert manifest.app is not None and manifest.record is not None
        self.assertEqual(manifest.app.display_name, "Lyricstool")
        self.assertEqual(manifest.record.file, "manifest.json")
        self.assertIsNotNone(manifest.tracks)

    def test_a_phase_one_manifest_carries_none(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual((manifest.app, manifest.record, manifest.tracks), (None,) * 3)

    def test_a_section_error_refuses_the_manifest(self) -> None:
        self.assertIn("record", self.refused(sample_document(record=3)))
        self.assertIn("tracks", self.refused(sample_document(tracks=3)))
        self.assertIn("app", self.refused(sample_document(app=3)))


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)


def _mutations(section: dict[str, Any]) -> st.SearchStrategy[dict[str, Any]]:
    """*section* with one key replaced by arbitrary JSON, or removed."""

    def mutate(key: str, value: object, drop: bool) -> dict[str, Any]:
        copied = copy.deepcopy(section)
        if drop:
            copied.pop(key, None)
        else:
            copied[key] = value
        return copied

    keys = st.sampled_from([*sorted(section), "extra"])
    return st.builds(mutate, keys, _JSON | st.text(max_size=12), st.booleans())


class ViewSpecFuzzTests(unittest.TestCase):
    """Each section parser raises nothing but ManifestError on any JSON value."""

    @given(st.one_of(_JSON, _mutations(APP)))
    def test_fuzz_parse_app(self, value: object) -> None:
        with TemporaryDirectory() as scratch:
            tool_dir = Path(scratch).resolve()
            write_icons(tool_dir)
            try:
                app = dk_view_spec.parse_app(value, tool_dir)
            except dk_manifest.ManifestError:
                return
            self.assertTrue(app.icon.is_relative_to(tool_dir))

    @given(st.one_of(_JSON, _mutations(RECORD)))
    def test_fuzz_parse_record(self, value: object) -> None:
        try:
            record = dk_view_spec.parse_record(value)
        except dk_manifest.ManifestError:
            return
        self.assertEqual(list(record.pattern.groupindex), ["dir"])

    @given(st.one_of(_JSON, _mutations(TRACKS)))
    def test_fuzz_parse_tracks(self, value: object) -> None:
        try:
            tracks = dk_view_spec.parse_tracks(value)
        except dk_manifest.ManifestError:
            return
        self.assertTrue(set(tracks.outcomes.values()) <= {"done", "quiet", "look"})


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
