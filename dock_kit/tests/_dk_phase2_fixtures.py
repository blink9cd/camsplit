"""Shared fixtures for the named-action and view-section suites: a Phase 2 manifest document.

The document is a command-line tool's, used only as test data: the kit itself names no
tool. Its `actions` hold a run, an undo with a confirmation and a symbol, and a sync on its
own interpreter role whose offer rule gives a reason; its `app`, `record` and `tracks`
sections are the ones the window reads. The icon files `app` names are written by
`write_icons` into the manifest's folder.

Importing this module puts the kit's ``src/`` on ``sys.path`` through ``_dk_fixtures``.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from _dk_fixtures import SAMPLE

#: The run action's progress line, as the tool prints it once per finished track.
PROGRESS_PATTERN = "^track (?P<done>\\d+) of (?P<total>\\d+)$"

ACTIONS: dict[str, Any] = {
    "run": {
        "label": "Find lyrics",
        "command": [*SAMPLE["command"], "--progress-lines"],
        "timeout_seconds": 3600,
        "summary": copy.deepcopy(SAMPLE["summary"]),
        "progress": {
            "pattern": PROGRESS_PATTERN,
            "template": "track {done} of {total}",
        },
        "stop": {"signal": "SIGINT", "grace_seconds": 360},
    },
    "undo": {
        "label": "Undo",
        "command": list(SAMPLE["undo"]),
        "timeout_seconds": 600,
        "summary": {
            "pattern": "^undone (?P<undone>\\d+)",
            "sums": {},
            "template": "{undone} undone",
        },
        "confirm": "Undo the newest run on {item_name}? It puts back {{every}} file.",
        "symbol": "arrow.uturn.backward",
    },
    "sync": {
        "label": "Sync timing",
        "command": ["{python:sync}", "../lyricstool.py", "sync", "--album", "{item}"],
        "timeout_seconds": 7200,
        "summary": {
            "pattern": "^timed (?P<timed>\\d+)",
            "sums": {},
            "template": "{timed} timed",
        },
        "offer_when": {
            "field": "unsynced",
            "above": 0,
            "reason": "No track got lyrics in this run",
        },
    },
}

APP: dict[str, Any] = {
    "display_name": "Lyricstool",
    "icon": "./icon/app-icon.svg",
    "small_icon": "./icon/app-icon-small.svg",
    "menu_icon": "./icon/menu-icon.svg",
    "help_line": "Drop an album folder on the Dock icon.",
}

RECORD: dict[str, Any] = {
    "pattern": "^backup: (?P<dir>\\.lyricstool/[^/\\s]+)/",
    "file": "manifest.json",
}

TRACKS: dict[str, Any] = {
    "schema": {"field": "schema", "equals": 1},
    "list": "tracks",
    "name": "path",
    "outcome": "after.status",
    "unreached": "after",
    "details": [["Source", "after.source"], ["Kind", "after.kind"]],
    "look_if_nonempty": ["after.check.flags"],
    "outcomes": {"written": "done", "unchanged": "quiet", "error": "look"},
}


def actions_document(**changes: object) -> dict[str, Any]:
    """A deep copy of ACTIONS with top-level action *changes* applied."""
    document = copy.deepcopy(ACTIONS)
    document.update(changes)
    return document


def action_with(name: str, **changes: object) -> dict[str, Any]:
    """A deep copy of ACTIONS whose action *name* has *changes* applied."""
    document = copy.deepcopy(ACTIONS)
    document[name].update(changes)
    return document


def phase2_document(**changes: object) -> dict[str, Any]:
    """A whole Phase 2 manifest, with top-level *changes* applied."""
    document: dict[str, Any] = {
        "name": SAMPLE["name"],
        "action_title": SAMPLE["action_title"],
        "accepts": copy.deepcopy(SAMPLE["accepts"]),
        "actions": copy.deepcopy(ACTIONS),
        "app": copy.deepcopy(APP),
        "record": copy.deepcopy(RECORD),
        "tracks": copy.deepcopy(TRACKS),
    }
    document.update(changes)
    return document


def write_icons(tool_dir: Path) -> None:
    """Write the three icon files APP names into *tool_dir*."""
    for key in ("icon", "small_icon", "menu_icon"):
        path = tool_dir / APP[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<svg/>", encoding="utf-8", newline="\n")
