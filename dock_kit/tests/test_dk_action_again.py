"""dk_actions: the run action's `again_label`, the button that runs a finished item again.

Only `run` may give one, and the status document lists it only when it is given, so an app
that declares none keeps its shape. Every manifest document is invented (see
``_dk_phase2_fixtures``).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import action_with  # noqa: E402 - puts the kit on the path
import _dk_seams  # noqa: E402, F401 - puts what dk_status imports on the path
import dk_action_button  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_status  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported


def _parsed(actions: dict[str, Any]) -> dict[str, dk_actions.Action]:
    """*actions* parsed as a manifest's `actions`."""
    return dict(dk_actions.parse_actions({"actions": actions}))


class AgainLabelTests(unittest.TestCase):
    """`again_label` is one short line, on `run` alone."""

    def _refused(self, name: str, value: object) -> str:
        """The message the fixture's actions are refused with, *name* given *value*."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            _parsed(action_with(name, again_label=value))
        return str(caught.exception)

    def test_the_longest_label_is_kept(self) -> None:
        longest = "a" * dk_action_button.MAX_AGAIN_LABEL
        run = _parsed(action_with("run", again_label=longest))["run"]
        self.assertEqual(run.again_label, longest)

    def test_a_label_left_out_or_null_is_none(self) -> None:
        for name in ("run", "undo"):
            with self.subTest(name=name):
                actions = _parsed(action_with(name, again_label=None))
                self.assertIsNone(actions[name].again_label)
        self.assertIsNone(_parsed(action_with("run"))["run"].again_label)

    def test_a_label_on_another_action_is_refused(self) -> None:
        self.assertEqual(
            self._refused("undo", "Undo again"),
            "actions.undo.again_label is for the run action alone",
        )

    def test_a_label_that_is_not_one_short_line_is_refused(self) -> None:
        over = "a" * (dk_action_button.MAX_AGAIN_LABEL + 1)
        for value in (over, "", "Run\nagain", 3):
            with self.subTest(value=value):
                self.assertIn("actions.run.again_label", self._refused("run", value))

    def test_the_status_lists_a_label_only_when_given(self) -> None:
        given = _parsed(action_with("run", again_label="Run again"))["run"]
        self.assertEqual(dk_status._action(given)["again_label"], "Run again")
        bare = _parsed(action_with("run"))["run"]
        self.assertNotIn("again_label", dk_status._action(bare))


if __name__ == "__main__":
    unittest.main()
