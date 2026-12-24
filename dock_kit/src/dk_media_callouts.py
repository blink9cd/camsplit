"""A dock manifest's `media` and `callouts`: a run's before and after, and what to review.

`media`, at the manifest's top level or on an action (whose own wins), says where a run
record names the image a run started from and the one it left, as dotted paths into that
record. An action's `callouts` spell out its review items: each is shown when one of the
action's summary fields exceeds a count, as a line that may name the action settling it.
Both are optional, and neither is for a `global` action, whose rows have no item.

A callout's text is filled from the row's summary values, and may also name a plain field
at the top of the run record. A record from an older run may lack that field, so such a
text needs a `fallback_text`, which names summary fields alone. The app fills both; the
kit only checks them.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Protocol

from dk_manifest_fields import (
    ManifestError,
    SummarySpec,
    bounded_list,
    check_keys,
    check_template,
    count_threshold,
    json_object,
    nonempty_string,
    one_line,
    summary_names,
    template_fields,
)
from dk_view_spec import dotted_path

#: The tones a callout may be shown in: an item to review, or a quiet hint.
CALLOUT_TONES: Final = ("review", "info")
#: How many callouts an action may hold.
MAX_CALLOUTS: Final = 16
#: The longest caption over a media image: it sits over an image drawn 160 points wide.
MAX_MEDIA_LABEL: Final = 40
#: The captions of a `media` that names none.
DEFAULT_BEFORE_LABEL: Final = "Before"
DEFAULT_AFTER_LABEL: Final = "After"

_MEDIA_KEYS: Final = frozenset({"before", "after"})
_MEDIA_OPTIONAL: Final = frozenset({"before_label", "after_label", "unchanged_label"})
_CALLOUT_KEYS: Final = frozenset({"field", "tone", "text"})
_CALLOUT_OPTIONAL: Final = frozenset({"above", "fallback_text", "action"})
#: A run-record field a callout's text may name: one plain key at the record's top.
_RECORD_FIELD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class MediaSpec:
    """Where a run record names its before and after images, and their captions.

    *unchanged_label* is the caption of the one image shown when the record names the
    same file on both sides; without one, both sides show.
    """

    before: str
    after: str
    before_label: str = DEFAULT_BEFORE_LABEL
    after_label: str = DEFAULT_AFTER_LABEL
    unchanged_label: str | None = None


@dataclass(frozen=True)
class CalloutSpec:
    """A line shown when the summary's *field* exceeds *above*.

    *fallback_text* stands in when the run record lacks a field *text* names, and
    *action* is the one that settles the item, or None when no button does.
    """

    field: str
    above: int
    tone: str
    text: str
    fallback_text: str | None = None
    action: str | None = None


class CalloutAction(Protocol):
    """What `check_callouts` reads of a parsed action (`dk_actions.Action` has it all)."""

    @property
    def summary(self) -> SummarySpec:
        """The action's summary rule: the fields its rows' values hold."""

    @property
    def callouts(self) -> tuple[CalloutSpec, ...]:
        """The lines its rows may show."""

    @property
    def is_global(self) -> bool:
        """Whether this action runs globally without a dropped item."""


# fuzz-target
def parse_media(value: object, label: str) -> MediaSpec | None:
    """*value* as a MediaSpec; `null` reads as left out, None."""
    if value is None:
        return None
    fields = json_object(value, label)
    check_keys(fields, _MEDIA_KEYS, _MEDIA_OPTIONAL, label)
    unchanged = fields.get("unchanged_label")
    return MediaSpec(
        before=dotted_path(fields["before"], f"{label}.before"),
        after=dotted_path(fields["after"], f"{label}.after"),
        before_label=_media_label(
            fields.get("before_label"), DEFAULT_BEFORE_LABEL, f"{label}.before_label"
        ),
        after_label=_media_label(
            fields.get("after_label"), DEFAULT_AFTER_LABEL, f"{label}.after_label"
        ),
        unchanged_label=None
        if unchanged is None
        else _media_label(unchanged, "", f"{label}.unchanged_label"),
    )


def _media_label(value: object, default: str, label: str) -> str:
    """*value* as a one-line caption of at most MAX_MEDIA_LABEL; `null` is *default*."""
    if value is None:
        return default
    caption = one_line(value, label)
    if len(caption) > MAX_MEDIA_LABEL:
        raise ManifestError(f"{label} is over {MAX_MEDIA_LABEL} characters")
    return caption


# fuzz-target
def parse_callouts(value: object, label: str) -> tuple[CalloutSpec, ...]:
    """*value* as 1 to MAX_CALLOUTS callouts; `null` reads as left out, none.

    The names a callout's field, texts and action use are checked by `check_callouts`,
    once every action is parsed.
    """
    if value is None:
        return ()
    return tuple(
        _callout(entry, where)
        for entry, where in bounded_list(value, MAX_CALLOUTS, label, "callouts")
    )


def _callout(value: object, label: str) -> CalloutSpec:
    """*value* as one CalloutSpec, its `above` zero when left out."""
    fields = json_object(value, label)
    check_keys(fields, _CALLOUT_KEYS, _CALLOUT_OPTIONAL, label)
    if fields["tone"] not in CALLOUT_TONES:
        raise ManifestError(f"{label}.tone must be {' or '.join(CALLOUT_TONES)}")
    above, fallback = fields.get("above"), fields.get("fallback_text")
    action = fields.get("action")
    return CalloutSpec(
        field=nonempty_string(fields["field"], f"{label}.field"),
        above=0 if above is None else count_threshold(above, f"{label}.above"),
        tone=str(fields["tone"]),
        text=one_line(fields["text"], f"{label}.text"),
        fallback_text=None
        if fallback is None
        else one_line(fallback, f"{label}.fallback_text"),
        action=None if action is None else nonempty_string(action, f"{label}.action"),
    )


def check_callouts(actions: Mapping[str, CalloutAction]) -> None:
    """Refuse a callout whose field, texts or action the manifest cannot honor.

    *actions* is every action of the manifest, by name.
    """
    for name, action in actions.items():
        names = summary_names(action.summary)
        for index, callout in enumerate(action.callouts):
            label = f"actions.{name}.callouts[{index}]"
            if callout.field not in names:
                raise ManifestError(
                    f"{label}.field names neither a group nor a sum of {name}'s"
                    f" summary: {callout.field}"
                )
            _check_texts(callout, names, label)
            _check_settled_by(callout.action, actions, f"{label}.action")


def _check_texts(callout: CalloutSpec, names: frozenset[str], label: str) -> None:
    """Refuse a text that could not be filled, on an older run's record included."""
    fallback = callout.fallback_text
    if fallback is not None:
        check_template(fallback, names, f"{label}.fallback_text")
    recorded = _record_fields(callout.text, names, f"{label}.text")
    check_template(callout.text, names | recorded, f"{label}.text")
    if recorded and fallback is None:
        raise ManifestError(
            f"{label}.fallback_text is required: text names run-record field(s):"
            f" {', '.join(sorted(recorded))}"
        )


def _record_fields(text: str, names: frozenset[str], label: str) -> frozenset[str]:
    """The run-record fields *text* names: plain keys that are none of *names*.

    A field used with count words anywhere is left out, so `check_template` refuses it:
    the words follow a summary's number, and a record field may hold any text.
    """
    fields = template_fields(text, label)
    counted = {field for field, spec, _conversion in fields if spec}
    return frozenset(
        field
        for field, _spec, _conversion in fields
        if field not in names | counted and _RECORD_FIELD.fullmatch(field)
    )


def _check_settled_by(
    action: str | None, actions: Mapping[str, CalloutAction], label: str
) -> None:
    """Refuse an *action* that is not a declared item action; None names none."""
    if action is None:
        return
    if action not in actions:
        raise ManifestError(f"{label} names no action: {action}")
    if actions[action].is_global:
        raise ManifestError(f"{label} names global action: {action}")
