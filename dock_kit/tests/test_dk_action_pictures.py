"""dk_actions: an action's `pictures`, the images shown beside the item's current cover.

Each picture is a caption, the relative paths it may be found at, and the action whose
button sits under it; that action must be offered on the declaring action's rows. Every
manifest document is invented (see ``_dk_phase2_fixtures``): undo declares the pictures,
and sync, offered on undo's rows with no offer rule, is the button under each.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import action_with  # noqa: E402 - puts the kit on the path
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported

#: One picture the fixture's undo action declares.
_FRONT: dict[str, Any] = {
    "label": "Front",
    "files": ["cover.jpg", "Art/front-1.png"],
    "action": "sync",
}
_ENTRY = "actions.undo.pictures[0]"


def _with(
    pictures: object, sync_offered_on: tuple[str, ...] = ("undo",)
) -> dict[str, Any]:
    """The fixture's actions, undo declaring *pictures*, sync offered on *sync_offered_on*."""
    document = action_with("undo", pictures=pictures)
    document["sync"].pop("offer_when")
    document["sync"]["offered_on"] = list(sync_offered_on)
    return document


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


def _one(**change: object) -> dict[str, Any]:
    """The fixture with undo declaring one picture, _FRONT with *change* applied."""
    return _with([{**_FRONT, **change}])


class PicturesKeptTests(unittest.TestCase):
    """A valid `pictures` list is kept in order; left out or null, there are none."""

    def test_pictures_are_kept_in_order(self) -> None:
        back = {"label": "Back", "files": ["back.jpg"], "action": "sync"}
        undo = _parsed(_with([_FRONT, back]))["undo"]
        self.assertEqual(
            undo.pictures,
            (
                dk_view_spec.PictureSpec(
                    "Front", ("cover.jpg", "Art/front-1.png"), "sync"
                ),
                dk_view_spec.PictureSpec("Back", ("back.jpg",), "sync"),
            ),
        )

    def test_left_out_or_null_is_none(self) -> None:
        self.assertEqual(_parsed(_with(None))["undo"].pictures, ())
        document = _with(None)
        del document["undo"]["pictures"]
        self.assertEqual(_parsed(document)["undo"].pictures, ())

    def test_the_largest_lists_are_kept(self) -> None:
        files = [f"f{index}.jpg" for index in range(8)]
        label = "a" * 40
        undo = _parsed(_with([{**_FRONT, "files": files, "label": label}] * 6))["undo"]
        self.assertEqual(len(undo.pictures), 6)
        self.assertEqual(undo.pictures[0].files, tuple(files))
        self.assertEqual(undo.pictures[0].label, label)

    def test_the_longest_path_is_kept(self) -> None:
        longest = "/".join(["a" * 127, "b" * 128])
        undo = _parsed(_one(files=[longest]))["undo"]
        self.assertEqual(undo.pictures[0].files, (longest,))


class PictureShapeTests(unittest.TestCase):
    """The list, each entry's keys, its label and its files."""

    def test_bad_lists_are_refused(self) -> None:
        shape = "actions.undo.pictures must be a list of 1 to 6"
        cases: list[tuple[object, str]] = [
            ({}, shape),
            ([], shape),
            ([_FRONT] * 7, shape),
            (["x"], f"{_ENTRY} must be a JSON object"),
            ([{"label": "a", "files": ["a"]}], f"{_ENTRY} is missing key(s): action"),
            ([{**_FRONT, "size": 1}], f"{_ENTRY} has unknown key(s): size"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_with(value)))

    def test_bad_labels_are_refused(self) -> None:
        cases: list[tuple[object, str]] = [
            (3, f"{_ENTRY}.label must be a string"),
            ("", f"{_ENTRY}.label is empty"),
            ("a\nb", f"{_ENTRY}.label holds a line break"),
            ("a" * 41, f"{_ENTRY}.label is over 40 characters"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_one(label=value)))

    def test_bad_file_lists_are_refused(self) -> None:
        shape = f"{_ENTRY}.files must be a list of 1 to 8 paths"
        cases: list[tuple[object, str]] = [
            ("cover.jpg", shape),
            ([], shape),
            (["a.jpg"] * 9, shape),
            ([3], f"{_ENTRY}.files[0] must be a string"),
            (["a.jpg", ""], f"{_ENTRY}.files[1] is empty"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_one(files=value)))

    def test_paths_that_are_not_plain_and_relative_are_refused(self) -> None:
        not_relative = f"{_ENTRY}.files[0] must be a relative path"
        for path in (
            "/cover.jpg",
            "Art//cover.jpg",
            "Art/",
            "./cover.jpg",
            "Art/../cover.jpg",
            "..",
            ".",
            "my cover.jpg",
            "Art\\cover.jpg",
            "cover.jpg\x00",
            "caf\N{LATIN SMALL LETTER E WITH ACUTE}.jpg",
            "~/cover.jpg",
        ):
            with self.subTest(path=path):
                self.assertIn(not_relative, _refused(_one(files=[path])))

    def test_a_path_over_the_cap_is_refused(self) -> None:
        self.assertIn(
            f"{_ENTRY}.files[0] is over 256 characters",
            _refused(_one(files=["a" * 257])),
        )


class PictureActionTests(unittest.TestCase):
    """A picture's action is declared, not run or the declaring one, and offered there."""

    def test_bad_actions_are_refused(self) -> None:
        cases: list[tuple[object, str]] = [
            (3, f"{_ENTRY}.action must be a string"),
            ("", f"{_ENTRY}.action is empty"),
            ("nope", f"{_ENTRY}.action names no action: nope"),
            ("run", f"{_ENTRY}.action may not name run"),
            ("undo", f"{_ENTRY}.action may not name the action that declares it"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_one(action=value)))

    def test_an_action_not_offered_on_the_declaring_rows_is_refused(self) -> None:
        self.assertIn(
            f"{_ENTRY}.action names sync, which is not offered on undo",
            _refused(_with([_FRONT], sync_offered_on=("run",))),
        )

    def test_an_offered_on_row_with_no_picture_of_the_action_is_refused(self) -> None:
        # A pictured action is drawn only under its picture, so a row of an action that
        # declares no picture of it would offer a button the pane never shows.
        self.assertIn(
            "actions.sync.offered_on names run, which declares no picture of sync",
            _refused(_with([_FRONT], sync_offered_on=("run", "undo"))),
        )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
