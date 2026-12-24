"""dk_actions: an action's `symbol` and its offer rule's `reason`, the pane's button row.

The window draws every action's button in a fixed row, each with an SF Symbol, and grays one
whose offer rule fails, saying why on hover. Both keys are optional; every manifest
document is invented (see ``_dk_phase2_fixtures``).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import ACTIONS, action_with  # noqa: E402 - puts the kit on the path
import dk_action_button  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported

#: The sync action's offer rule from the fixture, with a reason.
_REASON = "No track got lyrics in this run"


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


def _offer(reason: object) -> dict[str, Any]:
    """The fixture's actions, sync's offer rule given *reason*."""
    return action_with(
        "sync", offer_when={"field": "unsynced", "above": 0, "reason": reason}
    )


class SymbolTests(unittest.TestCase):
    """`symbol` is an SF Symbol name: short, lowercase letters, digits and dots."""

    def test_a_symbol_is_kept(self) -> None:
        undo = _parsed(action_with("undo", symbol="arrow.uturn.backward"))["undo"]
        self.assertEqual(undo.symbol, "arrow.uturn.backward")

    def test_a_symbol_left_out_or_null_is_none(self) -> None:
        bare = {name: dict(entry) for name, entry in ACTIONS.items()}
        bare["undo"].pop("symbol", None)
        self.assertIsNone(_parsed(bare)["undo"].symbol)
        self.assertIsNone(_parsed(action_with("undo", symbol=None))["undo"].symbol)

    def test_a_symbol_starting_with_a_digit_is_kept(self) -> None:
        undo = _parsed(action_with("undo", symbol="0.circle"))["undo"]
        self.assertEqual(undo.symbol, "0.circle")

    def test_the_longest_symbol_is_kept(self) -> None:
        longest = "a" * dk_action_button.MAX_SYMBOL
        self.assertEqual(
            _parsed(action_with("run", symbol=longest))["run"].symbol, longest
        )

    def test_bad_symbols_are_refused(self) -> None:
        cases: list[tuple[object, str]] = [
            (3, "actions.undo.symbol must be a string"),
            ("", "actions.undo.symbol is empty"),
            ("a" * (dk_action_button.MAX_SYMBOL + 1), "actions.undo.symbol is over"),
            ("Arrow", "actions.undo.symbol may hold only"),
            ("arrow uturn", "actions.undo.symbol may hold only"),
            ("arrow-uturn", "actions.undo.symbol may hold only"),
            ("../x", "actions.undo.symbol may hold only"),
            (".", "actions.undo.symbol must start with a letter or digit"),
            ("..", "actions.undo.symbol must start with a letter or digit"),
            (".circle", "actions.undo.symbol must start with a letter or digit"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(action_with("undo", symbol=value)))


class OfferReasonTests(unittest.TestCase):
    """`offer_when.reason` is the hover text of a grayed button whose rule fails."""

    def test_a_reason_is_kept_beside_the_rule(self) -> None:
        sync = _parsed(_offer(_REASON))["sync"]
        self.assertEqual(sync.offer_when, ("unsynced", 0))
        self.assertEqual(sync.offer_reason, _REASON)

    def test_a_reason_left_out_or_null_is_none(self) -> None:
        self.assertIsNone(_parsed(_offer(None))["sync"].offer_reason)
        rule_only = action_with("sync", offer_when={"field": "unsynced", "above": 0})
        self.assertIsNone(_parsed(rule_only)["sync"].offer_reason)
        self.assertIsNone(
            _parsed(action_with("sync", offer_when=None))["sync"].offer_reason
        )

    def test_bad_reasons_are_refused(self) -> None:
        cases: list[tuple[object, str]] = [
            (3, "actions.sync.offer_when.reason must be a string"),
            ("", "actions.sync.offer_when.reason is empty"),
            ("a\nb", "actions.sync.offer_when.reason holds a line break"),
            ("a" * 201, "actions.sync.offer_when.reason is over 200 characters"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_offer(value)))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
