"""The opt-in cover flags, `media`, `tracks.changes` and `run_notes`, and `callouts`.

Each key is optional: a manifest that declares none of them prints the status document it
always printed, so every other tool's Dock app keeps its shape. Every manifest document is
invented (see ``_dk_phase2_fixtures``); the fixture's run action gives the summary names
`written`, `unsynced` and the like, and its undo and sync are the actions a callout names.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _dk_phase2_fixtures import (  # noqa: E402 - beside this file
    ACTIONS,
    APP,
    TRACKS,
    phase2_document,
    write_icons,
)
from _dk_state import StateCase  # noqa: E402 - a temporary home
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_media_callouts  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_status  # noqa: E402 - on sys.path once _dk_seams is imported

_FLAGS = ("row_thumbnail", "show_on_finished", "show_squareness")
_COVER: dict[str, Any] = {"files": ["folder.jpg"], "embedded": True}
_MEDIA: dict[str, Any] = {"before": "media.before", "after": "media.after"}
_MEDIA_SHOWN: dict[str, Any] = {
    **_MEDIA,
    "before_label": "Before",
    "after_label": "After",
}
_CALLOUT: dict[str, Any] = {
    "field": "unsynced",
    "above": 2,
    "tone": "review",
    "text": "{unsynced} {unsynced:track|tracks} without timing: Sync timing adds it",
}
_WHERE = "actions.run.callouts[0]"

#: Any JSON value, for the never-crash properties.
_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)


def _changed(base: dict[str, Any]) -> st.SearchStrategy[dict[str, Any]]:
    """*base* with up to three of its keys holding any JSON value."""
    return st.dictionaries(st.sampled_from(sorted(base)), _JSON, max_size=3).map(
        lambda changes: {**base, **changes}
    )


def _with_action(name: str, **changes: object) -> dict[str, Any]:
    """The fixture manifest whose action *name* has *changes* applied."""
    actions = copy.deepcopy(ACTIONS)
    actions[name].update(changes)
    return phase2_document(actions=actions)


def _with_global(**changes: object) -> dict[str, Any]:
    """The fixture manifest with a global action, `sweep`, holding *changes*."""
    actions = copy.deepcopy(ACTIONS)
    actions["sweep"] = {
        "label": "Sweep",
        "command": ["{python}", "./sweep.py"],
        "timeout_seconds": 60,
        "summary": copy.deepcopy(ACTIONS["undo"]["summary"]),
        "scope": "global",
        **changes,
    }
    return phase2_document(actions=actions)


def _callout(**changes: object) -> dict[str, Any]:
    """The fixture manifest whose run declares _CALLOUT with *changes* applied."""
    return _with_action("run", callouts=[{**_CALLOUT, **changes}])


class ManifestCase(StateCase):
    """A temporary tool folder holding the fixture's icons, and an empty state folder."""

    def setUp(self) -> None:
        super().setUp()
        self.tool_dir = self.home / "tool"
        write_icons(self.tool_dir)

    def parsed(self, document: dict[str, Any]) -> dk_manifest.Manifest:
        """*document* parsed as a manifest in the tool folder."""
        return dk_manifest.parse_manifest(document, self.tool_dir)

    def shown(self, document: dict[str, Any]) -> dict[str, Any]:
        """*document*'s status document, through a JSON round trip."""
        built = dk_status.status_document(self.parsed(document), self.home / "state", 5)
        return dict(json.loads(json.dumps(built)))

    def shown_action(self, document: dict[str, Any], name: str) -> dict[str, Any]:
        """The action *name* in *document*'s status document."""
        (found,) = [
            dict(action)
            for action in self.shown(document)["actions"]
            if action["name"] == name
        ]
        return found

    def refused(self, document: dict[str, Any], message: str) -> None:
        """Check that *document* is refused with exactly *message*."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.parsed(document)
        self.assertEqual(str(caught.exception), message)


class CoverFlagTests(ManifestCase):
    """`app.cover`'s three flags: false when left out, and then not printed."""

    @staticmethod
    def cover(**changes: object) -> dict[str, Any]:
        """The fixture manifest whose app declares _COVER with *changes* applied."""
        return phase2_document(app={**APP, "cover": {**_COVER, **changes}})

    def test_without_flags_the_cover_keeps_its_shape(self) -> None:
        self.assertEqual(self.shown(self.cover())["cover"], _COVER)

    def test_each_flag_is_kept_and_printed_alone(self) -> None:
        for flag in _FLAGS:
            with self.subTest(flag=flag):
                document = self.cover(**{flag: True})
                app = self.parsed(document).app
                assert app is not None and app.cover is not None
                self.assertEqual(
                    [getattr(app.cover, each) for each in _FLAGS],
                    [each == flag for each in _FLAGS],
                )
                self.assertEqual(self.shown(document)["cover"], {**_COVER, flag: True})

    def test_false_and_null_read_as_left_out(self) -> None:
        for value in (False, None):
            with self.subTest(value=value):
                document = self.cover(**dict.fromkeys(_FLAGS, value))
                self.assertEqual(self.shown(document)["cover"], _COVER)

    def test_a_flag_that_is_no_boolean_is_refused(self) -> None:
        for flag in _FLAGS:
            values: tuple[object, ...] = (1, 0, "true", [])
            for value in values:
                with self.subTest(flag=flag, value=value):
                    self.refused(
                        self.cover(**{flag: value}),
                        f"app.cover.{flag} must be true or false",
                    )


class TracksChangesTests(ManifestCase):
    """`tracks.changes` and `tracks.run_notes`: dotted paths, printed when declared."""

    def test_both_are_kept_and_printed(self) -> None:
        document = phase2_document(
            tracks={**TRACKS, "changes": "after.changes", "run_notes": "notes"}
        )
        tracks = self.parsed(document).tracks
        assert tracks is not None
        self.assertEqual((tracks.changes, tracks.run_notes), ("after.changes", "notes"))
        shown = self.shown(document)["tracks"]
        self.assertEqual(
            (shown["changes"], shown["run_notes"]), ("after.changes", "notes")
        )

    def test_an_actions_own_tracks_take_them_too(self) -> None:
        document = _with_action("sync", tracks={**TRACKS, "changes": "changes"})
        shown = self.shown_action(document, "sync")["tracks"]
        self.assertEqual(shown["changes"], "changes")
        self.assertNotIn("run_notes", shown)

    def test_left_out_or_null_neither_is_printed(self) -> None:
        for tracks in (TRACKS, {**TRACKS, "changes": None, "run_notes": None}):
            with self.subTest(tracks=tracks):
                shown = self.shown(phase2_document(tracks=tracks))["tracks"]
                self.assertNotIn("changes", shown)
                self.assertNotIn("run_notes", shown)

    def test_a_bad_path_is_refused(self) -> None:
        for key in ("changes", "run_notes"):
            for path in ("", "after..changes", ".changes", "a b", "../notes"):
                with self.subTest(key=key, path=path):
                    self.refused(
                        phase2_document(tracks={**TRACKS, key: path}),
                        f"tracks.{key} is not a dotted path: {path!r}",
                    )
            self.refused(
                phase2_document(tracks={**TRACKS, key: 3}),
                f"tracks.{key} must be a string",
            )


class MediaTests(ManifestCase):
    """`media`: a before and an after image, the manifest's or an action's own."""

    def test_the_manifests_media_takes_default_labels(self) -> None:
        document = phase2_document(media=_MEDIA)
        self.assertEqual(
            self.parsed(document).media,
            dk_media_callouts.MediaSpec("media.before", "media.after"),
        )
        self.assertEqual(self.shown(document)["media"], _MEDIA_SHOWN)

    def test_an_actions_own_media_and_labels_are_kept(self) -> None:
        own = {
            "before": "undo_media.before",
            "after": "undo_media.after",
            "before_label": "Was",
            "after_label": "x" * 40,
        }
        document = _with_action("undo", media=own)
        self.assertEqual(self.shown_action(document, "undo")["media"], own)
        self.assertNotIn("media", self.shown(document))
        self.assertNotIn("media", self.shown_action(document, "run"))

    def test_the_label_of_an_unchanged_image_is_printed_only_when_given(self) -> None:
        media = {**_MEDIA, "unchanged_label": "Picture unchanged"}
        self.assertEqual(
            self.shown(phase2_document(media=media))["media"],
            {**_MEDIA_SHOWN, "unchanged_label": "Picture unchanged"},
        )
        media["unchanged_label"] = None
        self.assertEqual(
            self.shown(phase2_document(media=media))["media"], _MEDIA_SHOWN
        )
        media["unchanged_label"] = "x" * 41
        self.refused(
            phase2_document(media=media),
            "media.unchanged_label is over 40 characters",
        )

    def test_a_null_label_takes_the_default(self) -> None:
        media = {**_MEDIA, "before_label": None, "after_label": None}
        self.assertEqual(
            self.shown(phase2_document(media=media))["media"], _MEDIA_SHOWN
        )

    def test_left_out_or_null_it_is_not_printed(self) -> None:
        for document in (
            phase2_document(),
            {**_with_action("run", media=None), "media": None},
        ):
            self.assertIsNone(self.parsed(document).media)
            self.assertNotIn("media", self.shown(document))
            self.assertNotIn("media", self.shown_action(document, "run"))

    def test_a_bad_media_is_refused(self) -> None:
        cases: tuple[tuple[object, str], ...] = (
            ([], "media must be a JSON object"),
            ({"before": "a"}, "media is missing key(s): after"),
            ({**_MEDIA, "extra": 1}, "media has unknown key(s): extra"),
            ({**_MEDIA, "before": ""}, "media.before is not a dotted path: ''"),
            ({**_MEDIA, "after": None}, "media.after must be a string"),
            ({**_MEDIA, "before_label": ""}, "media.before_label is empty"),
            (
                {**_MEDIA, "after_label": "x" * 41},
                "media.after_label is over 40 characters",
            ),
            (
                {**_MEDIA, "after_label": "a\nb"},
                "media.after_label holds a line break",
            ),
        )
        for media, message in cases:
            with self.subTest(message=message):
                self.refused(phase2_document(media=media), message)
                self.refused(
                    _with_action("undo", media=media), f"actions.undo.{message}"
                )

    def test_a_global_action_may_not_declare_it(self) -> None:
        self.refused(
            _with_global(media=_MEDIA),
            "actions.sweep.media is not for a global action",
        )


class CalloutTests(ManifestCase):
    """`callouts`: each a summary count, its text, and maybe the action that settles it."""

    def test_a_callout_is_kept_and_printed(self) -> None:
        document = _callout(action="sync")
        self.assertEqual(
            self.parsed(document).actions["run"].callouts,
            (
                dk_media_callouts.CalloutSpec(
                    "unsynced", 2, "review", _CALLOUT["text"], None, "sync"
                ),
            ),
        )
        self.assertEqual(
            self.shown_action(document, "run")["callouts"],
            [{**_CALLOUT, "action": "sync"}],
        )

    def test_the_optional_keys_are_left_out_of_the_status(self) -> None:
        for changes in ({}, {"fallback_text": None, "action": None}):
            with self.subTest(changes=changes):
                shown = self.shown_action(_callout(**changes), "run")
                self.assertEqual(shown["callouts"], [_CALLOUT])

    def test_above_is_zero_when_left_out_or_null(self) -> None:
        bare = {key: value for key, value in _CALLOUT.items() if key != "above"}
        for callout in (bare, {**bare, "above": None}):
            with self.subTest(callout=callout):
                shown = self.shown_action(
                    _with_action("run", callouts=[callout]), "run"
                )
                self.assertEqual(shown["callouts"], [{**_CALLOUT, "above": 0}])

    def test_order_and_the_most_are_kept(self) -> None:
        many = [{**_CALLOUT, "above": index, "tone": "info"} for index in range(16)]
        shown = self.shown_action(_with_action("run", callouts=many), "run")
        self.assertEqual(shown["callouts"], many)

    def test_left_out_or_null_none_are_printed(self) -> None:
        for document in (phase2_document(), _with_action("run", callouts=None)):
            self.assertEqual(self.parsed(document).actions["run"].callouts, ())
            self.assertNotIn("callouts", self.shown_action(document, "run"))

    def test_a_list_of_none_or_too_many_is_refused(self) -> None:
        lists: tuple[object, ...] = ([], [_CALLOUT] * 17, {}, "x")
        for callouts in lists:
            with self.subTest(kind=type(callouts)):
                self.refused(
                    _with_action("run", callouts=callouts),
                    "actions.run.callouts must be a list of 1 to 16 callouts",
                )

    def test_a_bad_shape_is_refused(self) -> None:
        cases: tuple[tuple[dict[str, object], str], ...] = (
            ({"extra": 1}, " has unknown key(s): extra"),
            ({"field": ""}, ".field is empty"),
            ({"above": -1}, ".above must be a whole number, zero or more"),
            ({"above": True}, ".above must be a whole number"),
            ({"above": 1.5}, ".above must be a whole number"),
            ({"tone": "look"}, ".tone must be review or info"),
            ({"tone": ["review"]}, ".tone must be review or info"),
            ({"text": ""}, ".text is empty"),
            ({"text": "a\nb"}, ".text holds a line break"),
            ({"text": "x" * 201}, ".text is over 200 characters"),
            ({"fallback_text": ""}, ".fallback_text is empty"),
            ({"action": ""}, ".action is empty"),
        )
        for changes, message in cases:
            with self.subTest(message=message, changes=changes):
                self.refused(_callout(**changes), f"{_WHERE}{message}")

    def test_the_field_is_one_of_the_declaring_actions_summary(self) -> None:
        # `undone` is undo's own, which run's rows never hold.
        self.refused(
            _callout(field="undone"),
            f"{_WHERE}.field names neither a group nor a sum of run's summary: undone",
        )

    def test_the_action_is_a_declared_item_action(self) -> None:
        self.refused(
            _callout(action="shrink"), f"{_WHERE}.action names no action: shrink"
        )
        document = _with_global()
        document["actions"]["run"]["callouts"] = [{**_CALLOUT, "action": "sweep"}]
        self.refused(document, f"{_WHERE}.action names global action: sweep")

    def test_a_global_action_may_not_declare_them(self) -> None:
        self.refused(
            _with_global(callouts=[_CALLOUT]),
            "actions.sweep.callouts is not for a global action",
        )


class CalloutTemplateTests(ManifestCase):
    """A name outside the summary is a run-record field, and needs a fallback."""

    def test_a_record_field_with_a_fallback_is_kept(self) -> None:
        changes = {
            "text": "{unsynced} off by {off_text}",
            "fallback_text": "{unsynced} {unsynced:is|are} off",
        }
        shown = self.shown_action(_callout(**changes), "run")
        self.assertEqual(shown["callouts"], [{**_CALLOUT, **changes}])

    def test_a_record_field_without_a_fallback_is_refused(self) -> None:
        self.refused(
            _callout(text="off by {off_text} or {also}"),
            f"{_WHERE}.fallback_text is required: text names run-record field(s):"
            " also, off_text",
        )

    def test_a_fallback_names_only_the_summarys_fields(self) -> None:
        self.refused(
            _callout(text="off by {off_text}", fallback_text="off by {off_text}"),
            f"{_WHERE}.fallback_text names neither a group nor a sum: off_text",
        )

    def test_a_template_the_window_cannot_fill_is_refused(self) -> None:
        allowed = "allows only {name} and {name:singular|plural} fields"
        cases = (
            # Count words are for a summary's number, even beside a plain use.
            ("{off:one|many}", "names neither a group nor a sum: off"),
            ("{off} {off:one|many}", "names neither a group nor a sum: off"),
            ("{}", "names neither a group nor a sum: (empty)"),
            ("{0}", "names neither a group nor a sum: 0"),
            ("{off text}", "names neither a group nor a sum: off text"),
            ("{off.real}", "field is an attribute or index: off.real"),
            ("{unsynced[0]}", "field is an attribute or index: unsynced[0]"),
            ("{off!r}", allowed),
            ("{unsynced:>3}", allowed),
        )
        for text, message in cases:
            for key in ("text", "fallback_text"):
                with self.subTest(text=text, key=key):
                    self.refused(
                        _callout(**{"fallback_text": "off", key: text}),
                        f"{_WHERE}.{key} {message}",
                    )

    def test_a_malformed_template_is_refused(self) -> None:
        for key in ("text", "fallback_text"):
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(
                    dk_manifest.ManifestError, rf"{key} is not a valid template"
                ),
            ):
                self.parsed(_callout(**{key: "{unsynced"}))


class FuzzTests(unittest.TestCase):
    """Any JSON value is parsed or refused with a ManifestError, never a crash."""

    @given(st.one_of(_JSON, _changed(_MEDIA_SHOWN)))
    def test_fuzz_parse_media(self, value: object) -> None:
        try:
            media = dk_media_callouts.parse_media(value, "media")
        except dk_manifest.ManifestError:
            return
        self.assertEqual(media is None, value is None)

    @given(st.one_of(_JSON, st.lists(_changed(_CALLOUT), max_size=3)))
    def test_fuzz_parse_callouts(self, value: object) -> None:
        try:
            callouts = dk_media_callouts.parse_callouts(value, "callouts")
        except dk_manifest.ManifestError:
            return
        self.assertEqual(callouts == (), value is None)
        for callout in callouts:
            self.assertIn(callout.tone, dk_media_callouts.CALLOUT_TONES)
            self.assertGreaterEqual(callout.above, 0)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
