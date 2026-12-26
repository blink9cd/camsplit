"""How a dock manifest's action looks and collects input: button, picker, and toolbar group.

`dk_actions` reads these keys through here:
- `symbol`: the SF Symbol on the action's button.
- `again_label`: on `run` alone, titles a button that runs a finished item again.
- `pick_file`: on an `item` action, asks the person to pick one local file before
  running, paired with `{file}` in `command` and optional `{file_name}` in `confirm`.
- `group`, `group_symbol`, and `subgroup`: on a `global` or non-`run` `item` action,
  collapses actions sharing a group label into one toolbar or pane menu, optionally
  divided into labeled `subgroup` sections.
- `confirm`: validates confirmation templates (`{item_name}`, and `{file_name}` when
  `pick_file` is declared; none on global actions).
- `offer_without_record`: on an `item` action, allows offering the action on rows with no
  run record (defaults to false).

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from dk_action_offers import RUN
from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    json_object,
    nonempty_string,
    one_line,
    template_fields,
)

#: The longest SF Symbol name an action's `symbol` or `group_symbol` may give.
MAX_SYMBOL: Final = 64
#: The longest `again_label`: a button's title, never cut off in the window's row.
MAX_AGAIN_LABEL: Final = 40
#: The longest `group` label: a toolbar menu's title.
MAX_GROUP_LABEL: Final = 40
#: How many file extensions a `pick_file` declaration may list.
MAX_PICK_EXTENSIONS: Final = 16
#: The longest file extension `pick_file` accepts (without a leading dot).
MAX_PICK_EXTENSION_LEN: Final = 16
#: The command placeholder standing for the picked local file.
FILE_PLACEHOLDER: Final = "{file}"
#: The confirmation field naming the dropped item's own name, never its path.
CONFIRM_FIELD: Final = "item_name"
#: The confirmation field naming the picked file's own name, never its path.
FILE_NAME_FIELD: Final = "file_name"

#: An SF Symbol name: lowercase letters, digits and dots, and no slash, so no path part.
_SYMBOL_PATTERN: Final = re.compile(r"\A[a-z0-9.]+\Z")
#: Its first character: a letter or digit, so `.`, `..` and any hidden name are refused.
_SYMBOL_START: Final = re.compile(r"\A[a-z0-9]")
#: A `pick_file` extension: lowercase ASCII letters and digits, no leading dot.
_PICK_EXTENSION_PATTERN: Final = re.compile(
    rf"\A[a-z0-9]{{1,{MAX_PICK_EXTENSION_LEN}}}\Z"
)
_PICK_FILE_KEYS: Final = frozenset({"extensions", "prompt"})
_PICK_FILE_OPTIONAL: Final = frozenset({"in_item"})


@dataclass(frozen=True)
class FilePickSpec:
    """What local file an item action asks the person to pick before running."""

    extensions: tuple[str, ...]
    prompt: str
    in_item: bool = False


def parse_symbol(value: object, label: str) -> str | None:
    """*value* as an SF Symbol name: at most MAX_SYMBOL of `[a-z0-9.]`, not led by a dot."""
    if value is None:
        return None
    text = nonempty_string(value, label)
    if len(text) > MAX_SYMBOL:
        raise ManifestError(f"{label} is over {MAX_SYMBOL} characters")
    if _SYMBOL_PATTERN.match(text) is None:
        raise ManifestError(f"{label} may hold only lowercase letters, digits and dots")
    if _SYMBOL_START.match(text) is None:
        raise ManifestError(f"{label} must start with a letter or digit")
    return text


def parse_again_label(value: object, action: str, label: str) -> str | None:
    """*value*, the `again_label` of *action*, as one line; refused on all but `run`."""
    if value is None:
        return None
    if action != RUN:
        raise ManifestError(f"{label} is for the {RUN} action alone")
    text = one_line(value, label)
    if len(text) > MAX_AGAIN_LABEL:
        raise ManifestError(f"{label} is over {MAX_AGAIN_LABEL} characters")
    return text


def parse_pick_file(value: object, label: str) -> FilePickSpec | None:
    """*value* as a FilePickSpec (extensions, prompt, and optional in_item), or None."""
    if value is None:
        return None
    fields = json_object(value, label)
    check_keys(fields, _PICK_FILE_KEYS, _PICK_FILE_OPTIONAL, label)
    entries = bounded_list(
        fields["extensions"], MAX_PICK_EXTENSIONS, f"{label}.extensions", "extensions"
    )
    extensions: list[str] = []
    for raw, where in entries:
        ext = nonempty_string(raw, where)
        if _PICK_EXTENSION_PATTERN.match(ext) is None:
            raise ManifestError(
                f"{where} must be 1 to {MAX_PICK_EXTENSION_LEN} lowercase letters or"
                f" digits without a leading dot: {ext!r}"
            )
        extensions.append(ext)
    return FilePickSpec(
        extensions=tuple(extensions),
        prompt=one_line(fields["prompt"], f"{label}.prompt"),
        in_item=_optional_bool(fields.get("in_item"), f"{label}.in_item"),
    )


def check_file_placeholder(
    parts: Sequence[str], *, has_pick_file: bool, label: str
) -> None:
    """Enforce `{file}` in *parts*: once as a whole part iff *has_pick_file* is true."""
    if not has_pick_file:
        if any(FILE_PLACEHOLDER in part for part in parts):
            raise ManifestError(f"{label}: {FILE_PLACEHOLDER} requires pick_file")
        return
    for part in parts:
        if FILE_PLACEHOLDER in part and part != FILE_PLACEHOLDER:
            raise ManifestError(
                f"{label}: {FILE_PLACEHOLDER} must be a whole argv part, not {part!r}"
            )
    if parts.count(FILE_PLACEHOLDER) != 1:
        raise ManifestError(f"{label} must hold {FILE_PLACEHOLDER} exactly once")


def parse_confirm(
    value: object,
    label: str,
    *,
    allow_item_field: bool = True,
    allow_file_field: bool = False,
) -> str:
    """*value* as a confirmation; item actions allow `{item_name}` (and `{file_name}` with `pick_file`)."""
    text = nonempty_string(value, label)
    allowed = {CONFIRM_FIELD} | ({FILE_NAME_FIELD} if allow_file_field else set())
    for field, spec, conversion in template_fields(text, label):
        if not allow_item_field:
            raise ManifestError(
                f"{label} may not name fields on a global action;"
                " write a literal brace doubled"
            )
        if field not in allowed or spec or conversion:
            shown = " or ".join(f"{{{name}}}" for name in sorted(allowed))
            raise ManifestError(
                f"{label} names only {shown}; write a literal brace doubled"
            )
    return text


def parse_group(value: object, action: str, label: str) -> str | None:
    """*value* as a menu group label for a global or non-`run` item action, or None."""
    if value is None:
        return None
    if action == RUN:
        raise ManifestError(f"{label} is not for the {RUN} action")
    text = one_line(value, label)
    if len(text) > MAX_GROUP_LABEL:
        raise ManifestError(f"{label} is over {MAX_GROUP_LABEL} characters")
    return text


def parse_group_symbol(value: object, group: str | None, label: str) -> str | None:
    """*value* as a group's SF Symbol, allowed only when `group` is set."""
    if value is None:
        return None
    if group is None:
        raise ManifestError(f"{label} requires group")
    return parse_symbol(value, label)


def parse_subgroup(value: object, group: str | None, label: str) -> str | None:
    """*value* as a menu subgroup heading, allowed only when `group` is set."""
    if value is None:
        return None
    if group is None:
        raise ManifestError(f"{label} requires group")
    text = one_line(value, label)
    if len(text) > MAX_GROUP_LABEL:
        raise ManifestError(f"{label} is over {MAX_GROUP_LABEL} characters")
    return text


def _optional_bool(value: object, label: str) -> bool:
    """*value* as an optional boolean; False when absent or null."""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ManifestError(f"{label} must be true or false")
    return value


def parse_offer_without_record(value: object, label: str) -> bool:
    """*value* as an `offer_without_record` boolean; False when absent or null."""
    return _optional_bool(value, label)


def parse_requires_setting(value: object, *, is_item: bool, label: str) -> bool:
    """*value* as a `requires_setting` boolean; True when absent or null.

    Only global actions may set it to false so they stay runnable when a required
    setting is unset or unreadable.
    """
    if value is None:
        return True
    if not isinstance(value, bool):
        raise ManifestError(f"{label} must be true or false")
    if is_item:
        raise ManifestError(f"{label} is only for a global action")
    return value


def parse_scope(value: object, name: str, label: str) -> str:
    """*value* as `"item"` or `"global"`; null or absent is `"item"`; `run` must be item."""
    if value is None:
        return "item"
    if not isinstance(value, str) or value not in ("item", "global"):
        raise ManifestError(f"{label} must be one of item, global")
    if name == RUN and value == "global":
        raise ManifestError(f"{label} must be item")
    return value


@dataclass(frozen=True)
class ButtonFields:
    """An action's button, picker, confirmation, toolbar-group, and recordless-offer fields."""

    symbol: str | None
    again_label: str | None
    pick_file: FilePickSpec | None
    confirm: str | None
    group: str | None
    group_symbol: str | None
    offer_without_record: bool
    requires_setting: bool = True
    subgroup: str | None = None


def parse_button_fields(
    fields: Mapping[str, object], name: str, *, is_item: bool, label: str
) -> ButtonFields:
    """Parse an action's button, picker, confirm, group, recordless, and setting-gate fields."""
    pick_file = parse_pick_file(fields.get("pick_file"), f"{label}.pick_file")
    confirm = fields.get("confirm")
    group = parse_group(fields.get("group"), name, f"{label}.group")
    return ButtonFields(
        symbol=parse_symbol(fields.get("symbol"), f"{label}.symbol"),
        again_label=parse_again_label(
            fields.get("again_label"), name, f"{label}.again_label"
        ),
        pick_file=pick_file,
        confirm=None
        if confirm is None
        else parse_confirm(
            confirm,
            f"{label}.confirm",
            allow_item_field=is_item,
            allow_file_field=pick_file is not None,
        ),
        group=group,
        group_symbol=parse_group_symbol(
            fields.get("group_symbol"),
            group,
            f"{label}.group_symbol",
        ),
        offer_without_record=parse_offer_without_record(
            fields.get("offer_without_record"), f"{label}.offer_without_record"
        ),
        requires_setting=parse_requires_setting(
            fields.get("requires_setting"),
            is_item=is_item,
            label=f"{label}.requires_setting",
        ),
        subgroup=parse_subgroup(fields.get("subgroup"), group, f"{label}.subgroup"),
    )
