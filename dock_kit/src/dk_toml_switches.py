"""A manifest's declared TOML boolean switches: native toggles in the Dock app's Settings.

A manifest may hold a top-level `toml_switches` list, each entry one boolean key in a
TOML file under `~/`: its unique `id`, the Settings label (`label`), Settings `group`
heading, one-line `help` text, `target` path under `~/` (no `..` traversal, no absolute
path outside `~/`), dotted TOML `section` header, bare TOML `key`, and boolean `default`.

The declarations are baked into the signed ``dock-app.json`` so the app knows which
targets and keys it is allowed to read and write.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    json_object,
    one_line,
    relative_path,
)

#: The most TOML switches one manifest declares.
MAX_TOML_SWITCHES: Final = 32
#: The longest switch label or group heading, matching settings and secrets labels.
MAX_LABEL: Final = 80
#: The longest dotted TOML section path.
MAX_SECTION: Final = 120
#: The required prefix for every switch target path.
HOME_PREFIX: Final = "~/"
#: A switch's id: lowercase identifier, matching setting and secret ids.
_ID_RULE: Final = "[a-z][a-z0-9_]{0,39}"
_ID: Final = re.compile(_ID_RULE)
#: A bare TOML key name.
_TOML_KEY_RULE: Final = "[A-Za-z0-9_-]{1,64}"
_TOML_KEY: Final = re.compile(_TOML_KEY_RULE)
#: One segment of a dotted TOML section header.
_TOML_SECTION_PART: Final = re.compile(r"[A-Za-z0-9_-]{1,40}")
_REQUIRED_KEYS: Final = frozenset(
    {"id", "label", "group", "help", "target", "section", "key", "default"}
)


@dataclass(frozen=True)
class TomlSwitchSpec:
    """One declared TOML boolean switch, validated."""

    id: str
    label: str
    group: str
    help: str
    target: str
    section: str
    key: str
    default: bool


# fuzz-target
def parse_toml_switches(
    value: object, label: str = "toml_switches"
) -> tuple[TomlSwitchSpec, ...]:
    """*value*, a manifest's `toml_switches` list, as TomlSwitchSpecs in declaration order.

    Raises ManifestError naming the entry (``toml_switches[<i>]``) and the rule it breaks.
    """
    specs: list[TomlSwitchSpec] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for entry, entry_label in bounded_list(
        value, MAX_TOML_SWITCHES, label, "toml_switches"
    ):
        spec = _switch(entry, entry_label)
        if any(spec.id == seen.id for seen in specs):
            raise ManifestError(f"{entry_label}.id repeats {spec.id!r}")
        triple = (spec.target, spec.section, spec.key)
        if triple in seen_keys:
            raise ManifestError(
                f"{entry_label} repeats {spec.section}.{spec.key} in {spec.target!r}"
            )
        seen_keys.add(triple)
        specs.append(spec)
    return tuple(specs)


def _switch(value: object, label: str) -> TomlSwitchSpec:
    """*value* as one TomlSwitchSpec."""
    fields = json_object(value, label)
    check_keys(fields, _REQUIRED_KEYS, frozenset(), label)
    return TomlSwitchSpec(
        id=_switch_id(fields["id"], f"{label}.id"),
        label=_bounded_line(fields["label"], f"{label}.label"),
        group=_bounded_line(fields["group"], f"{label}.group"),
        help=one_line(fields["help"], f"{label}.help"),
        target=_target(fields["target"], f"{label}.target"),
        section=_toml_section(fields["section"], f"{label}.section"),
        key=_toml_key(fields["key"], f"{label}.key"),
        default=_bool(fields["default"], f"{label}.default"),
    )


def _switch_id(value: object, label: str) -> str:
    """*value* as a switch id matching `_ID_RULE`."""
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ManifestError(f"{label} must match {_ID_RULE}: {value!r}")
    return value


def _bounded_line(value: object, label: str) -> str:
    """*value* as a nonempty one-line string of at most MAX_LABEL characters."""
    text = one_line(value, label)
    if len(text) > MAX_LABEL:
        raise ManifestError(f"{label} is over {MAX_LABEL} characters")
    return text


def _target(value: object, label: str) -> str:
    """*value* as a `~/...` path with no `..` traversal or unsafe path marks."""
    if not isinstance(value, str) or not value.startswith(HOME_PREFIX):
        raise ManifestError(
            f"{label} must start with {HOME_PREFIX!r} and stay under the home folder"
        )
    suffix = value.removeprefix(HOME_PREFIX)
    return HOME_PREFIX + relative_path(suffix, label)


def _toml_section(value: object, label: str) -> str:
    """*value* as a nonempty dotted TOML section name."""
    if not isinstance(value, str) or not value or len(value) > MAX_SECTION:
        raise ManifestError(
            f"{label} must be a dotted TOML section of at most {MAX_SECTION} characters"
        )
    parts = value.split(".")
    if any(_TOML_SECTION_PART.fullmatch(part) is None for part in parts):
        raise ManifestError(
            f"{label} must be dot-separated [A-Za-z0-9_-] section names: {value!r}"
        )
    return value


def _toml_key(value: object, label: str) -> str:
    """*value* as a bare TOML key name."""
    if not isinstance(value, str) or _TOML_KEY.fullmatch(value) is None:
        raise ManifestError(f"{label} must match {_TOML_KEY_RULE}: {value!r}")
    return value


def _bool(value: object, label: str) -> bool:
    """*value* as a boolean; rejects ints and other non-bool values."""
    if not isinstance(value, bool):
        raise ManifestError(f"{label} must be true or false")
    return value


def serialize_toml_switches(
    specs: Sequence[TomlSwitchSpec],
) -> list[dict[str, object]]:
    """*specs* as JSON-ready dicts for the sealed ``dock-app.json``."""
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "group": spec.group,
            "help": spec.help,
            "target": spec.target,
            "section": spec.section,
            "key": spec.key,
            "default": spec.default,
        }
        for spec in specs
    ]
