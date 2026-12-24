"""Shared check: a status document the kit prints has the shape of the Dock app's fixtures.

The app's decoding tests read hand-built status documents in
``app/Tests/DockCoreTests/Fixtures``. A suite that prints a document compares it with one
of them here: the same keys at every level the app reads, and the same JSON kind for every
value both hold, so a key cannot drift between the two languages unseen.

Entry point assumptions: imported by the suites in this folder; it reads only the fixture
files beside the app's tests.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

_FIXTURES = (
    Path(__file__).resolve().parent.parent
    / "app"
    / "Tests"
    / "DockCoreTests"
    / "Fixtures"
)


def json_kind(value: object) -> str:
    """The JSON kind of *value*: object, array, string, number, boolean or null."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def app_fixture(name: str) -> dict[str, Any]:
    """One of the app's fixture status documents."""
    return dict(json.loads((_FIXTURES / name).read_text(encoding="utf-8")))


def fixture_action(name: str, fixture: dict[str, Any]) -> dict[str, Any]:
    """The action called *name* in the fixture document *fixture*."""
    (action,) = (each for each in fixture["actions"] if each["name"] == name)
    return dict(action)


def assert_same_shape(
    case: unittest.TestCase, ours: dict[str, Any], theirs: dict[str, Any]
) -> None:
    """The same keys as *theirs*, and the same kind wherever neither is null."""
    case.assertEqual(sorted(ours), sorted(theirs))
    for key, value in ours.items():
        if value is not None and theirs[key] is not None:
            with case.subTest(key=key):
                case.assertEqual(json_kind(value), json_kind(theirs[key]))


def _each_against_first(
    case: unittest.TestCase, ours: list[Any], theirs: list[Any]
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each of *ours* paired with the first of *theirs*, which must hold one if ours does."""
    case.assertTrue(theirs or not ours, "the fixture holds no entry to compare with")
    return [(each, theirs[0]) for each in ours]


def assert_same_action_shape(
    case: unittest.TestCase, ours: dict[str, Any], theirs: dict[str, Any]
) -> None:
    """*ours*, a printed action, has the shape of *theirs*, the fixture's action.

    The comparison goes inside the offer rule, each of its causes and each picture, where
    both hold them, each entry against the fixture's first.
    """
    assert_same_shape(case, ours, theirs)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    offer, their_offer = ours["offer_when"], theirs["offer_when"]
    if offer is not None and their_offer is not None:
        pairs.append((offer, their_offer))
        pairs += _each_against_first(case, offer["because"], their_offer["because"])
    pairs += _each_against_first(case, ours["pictures"] or [], theirs["pictures"] or [])
    for printed, fixture in pairs:
        assert_same_shape(case, printed, fixture)
