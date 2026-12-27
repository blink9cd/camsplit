"""Shared declarations for the tool-settings suites: one invented setting of each kind.

Importing this module puts the kit's ``src/`` on ``sys.path`` (through ``_dk_fixtures``).
"""

from __future__ import annotations

import copy
from typing import Any

from _dk_fixtures import SAMPLE, sample_document
from _dk_phase2_fixtures import ACTIONS, phase2_document

#: One valid declaration per kind, invented.
SWITCH: dict[str, Any] = {
    "key": "link",
    "label": "Link the clips",
    "group": "Output",
    "kind": "switch",
    "args": {"flag": "--link"},
}
CHOICE: dict[str, Any] = {
    "key": "scene",
    "label": "Scene cuts",
    "group": "Split",
    "kind": "choice",
    "choices": ["auto", "on", "off"],
    "args": {"map": {"auto": [], "on": ["--scene"], "off": ["--no-scene", "x.y"]}},
}
NUMBER: dict[str, Any] = {
    "key": "crf",
    "label": "Quality",
    "group": "Encode",
    "kind": "number",
    "min": 0,
    "max": 51,
    "integer": True,
    "default_hint": "23",
    "args": {"option": "--crf"},
}
FOLDER: dict[str, Any] = {
    "key": "work",
    "label": "Work folder",
    "group": "Output",
    "kind": "folder",
    "required": True,
    "args": {"option": "--work"},
}
FILE: dict[str, Any] = {
    "key": "cookies",
    "label": "Cookies file",
    "group": "Output",
    "kind": "file",
    "args": {"option": "--cookies"},
}
TEXT: dict[str, Any] = {
    "key": "prefix",
    "label": "Clip prefix",
    "group": "Split",
    "kind": "text",
    "pattern": "[a-z]+",
    "args": {"option": "--prefix"},
}
ALL: tuple[dict[str, Any], ...] = (SWITCH, CHOICE, NUMBER, FOLDER, TEXT)
#: The sample's command with the settings placeholder after the item.
COMMAND: list[str] = [*SAMPLE["command"], "{settings}"]


def settings_document(*settings: dict[str, Any], **changes: object) -> dict[str, Any]:
    """The sample with *settings* declared and `{settings}` in its run command."""
    return sample_document(
        command=COMMAND, settings=copy.deepcopy(list(settings)), **changes
    )


def settings_phase2(*settings: dict[str, Any], **changes: object) -> dict[str, Any]:
    """A Phase 2 manifest declaring *settings*, its run command ending in `{settings}`."""
    actions = copy.deepcopy(ACTIONS)
    actions["run"]["command"] = [*actions["run"]["command"], "{settings}"]
    return phase2_document(
        actions=actions, settings=copy.deepcopy(list(settings)), **changes
    )


def changed(base: dict[str, Any], **changes: object) -> dict[str, Any]:
    """A deep copy of the declaration *base* with *changes* applied."""
    declaration = copy.deepcopy(base)
    declaration.update(changes)
    return declaration


def without(base: dict[str, Any], key: str) -> dict[str, Any]:
    """A deep copy of the declaration *base* without *key*."""
    declaration = copy.deepcopy(base)
    del declaration[key]
    return declaration
