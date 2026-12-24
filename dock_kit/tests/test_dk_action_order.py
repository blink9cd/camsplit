"""dk_actions: `run` comes first, and `null` counts as absent for every optional key.

Every manifest document is invented (see ``_dk_phase2_fixtures``); `parse_actions` reads
only the document, and the manifests loaded whole are written into a temporary folder.
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import SAMPLE, ManifestCase  # noqa: E402
from _dk_phase2_fixtures import ACTIONS, action_with, phase2_document  # noqa: E402
import dk_actions  # noqa: E402 - on sys.path once _dk_fixtures is imported


def bare_parse() -> dict[str, dk_actions.Action]:
    """The example's actions as written, each optional key it holds given."""
    return dict(dk_actions.parse_actions({"actions": copy.deepcopy(ACTIONS)}))


class RunFirstTests(unittest.TestCase):
    """The app's buttons follow the mapping's order: `run`, then the JSON's order."""

    def test_run_comes_first_wherever_it_is_written(self) -> None:
        table = {
            "sync": copy.deepcopy(ACTIONS["sync"]),
            "run": copy.deepcopy(ACTIONS["run"]),
            "undo": copy.deepcopy(ACTIONS["undo"]),
        }
        actions = dk_actions.parse_actions({"actions": table})
        self.assertEqual(list(actions), ["run", "sync", "undo"])


class NullIsAbsentTests(ManifestCase):
    """A `null` optional key reads exactly as the key left out."""

    def test_null_undo_beside_actions_is_no_clash(self) -> None:
        manifest = self.load(phase2_document(undo=None, app=None))
        self.assertEqual(list(manifest.actions), ["run", "undo", "sync"])

    def test_a_given_undo_beside_actions_still_clashes(self) -> None:
        message = self.refused(phase2_document(undo=SAMPLE["undo"], app=None))
        self.assertIn("both actions and undo", message)

    def test_null_actions_reads_the_phase_one_keys(self) -> None:
        manifest = self.load({**copy.deepcopy(SAMPLE), "actions": None})
        self.assertEqual(manifest.command, tuple(SAMPLE["command"]))

    def test_null_stop_keys_take_their_defaults(self) -> None:
        table = action_with("run", stop={"signal": None, "grace_seconds": None})
        run = dk_actions.parse_actions({"actions": table})[dk_actions.RUN]
        self.assertEqual(run.stop, dk_actions.StopSpec())

    def test_each_null_optional_action_key(self) -> None:
        for name, key in (
            ("run", "progress"),
            ("run", "stop"),
            ("undo", "confirm"),
            ("undo", "symbol"),
            ("sync", "offer_when"),
        ):
            with self.subTest(key=key):
                left_out = copy.deepcopy(ACTIONS)
                del left_out[name][key]
                nulled = action_with(name, **{key: None})
                expected = dk_actions.parse_actions({"actions": left_out})[name]
                actual = dk_actions.parse_actions({"actions": nulled})[name]
                self.assertEqual(actual, expected)
                self.assertIsNotNone(getattr(bare_parse()[name], key))

    def test_each_null_new_action_key(self) -> None:
        given: dict[str, dict[str, object]] = {
            "offered_on": {"offered_on": ["run", "undo"]},
            "pictures": {
                "pictures": [{"label": "Front", "files": ["a.jpg"], "action": "sync"}]
            },
        }
        for key, change in given.items():
            with self.subTest(key=key):
                table = action_with("undo", **change)
                table["sync"].pop("offer_when")
                table["sync"]["offered_on"] = ["undo"]
                parsed = dk_actions.parse_actions({"actions": table})["undo"]
                table["undo"][key] = None
                nulled = dk_actions.parse_actions({"actions": table})["undo"]
                del table["undo"][key]
                left_out = dk_actions.parse_actions({"actions": table})["undo"]
                self.assertEqual(nulled, left_out)
                self.assertNotEqual(getattr(parsed, key), getattr(left_out, key))

    def test_null_because_is_none_given(self) -> None:
        rule = {"field": "unsynced", "above": 0}
        because = [{"field": "errors", "above": 0, "reason": "Fix the errors first"}]
        sync = dk_actions.parse_actions(
            {"actions": action_with("sync", offer_when={**rule, "because": because})}
        )["sync"]
        nulled = dk_actions.parse_actions(
            {"actions": action_with("sync", offer_when={**rule, "because": None})}
        )["sync"]
        left_out = dk_actions.parse_actions(
            {"actions": action_with("sync", offer_when=rule)}
        )["sync"]
        self.assertEqual(nulled, left_out)
        self.assertEqual(nulled.offer_because, ())
        self.assertNotEqual(sync.offer_because, ())


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
