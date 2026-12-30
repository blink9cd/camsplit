"""The small validators every part of a dock manifest shares, and the error they raise.

`dk_manifest` reads the manifest's top level, `dk_actions` its named actions (with
`dk_action_offers` for the keys naming other actions) and `dk_view_spec` its window
sections; each checks its JSON with the helpers here, so a
refusal reads the same wherever it is raised. Every helper takes a *label*, the dotted
place in the manifest the value came from (`summary`, `actions.run.summary`), and names it
in its `ManifestError`. `dk_manifest` re-exports `ManifestError` and `SummarySpec`, so a
caller keeps importing them from there. It also holds the kit's one rule for cutting a
text to a cap, `cut_to_limit`, which the notifications and ``running.json`` share.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import math
import re
import string
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Final

_SUMMARY_KEYS: Final = frozenset({"pattern", "template", "sums"})
#: A summary's optional key; `null` reads as left out.
_SUMMARY_OPTIONAL_KEYS: Final = frozenset({"defaults"})
#: A summary with no `defaults`: every group that took no part reads as empty text.
NO_DEFAULTS: Final[Mapping[str, str]] = MappingProxyType({})
#: Characters a path part may never hold: either would split or end it.
NAME_FORBIDDEN: Final = ("/", "\\", "\x00")
#: What parts a template field's singular word from its plural: ``{n:item|items}``.
COUNT_WORD_SEPARATOR: Final = "|"
#: How many words a count-word field holds: the singular, then the plural.
_COUNT_WORD_COUNT: Final = 2
#: Characters a count word may never hold: the field syntax's own.
_COUNT_WORD_FORBIDDEN: Final = ("{", "}", ":")
#: The longest one-line text (a reason, a note), in characters: each is one line of the
#: window.
MAX_LINE: Final = 200
#: What ends a text `cut_to_limit` had to cut.
ELLIPSIS: Final = "\N{HORIZONTAL ELLIPSIS}"
#: Characters a one-line text may not hold.
_LINE_BREAKS: Final = ("\n", "\r")
#: Unicode line/paragraph separators refused in one-line text.
_LINE_SEPARATORS: Final = frozenset({"Zl", "Zp"})
#: Unicode control, format, and surrogate categories refused in one-line text.
_CONTROL_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})
#: Marks of an attribute or index field (``{n.real}``, ``{n[0]}``), always refused.
_FIELD_ACCESS_MARKS: Final = (".", "[")
#: The longest relative path a manifest may name, in characters.
MAX_RELATIVE_PATH: Final = 256
#: One part of a relative path: plain ASCII name characters, nothing a shell or a
#: file system reads specially.
_PATH_PART: Final = re.compile(r"[A-Za-z0-9._-]+")
#: What joins a relative path's parts.
_PATH_SEPARATOR: Final = "/"


class ManifestError(ValueError):
    """A manifest that cannot be trusted, with a message naming the problem."""


@dataclass(frozen=True)
class SummarySpec:
    """How a run's stdout becomes its one-line summary."""

    pattern: re.Pattern[str]
    template: str
    sums: Mapping[str, tuple[str, ...]]
    #: The text each named group holds when it took no part in the matching line.
    defaults: Mapping[str, str] = NO_DEFAULTS


def json_object(value: object, label: str) -> dict[str, object]:
    """*value* as a JSON object, or a ManifestError naming *label*."""
    if not isinstance(value, dict):
        raise ManifestError(f"{label} must be a JSON object")
    return value


def check_keys(
    fields: Mapping[str, object],
    required: frozenset[str],
    optional: frozenset[str],
    label: str,
) -> None:
    """Refuse a missing or an unknown key in *fields*, naming every one."""
    missing = sorted(required - fields.keys())
    if missing:
        raise ManifestError(f"{label} is missing key(s): {', '.join(missing)}")
    unknown = sorted(fields.keys() - (required | optional))
    if unknown:
        raise ManifestError(f"{label} has unknown key(s): {', '.join(unknown)}")


def nonempty_string(value: object, label: str) -> str:
    """*value* as a nonempty string."""
    if not isinstance(value, str):
        raise ManifestError(f"{label} must be a string")
    if not value:
        raise ManifestError(f"{label} is empty")
    return value


def one_line(value: object, label: str) -> str:
    """*value* as a nonempty line of at most MAX_LINE characters."""
    text = nonempty_string(value, label)
    if len(text) > MAX_LINE:
        raise ManifestError(f"{label} is over {MAX_LINE} characters")
    if any(mark in text for mark in _LINE_BREAKS) or any(
        unicodedata.category(mark) in _LINE_SEPARATORS for mark in text
    ):
        raise ManifestError(f"{label} holds a line break")
    if any(unicodedata.category(mark) in _CONTROL_CATEGORIES for mark in text):
        raise ManifestError(f"{label} holds a control character: {text!r}")
    return text


def string_list(value: object, label: str) -> tuple[str, ...]:
    """*value* as a list of strings."""
    if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
        raise ManifestError(f"{label} must be a list of strings")
    return tuple(value)


def bounded_list(
    value: object, most: int, label: str, noun: str
) -> list[tuple[object, str]]:
    """*value*, a list of 1 to *most* entries, as (entry, its label) pairs.

    *noun* names the entries in the refusal (`action names`, `paths`).
    """
    if not isinstance(value, list) or not 1 <= len(value) <= most:
        raise ManifestError(f"{label} must be a list of 1 to {most} {noun}")
    return [(entry, f"{label}[{index}]") for index, entry in enumerate(value)]


def is_one_path_part(name: str) -> bool:
    """Whether *name* is one path part: no separator, no NUL, and not `.` or `..`."""
    return (
        not any(mark in name for mark in NAME_FORBIDDEN)
        and name not in {".", ".."}
        and PurePosixPath(name).parts == (name,)
    )


def relative_path(value: object, label: str) -> str:
    """*value* as a path below some folder: `/`-joined parts, each of `[A-Za-z0-9._-]`.

    No part is empty, `.` or `..`, so the path is neither absolute nor climbs out, and it
    holds at most MAX_RELATIVE_PATH characters.
    """
    text = nonempty_string(value, label)
    if len(text) > MAX_RELATIVE_PATH:
        raise ManifestError(f"{label} is over {MAX_RELATIVE_PATH} characters")
    for part in text.split(_PATH_SEPARATOR):
        if _PATH_PART.fullmatch(part) is None or part in {".", ".."}:
            raise ManifestError(
                f"{label} must be a relative path of [A-Za-z0-9._-] parts joined by /,"
                f" none . or ..: {text!r}"
            )
    return text


def whole_number(value: object, label: str) -> int:
    """*value* as a JSON integer; a boolean is refused, since `true` counts nothing."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{label} must be a whole number")
    return value


def count_threshold(value: object, label: str) -> int:
    """*value* as a rule's `above`, the count to exceed: a whole number, zero or more."""
    above = whole_number(value, label)
    if above < 0:
        raise ManifestError(f"{label} must be a whole number, zero or more")
    return above


def positive_seconds(value: object, label: str) -> float:
    """*value* as a positive, finite number of seconds."""
    # bool is an int subclass, so it is refused by name: `true` is not a duration.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ManifestError(f"{label} must be a number")
    try:
        seconds = float(value)
    except OverflowError:
        # A JSON integer beyond float's range: no duration either.
        seconds = math.inf
    if not (seconds > 0 and math.isfinite(seconds)):
        raise ManifestError(f"{label} must be positive and finite")
    return seconds


def compile_pattern(value: object, label: str) -> re.Pattern[str]:
    """*value* compiled as a regular expression."""
    if not isinstance(value, str):
        raise ManifestError(f"{label} must be a string")
    try:
        return re.compile(value)
    except re.error as error:
        raise ManifestError(f"{label} does not compile: {error}") from error


def parse_summary(value: object, label: str) -> SummarySpec:
    """*value* as a SummarySpec whose every name is a group or a sum."""
    fields = json_object(value, label)
    check_keys(fields, _SUMMARY_KEYS, _SUMMARY_OPTIONAL_KEYS, label)
    pattern = compile_pattern(fields["pattern"], f"{label}.pattern")
    groups = frozenset(pattern.groupindex)
    sums = _sums(fields["sums"], groups, f"{label}.sums")
    template = check_template(
        fields["template"], groups | sums.keys(), f"{label}.template"
    )
    defaults = fields.get("defaults")
    return SummarySpec(
        pattern,
        template,
        MappingProxyType(sums),
        NO_DEFAULTS
        if defaults is None
        else MappingProxyType(_defaults(defaults, groups, f"{label}.defaults")),
    )


def summary_names(spec: SummarySpec) -> frozenset[str]:
    """Every field *spec*'s template may name: its pattern's groups and its sums."""
    return frozenset(spec.pattern.groupindex) | spec.sums.keys()


def _sums(
    value: object, groups: frozenset[str], label: str
) -> dict[str, tuple[str, ...]]:
    """*value* as derived fields, each adding together named *groups*."""
    fields = json_object(value, label)
    sums: dict[str, tuple[str, ...]] = {}
    for name, members in fields.items():
        parts = string_list(members, f"{label}.{name}")
        _check_sum(name, parts, groups, label)
        sums[name] = parts
    return sums


def _defaults(value: object, groups: frozenset[str], label: str) -> dict[str, str]:
    """*value* as the text each named group reads as when it took no part in a match.

    A count line may leave out a count that is zero, so a pattern that also matches the
    line without it leaves that group out; its default is what the template reads then.
    """
    fields = json_object(value, label)
    strays = [name for name in fields if name not in groups]
    if strays:
        raise ManifestError(f"{label}: not a pattern group: {', '.join(strays)}")
    defaults: dict[str, str] = {}
    for name, text in fields.items():
        if not isinstance(text, str):
            raise ManifestError(f"{label}.{name} must be a string")
        defaults[name] = text
    return defaults


def _check_sum(
    name: str, members: tuple[str, ...], groups: frozenset[str], label: str
) -> None:
    """Refuse a sum whose name is unusable or whose members are not groups."""
    if not name.isidentifier():
        raise ManifestError(f"{label}: not a field name: {name!r}")
    if name in groups:
        raise ManifestError(f"{label}: {name} is already a pattern group")
    if not members:
        raise ManifestError(f"{label}: {name} adds no groups")
    strays = [member for member in members if member not in groups]
    if strays:
        raise ManifestError(f"{label}: not a pattern group: {', '.join(strays)}")


def template_fields(value: str, label: str) -> list[tuple[str, str | None, str | None]]:
    """Each (field, spec, conversion) in the template *value*, refused when it is malformed."""
    try:
        parsed = list(string.Formatter().parse(value))
    except ValueError as error:
        raise ManifestError(f"{label} is not a valid template: {error}") from error
    return [
        (field, spec, conversion)
        for _literal, field, spec, conversion in parsed
        if field is not None
    ]


def check_template(value: object, names: frozenset[str], label: str) -> str:
    """*value* as a template of ``{name}`` and ``{name:singular|plural}`` fields.

    Each name is one of *names*; any other format spec, a conversion, or an attribute
    or index field is refused.
    """
    if not isinstance(value, str):
        raise ManifestError(f"{label} must be a string")
    for field, spec, conversion in template_fields(value, label):
        _check_field(field, spec, conversion, names, label)
    return value


def _check_field(
    field: str,
    spec: str | None,
    conversion: str | None,
    names: frozenset[str],
    label: str,
) -> None:
    """Refuse a template field that is not a known name with at most two count words."""
    if conversion or (spec and count_words(spec) is None):
        raise ManifestError(
            f"{label} allows only {{name}} and {{name:singular|plural}} fields"
        )
    if any(mark in field for mark in _FIELD_ACCESS_MARKS):
        raise ManifestError(f"{label} field is an attribute or index: {field}")
    if field not in names:
        shown = field or "(empty)"
        raise ManifestError(f"{label} names neither a group nor a sum: {shown}")


def count_words(spec: str) -> tuple[str, str] | None:
    """*spec* as its (singular, plural) words, or None when it is not two such words.

    Each word is non-empty and holds none of the characters the field syntax uses.
    """
    words = spec.split(COUNT_WORD_SEPARATOR)
    if len(words) != _COUNT_WORD_COUNT or not all(words):
        return None
    if any(mark in spec for mark in _COUNT_WORD_FORBIDDEN):
        return None
    return words[0], words[1]


def cut_to_limit(text: str, limit: int) -> str:
    """*text* when it holds at most *limit* characters, else cut to *limit* with an ellipsis.

    The ellipsis counts toward *limit*, so the result never holds more than *limit*.
    """
    if len(text) <= limit:
        return text
    return text[: limit - len(ELLIPSIS)] + ELLIPSIS
