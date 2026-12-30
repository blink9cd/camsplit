"""A manifest's declared tool settings: what the Settings window shows, and their argv.

A manifest may hold a top-level `settings` list, each entry one setting the tool takes:
its `key`, the form's `label`, the `group` it sits in, its `kind` (`switch`, `choice`,
`number`, `folder`, `file` or `text`), and `args`, how a set value becomes argv. A `choice` names
its `choices`, a `number` may give `min`, `max` and `integer`, a `text` a full-match
`pattern`; any setting may give `default_hint` (display text only) and, except a switch,
`required`. A top-level `collapsed_groups` list names groups that open collapsed.

Blank means the tool's default: a setting left blank adds no argv parts, so the manifest
never restates a default value. A command takes the set values' parts where it holds
`{settings}`, a whole argv part at most once (`check_settings_part`); the values themselves
are `dk_settings_values`'.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, cast, get_args

from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    compile_pattern,
    json_object,
    one_line,
    string_list,
)

#: The command part the set values' argv parts replace, in declaration order.
SETTINGS_PLACEHOLDER: Final = "{settings}"

SettingKind = Literal["switch", "choice", "number", "folder", "file", "text"]

#: The most settings one manifest declares.
MAX_SETTINGS: Final = 64
#: The longest label and group title, so the form stays one column wide.
MAX_LABEL: Final = 80
MAX_GROUP: Final = 60
#: The most choices a choice setting lists, and the most argv parts one choice maps to.
MAX_CHOICES: Final = 32
MAX_MAP_PARTS: Final = 4
#: A setting's key, also the values file's key.
_KEY_RULE: Final = "[a-z][a-z0-9_]{0,39}"
_KEY: Final = re.compile(_KEY_RULE)
#: A choice, or a part a choice maps to: one argv-safe word, no space and no shell mark.
_WORD: Final = re.compile(r"[A-Za-z0-9._:+-]{1,40}")
#: A flag or option a setting's argv names.
_OPTION: Final = re.compile(r"--[a-z0-9][a-z0-9-]*")
_KINDS: Final = frozenset(get_args(SettingKind))
_REQUIRED_KEYS: Final = frozenset({"key", "label", "group", "kind", "args"})
#: The keys only one kind may hold, each with that kind.
_KIND_KEYS: Final[Mapping[str, str]] = {
    "choices": "choice",
    "min": "number",
    "max": "number",
    "integer": "number",
    "pattern": "text",
}
_OPTIONAL_KEYS: Final = frozenset({*_KIND_KEYS, "default_hint", "required"})
#: The one `args` key each kind takes; the rest take `option`.
_FLAG: Final = "flag"
_OPTION_KEY: Final = "option"
_MAP: Final = "map"
#: The `args` shape a refusal names, per kind.
_SHAPES: Final[Mapping[str, str]] = {
    "switch": '{"flag": "--name"}',
    "choice": '{"map": {"<choice>": [<0 to 4 parts>]}}',
}
_OPTION_SHAPE: Final = '{"option": "--name"}'


@dataclass(frozen=True)
class SettingSpec:
    """One declared setting, validated."""

    key: str
    label: str
    group: str
    kind: SettingKind
    #: `(("flag", (flag,)),)`, `(("option", (option,)),)`, or one `(choice, parts)` pair
    #: per choice, in the manifest's map order.
    args: tuple[tuple[str, tuple[str, ...]], ...]
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    integer: bool = False
    #: A text value must match it whole.
    pattern: re.Pattern[str] | None = None
    #: The grey text a blank field shows; display only, never argv.
    default_hint: str | None = None
    required: bool = False


# fuzz-target
def parse_settings(value: object, label: str = "settings") -> tuple[SettingSpec, ...]:
    """*value*, a manifest's `settings` list, as SettingSpecs in declaration order.

    Raises ManifestError naming the entry (``settings[<i>]``) and the rule it breaks.
    """
    specs: list[SettingSpec] = []
    for entry, entry_label in bounded_list(value, MAX_SETTINGS, label, "settings"):
        spec = _setting(entry, entry_label)
        if any(spec.key == seen.key for seen in specs):
            raise ManifestError(f"{entry_label}.key repeats {spec.key!r}")
        specs.append(spec)
    return tuple(specs)


def _setting(value: object, label: str) -> SettingSpec:
    """*value* as one SettingSpec, its kind's keys checked before its fields."""
    fields = json_object(value, label)
    check_keys(fields, _REQUIRED_KEYS, _OPTIONAL_KEYS, label)
    key = fields["key"]
    if not isinstance(key, str) or _KEY.fullmatch(key) is None:
        raise ManifestError(f"{label}.key must match {_KEY_RULE}: {key!r}")
    kind = _kind(fields["kind"], label)
    for name, owner in _KIND_KEYS.items():
        if fields.get(name) is not None and owner != kind:
            raise ManifestError(f"{label}.{name} is only for a {owner} setting")
    if fields.get("required") is not None and kind == "switch":
        raise ManifestError(f"{label}.required is not for a switch")
    choices = _choices(fields.get("choices"), label) if kind == "choice" else ()
    minimum, maximum = _bounds(fields, label)
    pattern = fields.get("pattern")
    hint = fields.get("default_hint")
    integer_val = fields.get("integer")
    required_val = fields.get("required")
    return SettingSpec(
        key=key,
        label=_short_line(fields["label"], MAX_LABEL, f"{label}.label"),
        group=_short_line(fields["group"], MAX_GROUP, f"{label}.group"),
        kind=kind,
        args=_args(fields["args"], kind, choices, label),
        choices=choices,
        minimum=minimum,
        maximum=maximum,
        integer=_flag(
            False if integer_val is None else integer_val, f"{label}.integer"
        ),
        pattern=None
        if pattern is None
        else compile_pattern(pattern, f"{label}.pattern"),
        default_hint=None if hint is None else one_line(hint, f"{label}.default_hint"),
        required=_flag(
            False if required_val is None else required_val, f"{label}.required"
        ),
    )


def _kind(value: object, label: str) -> SettingKind:
    """*value* as one of the six kinds."""
    if not isinstance(value, str) or value not in _KINDS:
        raise ManifestError(f"{label}.kind must be one of {', '.join(sorted(_KINDS))}")
    return cast("SettingKind", value)


def _short_line(value: object, most: int, label: str) -> str:
    """*value* as one nonempty line of at most *most* characters."""
    text = one_line(value, label)
    if len(text) > most:
        raise ManifestError(f"{label} is over {most} characters")
    return text


def _flag(value: object, label: str) -> bool:
    """*value* as true or false."""
    if not isinstance(value, bool):
        raise ManifestError(f"{label} must be true or false")
    return value


def _choices(value: object, label: str) -> tuple[str, ...]:
    """*value* as 1 to MAX_CHOICES distinct argv-safe words."""
    words = value if isinstance(value, list) else []
    if not (
        1 <= len(words) <= MAX_CHOICES
        and all(isinstance(word, str) and _WORD.fullmatch(word) for word in words)
        and len(set(words)) == len(words)
    ):
        raise ManifestError(
            f"{label}.choices must be 1 to {MAX_CHOICES} distinct argv-safe words"
        )
    return tuple(words)


def _bounds(
    fields: Mapping[str, object], label: str
) -> tuple[float | None, float | None]:
    """The `min` and `max` in *fields*, each None when left out, min no higher than max."""
    minimum = _bound(fields.get("min"), f"{label}.min")
    maximum = _bound(fields.get("max"), f"{label}.max")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ManifestError(f"{label}.min is above its max")
    return minimum, maximum


def _bound(value: object, label: str) -> float | None:
    """*value* as a finite number, or None when it is left out."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ManifestError(f"{label} must be a finite number")
    try:
        bound = float(value)
    except OverflowError:
        # A JSON integer past float's range bounds nothing a value could reach.
        bound = math.inf
    if not math.isfinite(bound):
        raise ManifestError(f"{label} must be a finite number")
    return bound


def _args(
    value: object, kind: SettingKind, choices: tuple[str, ...], label: str
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """*value*, a setting's `args`, in its kind's one shape, as the SettingSpec tuple."""
    shape_error = ManifestError(
        f"{label}.args must be {_SHAPES.get(kind, _OPTION_SHAPE)} for a {kind} setting"
    )
    expected = {"switch": _FLAG, "choice": _MAP}.get(kind, _OPTION_KEY)
    if not isinstance(value, dict) or set(value) != {expected}:
        raise shape_error
    named = value[expected]
    if kind == "choice":
        return _map_args(named, choices, label, shape_error)
    if not isinstance(named, str):
        raise shape_error
    _check_option(named, label)
    return ((expected, (named,)),)


def _map_args(
    value: object, choices: tuple[str, ...], label: str, shape_error: ManifestError
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """A choice's `map`: every choice once, each to 0 to MAX_MAP_PARTS flags or words."""
    if not isinstance(value, dict) or not all(
        isinstance(parts, list)
        and len(parts) <= MAX_MAP_PARTS
        and all(isinstance(part, str) for part in parts)
        for parts in value.values()
    ):
        raise shape_error
    if set(value) != set(choices):
        raise ManifestError(f"{label}.args.map must give every choice exactly once")
    pairs = tuple((choice, tuple(parts)) for choice, parts in value.items())
    for _choice, parts in pairs:
        for part in parts:
            if _WORD.fullmatch(part) is None:
                _check_option(part, label)
    return pairs


def _check_option(part: str, label: str) -> None:
    """Refuse *part* unless it is a `--name` flag or option."""
    if _OPTION.fullmatch(part) is None:
        raise ManifestError(f"{label}.args names no option: {part!r}")


def parse_collapsed(value: object, groups: Collection[str]) -> tuple[str, ...]:
    """*value*, the `collapsed_groups` list, each title one of the declared *groups*."""
    titles = string_list(value, "collapsed_groups")
    for title in titles:
        if title not in groups:
            raise ManifestError(f"collapsed_groups names no group: {title!r}")
    return titles


def check_settings_part(parts: Sequence[str], label: str) -> None:
    """Refuse a command whose `{settings}` is part of a larger part, or there twice."""
    mentions = [part for part in parts if SETTINGS_PLACEHOLDER in part]
    if len(mentions) > 1 or any(part != SETTINGS_PLACEHOLDER for part in mentions):
        raise ManifestError(
            f"{label}: {SETTINGS_PLACEHOLDER} must be a whole argv part, at most once"
        )


def group_titles(specs: Sequence[SettingSpec]) -> tuple[str, ...]:
    """Every group title in *specs*, in the order its first setting appears."""
    return tuple(dict.fromkeys(spec.group for spec in specs))


def declaration_document(spec: SettingSpec) -> dict[str, object]:
    """*spec* as the manifest spelled it: its keys, `pattern` as text, `args` an object.

    Optional keys are written only when set (`integer` and `required` only when true),
    so the baked document holds what the Swift app decodes and nothing more.
    """
    document: dict[str, object] = {
        "key": spec.key,
        "label": spec.label,
        "group": spec.group,
        "kind": spec.kind,
    }
    optional: dict[str, object | None] = {
        "choices": list(spec.choices) if spec.kind == "choice" else None,
        "min": spec.minimum,
        "max": spec.maximum,
        "integer": True if spec.integer else None,
        "pattern": None if spec.pattern is None else spec.pattern.pattern,
        "default_hint": spec.default_hint,
        "required": True if spec.required else None,
    }
    document.update({key: item for key, item in optional.items() if item is not None})
    document["args"] = args_document(spec)
    return document


def args_document(spec: SettingSpec) -> dict[str, object]:
    """*spec*'s `args` in the manifest's object form."""
    if spec.kind == "choice":
        return {_MAP: {choice: list(parts) for choice, parts in spec.args}}
    ((name, (option,)),) = spec.args
    return {name: option}
