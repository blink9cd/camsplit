"""dk_action_button: `pick_file`, `{file}`, `{file_name}`, `group`, `group_symbol`, and `offer_without_record`.

Tests manifest parsing, validation, and status JSON emission for item-action file
pickers, global-action toolbar menu grouping, and recordless-row offering.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit's sibling libraries on sys.path
from _dk_phase2_fixtures import (  # noqa: E402 - puts the kit on the path
    ACTIONS,
    action_with,
    phase2_document,
    write_icons,
)
from _dk_state import StateCase  # noqa: E402 - a temporary home
import dk_action_button  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_status  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported

_PICK_FILE: dict[str, Any] = {
    "extensions": ["jpg", "jpeg", "png"],
    "prompt": "Choose cover image",
}

_PICK_ACTION: dict[str, Any] = {
    "label": "Choose cover",
    "command": ["{python}", "./tool.py", "--item", "{item}", "--file", "{file}"],
    "timeout_seconds": 60,
    "summary": {
        "pattern": "^done (?P<done>\\d+)",
        "sums": {},
        "template": "{done} done",
    },
    "pick_file": _PICK_FILE,
    "confirm": "Use {file_name} for {item_name}?",
}

_GLOBAL_ACTION: dict[str, Any] = {
    "label": "Sweep library",
    "scope": "global",
    "command": ["{python}", "./tool.py", "--sweep"],
    "timeout_seconds": 120,
    "summary": {
        "pattern": "^swept (?P<swept>\\d+)",
        "sums": {},
        "template": "{swept} swept",
    },
}


def _parsed(actions: dict[str, Any]) -> dict[str, dk_actions.Action]:
    """*actions* parsed as a manifest's `actions`."""
    return dict(dk_actions.parse_actions({"actions": actions}))


def _refused(actions: dict[str, Any]) -> str:
    """The ManifestError message *actions* is refused with."""
    try:
        dk_actions.parse_actions({"actions": actions})
    except dk_manifest.ManifestError as error:
        return str(error)
    raise AssertionError(f"not refused: {actions!r}")


def _with_pick(**overrides: object) -> dict[str, Any]:
    """Fixture actions plus a `choose` item action with *overrides*."""
    actions = {name: dict(entry) for name, entry in ACTIONS.items()}
    actions["choose"] = {**_PICK_ACTION, **overrides}
    return actions


def _with_global(**overrides: object) -> dict[str, Any]:
    """Fixture actions plus a `sweep` global action with *overrides*."""
    actions = {name: dict(entry) for name, entry in ACTIONS.items()}
    actions["sweep"] = {**_GLOBAL_ACTION, **overrides}
    return actions


class PickFileManifestTests(unittest.TestCase):
    """Parsing and validation of `pick_file`, `{file}`, and `{file_name}`."""

    def test_valid_pick_file_and_confirm_fields_load(self) -> None:
        choose = _parsed(_with_pick())["choose"]
        self.assertEqual(
            choose.pick_file,
            dk_action_button.FilePickSpec(
                extensions=("jpg", "jpeg", "png"),
                prompt="Choose cover image",
                in_item=False,
            ),
        )
        self.assertEqual(choose.confirm, "Use {file_name} for {item_name}?")

    def test_pick_file_in_item_accepts_bools_and_defaults_false(self) -> None:
        for raw, expected in ((None, False), (False, False), (True, True)):
            with self.subTest(raw=raw):
                spec = _parsed(_with_pick(pick_file={**_PICK_FILE, "in_item": raw}))[
                    "choose"
                ].pick_file
                assert spec is not None
                self.assertIs(spec.in_item, expected)

    def test_pick_file_in_item_refuses_non_bool(self) -> None:
        bad_values: tuple[object, ...] = ("yes", 1, [])
        for bad in bad_values:
            with self.subTest(bad=bad):
                self.assertIn(
                    "actions.choose.pick_file.in_item must be true or false",
                    _refused(_with_pick(pick_file={**_PICK_FILE, "in_item": bad})),
                )

    def test_absent_or_null_pick_file_is_none(self) -> None:
        self.assertIsNone(_parsed(ACTIONS)["run"].pick_file)
        self.assertIsNone(
            _parsed(action_with("undo", pick_file=None))["undo"].pick_file
        )

    def test_pick_file_is_forbidden_on_global_action(self) -> None:
        message = _refused(_with_global(pick_file=_PICK_FILE))
        self.assertIn("actions.sweep.pick_file is not for a global action", message)

    def test_bad_pick_file_shapes_are_refused(self) -> None:
        cases: list[tuple[object, str]] = [
            ("jpg", "actions.choose.pick_file must be a JSON object"),
            (
                {"extensions": ["jpg"]},
                "actions.choose.pick_file is missing key(s): prompt",
            ),
            (
                {"prompt": "Pick"},
                "actions.choose.pick_file is missing key(s): extensions",
            ),
            (
                {**_PICK_FILE, "extra": 1},
                "actions.choose.pick_file has unknown key(s): extra",
            ),
            (
                {**_PICK_FILE, "extensions": []},
                "actions.choose.pick_file.extensions must be a list of 1 to",
            ),
            (
                {**_PICK_FILE, "extensions": ["jpg"] * 17},
                "actions.choose.pick_file.extensions must be a list of 1 to",
            ),
            (
                {**_PICK_FILE, "extensions": [3]},
                "actions.choose.pick_file.extensions[0] must be a string",
            ),
            (
                {**_PICK_FILE, "extensions": [""]},
                "actions.choose.pick_file.extensions[0] is empty",
            ),
            (
                {**_PICK_FILE, "extensions": [".jpg"]},
                "actions.choose.pick_file.extensions[0]",
            ),
            (
                {**_PICK_FILE, "extensions": ["JPG"]},
                "actions.choose.pick_file.extensions[0]",
            ),
            (
                {**_PICK_FILE, "extensions": ["j pg"]},
                "actions.choose.pick_file.extensions[0]",
            ),
            (
                {**_PICK_FILE, "extensions": ["a" * 17]},
                "actions.choose.pick_file.extensions[0]",
            ),
            (
                {**_PICK_FILE, "prompt": 3},
                "actions.choose.pick_file.prompt must be a string",
            ),
            (
                {**_PICK_FILE, "prompt": ""},
                "actions.choose.pick_file.prompt is empty",
            ),
            (
                {**_PICK_FILE, "prompt": "line1\nline2"},
                "actions.choose.pick_file.prompt holds a line break",
            ),
        ]
        for value, snippet in cases:
            with self.subTest(value=value):
                self.assertIn(snippet, _refused(_with_pick(pick_file=value)))

    def test_file_placeholder_rules(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            (
                _with_pick(command=["{python}", "./tool.py", "{item}"]),
                "actions.choose.command must hold {file} exactly once",
            ),
            (
                _with_pick(
                    command=["{python}", "./tool.py", "{item}", "{file}", "{file}"]
                ),
                "actions.choose.command must hold {file} exactly once",
            ),
            (
                _with_pick(
                    command=["{python}", "./tool.py", "{item}", "--file={file}"]
                ),
                "actions.choose.command: {file} must be a whole argv part",
            ),
            (
                action_with(
                    "undo", command=["{python}", "./tool.py", "{item}", "{file}"]
                ),
                "actions.undo.command: {file} requires pick_file",
            ),
            (
                action_with(
                    "undo", command=["{python}", "./tool.py", "{item}", "--file={file}"]
                ),
                "actions.undo.command: {file} requires pick_file",
            ),
            (
                _with_global(command=["{python}", "./tool.py", "{file}"]),
                "actions.sweep.command: {file} requires pick_file",
            ),
        ]
        for actions, snippet in cases:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, _refused(actions))

    def test_confirm_file_name_rules(self) -> None:
        self.assertIn(
            "actions.undo.confirm",
            _refused(action_with("undo", confirm="Use {file_name}?")),
        )
        self.assertIn(
            "actions.choose.confirm",
            _refused(_with_pick(confirm="Use {file_name!r}?")),
        )
        self.assertIn(
            "actions.choose.confirm",
            _refused(_with_pick(confirm="Use {other}?")),
        )


class GroupManifestTests(unittest.TestCase):
    """Parsing and validation of `group` and `group_symbol` on global and item actions."""

    def test_valid_group_and_group_symbol_load(self) -> None:
        sweep = _parsed(
            _with_global(
                group="Library", group_symbol="books.vertical", subgroup="Maintenance"
            )
        )["sweep"]
        self.assertEqual(sweep.group, "Library")
        self.assertEqual(sweep.group_symbol, "books.vertical")
        self.assertEqual(sweep.subgroup, "Maintenance")

    def test_item_action_group_and_group_symbol_load(self) -> None:
        undo = _parsed(
            action_with(
                "undo", group="More", group_symbol="ellipsis.circle", subgroup="Backups"
            )
        )["undo"]
        self.assertEqual(undo.group, "More")
        self.assertEqual(undo.group_symbol, "ellipsis.circle")
        self.assertEqual(undo.subgroup, "Backups")

    def test_group_without_symbol_and_absent_group(self) -> None:
        sweep_only = _parsed(_with_global(group="Library"))["sweep"]
        self.assertEqual(sweep_only.group, "Library")
        self.assertIsNone(sweep_only.group_symbol)
        self.assertIsNone(sweep_only.subgroup)
        undo_only = _parsed(action_with("undo", group="More"))["undo"]
        self.assertEqual(undo_only.group, "More")
        self.assertIsNone(undo_only.group_symbol)
        self.assertIsNone(undo_only.subgroup)
        plain = _parsed(_with_global())["sweep"]
        self.assertIsNone(plain.group)
        self.assertIsNone(plain.group_symbol)
        self.assertIsNone(plain.subgroup)

    def test_group_and_group_symbol_refusals(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            (
                action_with("run", group="More"),
                "actions.run.group is not for the run action",
            ),
            (
                action_with("run", group_symbol="ellipsis.circle"),
                "actions.run.group_symbol requires group",
            ),
            (
                action_with("undo", group_symbol="ellipsis.circle"),
                "actions.undo.group_symbol requires group",
            ),
            (
                _with_global(group_symbol="books.vertical"),
                "actions.sweep.group_symbol requires group",
            ),
            (
                _with_global(group=3),
                "actions.sweep.group must be a string",
            ),
            (
                _with_global(group=""),
                "actions.sweep.group is empty",
            ),
            (
                _with_global(group="a\nb"),
                "actions.sweep.group holds a line break",
            ),
            (
                _with_global(group="a" * (dk_action_button.MAX_GROUP_LABEL + 1)),
                "actions.sweep.group is over",
            ),
            (
                _with_global(group="Library", group_symbol="Bad Symbol"),
                "actions.sweep.group_symbol may hold only",
            ),
            (
                action_with("run", subgroup="Backups"),
                "actions.run.subgroup requires group",
            ),
            (
                action_with("undo", subgroup="Backups"),
                "actions.undo.subgroup requires group",
            ),
            (
                _with_global(subgroup="Maintenance"),
                "actions.sweep.subgroup requires group",
            ),
            (
                _with_global(group="Library", subgroup=3),
                "actions.sweep.subgroup must be a string",
            ),
            (
                _with_global(group="Library", subgroup=""),
                "actions.sweep.subgroup is empty",
            ),
            (
                _with_global(group="Library", subgroup="a\nb"),
                "actions.sweep.subgroup holds a line break",
            ),
            (
                _with_global(
                    group="Library",
                    subgroup="a" * (dk_action_button.MAX_GROUP_LABEL + 1),
                ),
                "actions.sweep.subgroup is over",
            ),
        ]
        for actions, snippet in cases:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, _refused(actions))


class OfferWithoutRecordManifestTests(unittest.TestCase):
    """Parsing and validation of `offer_without_record` on item actions."""

    def test_offer_without_record_defaults_false_and_accepts_bools(self) -> None:
        self.assertFalse(_parsed(ACTIONS)["undo"].offer_without_record)
        self.assertFalse(
            _parsed(action_with("undo", offer_without_record=None))[
                "undo"
            ].offer_without_record
        )
        self.assertFalse(
            _parsed(action_with("undo", offer_without_record=False))[
                "undo"
            ].offer_without_record
        )
        self.assertTrue(
            _parsed(action_with("undo", offer_without_record=True))[
                "undo"
            ].offer_without_record
        )

    def test_offer_without_record_refuses_non_bool_and_global_actions(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            (
                action_with("undo", offer_without_record="yes"),
                "actions.undo.offer_without_record must be true or false",
            ),
            (
                action_with("undo", offer_without_record=1),
                "actions.undo.offer_without_record must be true or false",
            ),
            (
                action_with("undo", offer_without_record=[]),
                "actions.undo.offer_without_record must be true or false",
            ),
            (
                _with_global(offer_without_record=True),
                "actions.sweep.offer_without_record is not for a global action",
            ),
            (
                _with_global(offer_without_record=False),
                "actions.sweep.offer_without_record is not for a global action",
            ),
        ]
        for actions, snippet in cases:
            with self.subTest(snippet=snippet, actions=actions):
                self.assertIn(snippet, _refused(actions))


class ActionButtonStatusTests(StateCase):
    """Status JSON emits `pick_file`, `group`, `group_symbol`, and `offer_without_record` only when declared."""

    def setUp(self) -> None:
        super().setUp()
        self.tool = self.home / "tool" / "dock"
        self.tool.mkdir(parents=True)
        write_icons(self.tool)

    def _status(self, document: dict[str, Any]) -> dict[str, Any]:
        path = self.tool / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        manifest = dk_manifest.load_manifest(path)
        state = dk_spool.state_dir(manifest.name, self.home)
        return dict(
            json.loads(json.dumps(dk_status.status_document(manifest, state, 5)))
        )

    def test_omitted_keys_stay_absent_in_status(self) -> None:
        actions = self._status(phase2_document())["actions"]
        for entry in actions:
            self.assertNotIn("pick_file", entry)
            self.assertNotIn("group", entry)
            self.assertNotIn("group_symbol", entry)
            self.assertNotIn("subgroup", entry)
            self.assertNotIn("offer_without_record", entry)

    def test_declared_keys_appear_in_status(self) -> None:
        doc = phase2_document()
        doc["actions"]["choose"] = {**_PICK_ACTION, "offer_without_record": True}
        doc["actions"]["pick-track"] = {
            **_PICK_ACTION,
            "pick_file": {**_PICK_FILE, "in_item": True},
            "group": "More",
            "group_symbol": "ellipsis.circle",
            "subgroup": "Cover",
        }
        doc["actions"]["undo"]["offer_without_record"] = False
        doc["actions"]["sweep"] = {
            **_GLOBAL_ACTION,
            "group": "Library",
            "group_symbol": "books.vertical",
            "subgroup": "Maintenance",
        }
        by_name = {entry["name"]: entry for entry in self._status(doc)["actions"]}
        self.assertEqual(by_name["choose"]["pick_file"], _PICK_FILE)
        self.assertNotIn("in_item", by_name["choose"]["pick_file"])
        self.assertEqual(
            by_name["pick-track"]["pick_file"], {**_PICK_FILE, "in_item": True}
        )
        self.assertEqual(by_name["pick-track"]["group"], "More")
        self.assertEqual(by_name["pick-track"]["group_symbol"], "ellipsis.circle")
        self.assertEqual(by_name["pick-track"]["subgroup"], "Cover")
        self.assertIs(by_name["choose"]["offer_without_record"], True)
        self.assertNotIn("offer_without_record", by_name["undo"])
        self.assertNotIn("group", by_name["choose"])
        self.assertNotIn("subgroup", by_name["choose"])
        self.assertEqual(by_name["sweep"]["group"], "Library")
        self.assertEqual(by_name["sweep"]["group_symbol"], "books.vertical")
        self.assertEqual(by_name["sweep"]["subgroup"], "Maintenance")
        self.assertNotIn("pick_file", by_name["sweep"])
        self.assertNotIn("offer_without_record", by_name["sweep"])


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
