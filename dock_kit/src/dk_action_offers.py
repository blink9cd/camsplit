"""Where a dock manifest's actions are offered, and the rules that tie one action to another.

`dk_actions` parses each action on its own; four of its keys name other actions, so they
are checked here once every action is parsed. `offered_on` lists the actions on whose
finished rows a button is offered (`run` alone when left out). The offer rule reads the
values of the row it is offered on, so its field, and the field of each `because` entry
(a grayed button's reason for one cause), must be a group or a sum of the summary of every
action listed. A picture's action must be another declared action, never `run`, offered on
the rows of the action that declares the picture, or its button could never be shown; and
a pictured action is offered only on rows of actions that picture it, since the window
draws its button under its picture alone. The fourth key, `callouts`, is
`dk_media_callouts`' to check.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol, TypeVar

from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    count_threshold,
    json_object,
    nonempty_string,
    one_line,
    summary_names,
)
from dk_media_callouts import CalloutAction, check_callouts
from dk_view_spec import PictureSpec

#: The action every manifest holds: what a drop runs. `dk_actions` re-exports it.
RUN: Final = "run"
#: The actions a button is offered on when its manifest does not say.
DEFAULT_OFFERED_ON: Final = (RUN,)
#: Shorthand `offered_on` value meaning every `item`-scoped action in manifest order.
OFFERED_ON_ALL: Final = "*"
#: How many actions `offered_on` may list, and how many entries `because` may hold.
MAX_OFFERED_ON: Final = 32
MAX_BECAUSE: Final = 8
_BECAUSE_KEYS: Final = frozenset({"field", "above", "reason"})


@dataclass(frozen=True)
class OfferBecause:
    """One cause of a failed offer rule: when *field* is above *above*, say *reason*."""

    field: str
    above: int
    reason: str


class LinkedAction(CalloutAction, Protocol):
    """What `check_links` reads of a parsed action (`dk_actions.Action` has it all)."""

    @property
    def offer_when(self) -> tuple[str, int] | None:
        """The offer rule's (field, above), or None when it is always offered."""

    @property
    def offer_because(self) -> tuple[OfferBecause, ...]:
        """The offer rule's causes, each naming a field."""

    @property
    def offered_on(self) -> tuple[str, ...]:
        """The actions on whose rows its button is offered."""

    @property
    def pictures(self) -> tuple[PictureSpec, ...]:
        """The images it shows, each naming an action."""


_ActionT = TypeVar("_ActionT", bound=LinkedAction)


def parse_offered_on(
    value: object,
    declared: Collection[str],
    label: str,
    *,
    action: str = "",
) -> tuple[str, ...]:
    """*value* as 1 to MAX_OFFERED_ON names of *declared* actions, none twice, or `"*"`.

    `null` reads as left out: DEFAULT_OFFERED_ON. `"*"` is returned as a sentinel for
    `expand_offered_on` to replace once every action's scope is known; refused on `run`.
    """
    if value is None:
        return DEFAULT_OFFERED_ON
    if value == OFFERED_ON_ALL:
        if action == RUN:
            raise ManifestError(
                f"{label} may not be {OFFERED_ON_ALL!r} on the {RUN} action"
            )
        return (OFFERED_ON_ALL,)
    names: list[str] = []
    for entry, where in bounded_list(value, MAX_OFFERED_ON, label, "action names"):
        name = nonempty_string(entry, where)
        if name not in declared:
            raise ManifestError(f"{where} names no action: {name}")
        if name in names:
            raise ManifestError(f"{where} repeats {name}")
        names.append(name)
    return tuple(names)


def expand_offered_on(
    actions: Mapping[str, _ActionT],
    with_offered_on: Callable[[_ActionT, tuple[str, ...]], _ActionT],
) -> dict[str, _ActionT]:
    """Replace any `"*"` sentinel in *actions* with all `item`-scoped action names."""
    item_names = tuple(name for name, action in actions.items() if not action.is_global)
    return {
        name: with_offered_on(action, item_names)
        if action.offered_on == (OFFERED_ON_ALL,)
        else action
        for name, action in actions.items()
    }


def parse_because(value: object, label: str) -> tuple[OfferBecause, ...]:
    """*value* as 1 to MAX_BECAUSE causes; `null` reads as left out, none."""
    if value is None:
        return ()
    return tuple(
        _cause(entry, where)
        for entry, where in bounded_list(value, MAX_BECAUSE, label, "causes")
    )


def _cause(value: object, label: str) -> OfferBecause:
    """*value* as one OfferBecause: the offer rule's own shapes, and a one-line reason."""
    fields = json_object(value, label)
    check_keys(fields, _BECAUSE_KEYS, frozenset(), label)
    return OfferBecause(
        field=nonempty_string(fields["field"], f"{label}.field"),
        above=count_threshold(fields["above"], f"{label}.above"),
        reason=one_line(fields["reason"], f"{label}.reason"),
    )


def check_links(actions: Mapping[str, LinkedAction]) -> None:
    """Refuse an offer field, a picture or a callout its named actions cannot honor.

    *actions* is every action of the manifest, each `offered_on` already checked to name
    only these (`parse_offered_on`).
    """
    summaries = {
        name: summary_names(action.summary) for name, action in actions.items()
    }
    offered_on = {name: action.offered_on for name, action in actions.items()}
    globals_set = {name for name, action in actions.items() if action.is_global}
    for name, action in actions.items():
        label = f"actions.{name}"
        for index, target in enumerate(action.offered_on):
            if target in globals_set:
                raise ManifestError(
                    f"{label}.offered_on[{index}] names global action: {target}"
                )
        check_offer_fields(_offer_fields(action, label), action.offered_on, summaries)
        check_pictures(name, action.pictures, offered_on, f"{label}.pictures")
    check_pictured_everywhere(actions)
    check_callouts(actions)


def _offer_fields(action: LinkedAction, label: str) -> list[tuple[str, str]]:
    """Each (label, field) *action*'s offer rule reads: the rule's, then each cause's."""
    if action.offer_when is None:
        return []
    where = f"{label}.offer_when"
    return [
        (f"{where}.field", action.offer_when[0]),
        *(
            (f"{where}.because[{index}].field", cause.field)
            for index, cause in enumerate(action.offer_because)
        ),
    ]


def check_offer_fields(
    fields: Sequence[tuple[str, str]],
    offered_on: Sequence[str],
    summaries: Mapping[str, Collection[str]],
) -> None:
    """Refuse any of *fields*, (label, field) pairs, missing from a listed summary.

    *summaries* maps each action to the names its summary gives; every action of
    *offered_on* is one of them, as `parse_offered_on` checked.
    """
    for label, field in fields:
        for target in offered_on:
            if field not in summaries[target]:
                raise ManifestError(
                    f"{label} names neither a group nor a sum of {target}'s summary:"
                    f" {field}"
                )


def check_pictures(
    name: str,
    pictures: Sequence[PictureSpec],
    offered_on: Mapping[str, Sequence[str]],
    label: str,
) -> None:
    """Refuse a picture of the action *name* whose action cannot sit under it.

    *offered_on* maps each declared action to the actions it is offered on.
    """
    for index, picture in enumerate(pictures):
        where = f"{label}[{index}].action"
        action = picture.action
        if action not in offered_on:
            raise ManifestError(f"{where} names no action: {action}")
        if action == RUN:
            raise ManifestError(f"{where} may not name {action}")
        if action == name:
            raise ManifestError(f"{where} may not name the action that declares it")
        if name not in offered_on[action]:
            raise ManifestError(
                f"{where} names {action}, which is not offered on {name}"
            )


def check_pictured_everywhere(actions: Mapping[str, LinkedAction]) -> None:
    """Refuse a pictured action offered on a row of an action declaring no picture of it.

    The window leaves a pictured action out of its fixed row and draws its button under
    its picture, so on such a row the offer would have no button at all.
    """
    picturing: dict[str, set[str]] = {}
    for name, action in actions.items():
        for picture in action.pictures:
            picturing.setdefault(picture.action, set()).add(name)
    for pictured, declaring in picturing.items():
        for target in actions[pictured].offered_on:
            if target not in declaring:
                raise ManifestError(
                    f"actions.{pictured}.offered_on names {target},"
                    f" which declares no picture of {pictured}"
                )
