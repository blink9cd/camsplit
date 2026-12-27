"""dk_actions: `offered_on`, the rows an action is offered on, and `offer_when.because`.

`offered_on` lists the actions on whose finished rows a button is offered (`run` alone when
left out), so its offer rule, and each `because` entry, must name a field of the summary of
every action it lists. `because` gives a grayed button a reason of its own for each cause.
Every manifest document is invented (see ``_dk_phase2_fixtures``).
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import ACTIONS, action_with  # noqa: E402 - puts the kit on the path
import dk_action_offers  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported

#: A `because` entry naming a group of run's summary.
_ERRORS_FIRST = {"field": "errors", "above": 0, "reason": "Fix the errors first"}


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


def _many_actions(count: int) -> dict[str, Any]:
    """ACTIONS plus copies of undo named `u0`, `u1`, ..., *count* actions in all."""
    document = copy.deepcopy(ACTIONS)
    for index in range(count - len(ACTIONS)):
        document[f"u{index}"] = copy.deepcopy(ACTIONS["undo"])
    return document


def _because(because: object, **offer: object) -> dict[str, Any]:
    """The fixture's actions, sync's offer rule holding *because* and *offer* changes."""
    rule: dict[str, object] = {"field": "unsynced", "above": 0, "because": because}
    rule.update(offer)
    return action_with("sync", offer_when=rule)


class OfferedOnTests(unittest.TestCase):
    """`offered_on` is 1 to 32 declared action names, none twice."""

    def test_offered_on_is_kept_in_order(self) -> None:
        undo = _parsed(action_with("undo", offered_on=["sync", "run"]))["undo"]
        self.assertEqual(undo.offered_on, ("sync", "run"))

    def test_left_out_or_null_is_run_alone(self) -> None:
        self.assertEqual(_parsed(copy.deepcopy(ACTIONS))["undo"].offered_on, ("run",))
        nulled = _parsed(action_with("undo", offered_on=None))["undo"]
        self.assertEqual(nulled.offered_on, ("run",))

    def test_an_action_may_be_offered_on_its_own_rows(self) -> None:
        undo = _parsed(action_with("undo", offered_on=["undo"]))["undo"]
        self.assertEqual(undo.offered_on, ("undo",))

    def test_the_longest_list_is_kept(self) -> None:
        document = _many_actions(dk_action_offers.MAX_OFFERED_ON)
        document["undo"]["offered_on"] = list(document)
        self.assertEqual(len(_parsed(document)["undo"].offered_on), 32)

    def test_bad_lists_are_refused(self) -> None:
        shape = "actions.undo.offered_on must be a list of 1 to 32 action names"
        cases: list[tuple[object, str]] = [
            ("run", shape),
            ({"run": 1}, shape),
            ([], shape),
            (["run"] * 33, shape),
            ([3], "actions.undo.offered_on[0] must be a string"),
            (["run", ""], "actions.undo.offered_on[1] is empty"),
            (["nope"], "actions.undo.offered_on[0] names no action: nope"),
            (["run", "sync", "run"], "actions.undo.offered_on[2] repeats run"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(action_with("undo", offered_on=value)))

    def test_star_expands_to_all_item_actions_in_manifest_order(self) -> None:
        document = action_with("undo", offered_on="*")
        document["sweep"] = {
            "scope": "global",
            "label": "Sweep",
            "command": ["/bin/tool", "sweep"],
            "timeout_seconds": 30,
            "summary": {
                "pattern": "^ok (?P<n>\\d+)",
                "template": "{n} ok",
                "sums": {},
            },
        }
        parsed = _parsed(document)
        self.assertEqual(parsed["undo"].offered_on, ("run", "undo", "sync"))

    def test_star_respects_manifest_order_with_run_first(self) -> None:
        document: dict[str, Any] = {
            "sync": copy.deepcopy(ACTIONS["sync"]),
            "undo": {**copy.deepcopy(ACTIONS["undo"]), "offered_on": "*"},
            "run": copy.deepcopy(ACTIONS["run"]),
        }
        parsed = _parsed(document)
        self.assertEqual(parsed["undo"].offered_on, ("run", "sync", "undo"))

    def test_star_checks_offer_when_fields_across_all_item_actions(self) -> None:
        document = action_with("sync", offered_on="*")
        self.assertIn(
            "actions.sync.offer_when.field names neither a group nor a sum of "
            "undo's summary: unsynced",
            _refused(document),
        )

    def test_star_refused_on_run(self) -> None:
        self.assertIn(
            "actions.run.offered_on",
            _refused(action_with("run", offered_on="*")),
        )

    def test_star_refused_on_global_action(self) -> None:
        document = copy.deepcopy(ACTIONS)
        document["sweep"] = {
            "scope": "global",
            "label": "Sweep",
            "command": ["/bin/tool", "sweep"],
            "timeout_seconds": 30,
            "summary": {
                "pattern": "^ok (?P<n>\\d+)",
                "template": "{n} ok",
                "sums": {},
            },
            "offered_on": "*",
        }
        self.assertIn(
            "actions.sweep.offered_on is not for a global action",
            _refused(document),
        )

    def test_star_inside_list_is_refused(self) -> None:
        self.assertIn(
            "actions.undo.offered_on[0] names no action: *",
            _refused(action_with("undo", offered_on=["*"])),
        )


class OfferFieldAcrossActionsTests(unittest.TestCase):
    """An offer's field is a group or sum of every listed action's summary."""

    def test_a_field_of_the_listed_action_is_kept(self) -> None:
        document = action_with(
            "sync", offered_on=["undo"], offer_when={"field": "undone", "above": 0}
        )
        self.assertEqual(_parsed(document)["sync"].offer_when, ("undone", 0))

    def test_a_field_of_run_alone_is_refused_on_another_action(self) -> None:
        document = action_with("sync", offered_on=["run", "undo"])
        self.assertIn(
            "actions.sync.offer_when.field names neither a group nor a sum of "
            "undo's summary: unsynced",
            _refused(document),
        )

    def test_without_offered_on_the_field_is_run_s(self) -> None:
        document = action_with("sync", offer_when={"field": "undone", "above": 0})
        self.assertIn(
            "actions.sync.offer_when.field names neither a group nor a sum of "
            "run's summary: undone",
            _refused(document),
        )

    def test_run_s_own_rule_reads_run_s_summary(self) -> None:
        document = action_with("run", offer_when={"field": "got", "above": 0})
        self.assertEqual(_parsed(document)["run"].offer_when, ("got", 0))

    def test_a_field_may_be_named_alike_in_every_listed_summary(self) -> None:
        document = action_with("sync", offered_on=["run", "undo"])
        document["undo"]["summary"]["pattern"] = "^undone (?P<unsynced>\\d+)"
        document["undo"]["summary"]["template"] = "{unsynced} undone"
        self.assertEqual(_parsed(document)["sync"].offered_on, ("run", "undo"))


class BecauseTests(unittest.TestCase):
    """`offer_when.because` is 1 to 8 causes of the offer's own shape, each with a reason."""

    def test_because_is_kept_in_order(self) -> None:
        second = {"field": "look", "above": 2, "reason": "Look at them first"}
        sync = _parsed(_because([_ERRORS_FIRST, second]))["sync"]
        self.assertEqual(
            sync.offer_because,
            (
                dk_action_offers.OfferBecause("errors", 0, "Fix the errors first"),
                dk_action_offers.OfferBecause("look", 2, "Look at them first"),
            ),
        )
        self.assertEqual(sync.offer_when, ("unsynced", 0))

    def test_left_out_or_null_is_empty(self) -> None:
        self.assertEqual(_parsed(copy.deepcopy(ACTIONS))["sync"].offer_because, ())
        self.assertEqual(_parsed(_because(None))["sync"].offer_because, ())

    def test_the_longest_list_is_kept(self) -> None:
        sync = _parsed(_because([_ERRORS_FIRST] * 8))["sync"]
        self.assertEqual(len(sync.offer_because), 8)

    def test_bad_lists_are_refused(self) -> None:
        shape = "actions.sync.offer_when.because must be a list of 1 to 8 causes"
        entry = "actions.sync.offer_when.because[0]"
        cases: list[tuple[object, str]] = [
            ({}, shape),
            ([], shape),
            ([_ERRORS_FIRST] * 9, shape),
            (["x"], f"{entry} must be a JSON object"),
            ([{"field": "errors", "above": 0}], f"{entry} is missing key(s): reason"),
            ([{**_ERRORS_FIRST, "tone": "look"}], f"{entry} has unknown key(s): tone"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_because(value)))

    def test_bad_entries_are_refused(self) -> None:
        entry = "actions.sync.offer_when.because[0]"
        cases: list[tuple[dict[str, object], str]] = [
            ({"field": 3}, f"{entry}.field must be a string"),
            ({"field": ""}, f"{entry}.field is empty"),
            ({"above": -1}, f"{entry}.above must be a whole number, zero or more"),
            ({"above": 1.5}, f"{entry}.above must be a whole number"),
            ({"above": True}, f"{entry}.above must be a whole number"),
            ({"reason": 3}, f"{entry}.reason must be a string"),
            ({"reason": ""}, f"{entry}.reason is empty"),
            ({"reason": "a\nb"}, f"{entry}.reason holds a line break"),
            ({"reason": "a" * 201}, f"{entry}.reason is over 200 characters"),
        ]
        for change, message in cases:
            with self.subTest(change=change):
                self.assertIn(
                    message, _refused(_because([{**_ERRORS_FIRST, **change}]))
                )

    def test_a_field_outside_run_s_summary_is_refused(self) -> None:
        stray = {**_ERRORS_FIRST, "field": "timed"}
        self.assertIn(
            "actions.sync.offer_when.because[0].field names neither a group nor a sum "
            "of run's summary: timed",
            _refused(_because([stray])),
        )

    def test_a_field_outside_a_listed_summary_is_refused(self) -> None:
        document = _because([_ERRORS_FIRST], field="undone")
        document["undo"]["summary"]["pattern"] = "^undone (?P<undone>\\d+)"
        document["sync"]["offered_on"] = ["undo"]
        self.assertIn(
            "actions.sync.offer_when.because[0].field names neither a group nor a sum "
            "of undo's summary: errors",
            _refused(document),
        )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
