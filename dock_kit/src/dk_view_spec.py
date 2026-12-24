"""A dock manifest's window sections: `app`, `record` and `tracks`, parsed or refused.

The Dock app names no tool, so what it shows comes from these three optional sections:
`app` names the bundle, its icons, the window's help line, and its Choose button;
`record` finds a run's record folder in its stdout; `tracks` says where, inside that
record's JSON, each track's name, outcome and details live, as dotted paths, and which
tone each outcome is shown in.
Optionally, `tracks` also overrides an outcome by a field's value, says where a looked-at
track's reason is and how its line reads, adds a note per outcome, and says where a
track's changes and the run's own notes are; `app.cover` says where an item's cover
picture is, and by its flags where else the window shows it. The kit reads the record
only through these paths, never by a name in code. An action's `pictures`
(`parse_pictures`) name the images the window shows beside that cover, each with the
action whose button sits under it.

Entry point assumptions: imported with this folder on ``sys.path``; touches the file
system only to resolve and check the icon files `app` names (`parse_app`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    compile_pattern,
    is_one_path_part,
    json_object,
    nonempty_string,
    one_line,
    relative_path,
    template_fields,
    whole_number,
)

#: The tones an outcome may be shown in: finished well, nothing to do, worth a look.
TONES: Final = ("done", "quiet", "look")
#: The one group a record pattern holds: the record folder, relative to the item.
RECORD_GROUP: Final = "dir"
#: TONES as a refusal names them, with the Oxford comma: "done, quiet, or look".
_TONES_SHOWN: Final = f"{', '.join(TONES[:-1])}, or {TONES[-1]}"

_APP_REQUIRED: Final = frozenset({"display_name", "icon", "small_icon", "help_line"})
_APP_OPTIONAL: Final = frozenset({"menu_icon", "cover", "choose_label"})
_RECORD_KEYS: Final = frozenset({"pattern", "file"})
#: The record keys a manifest may leave out (or set to null).
_RECORD_OPTIONAL: Final = frozenset({"under_setting"})
_TRACKS_KEYS: Final = frozenset(
    {
        "schema",
        "list",
        "name",
        "outcome",
        "unreached",
        "details",
        "look_if_nonempty",
        "outcomes",
    }
)
_TRACKS_OPTIONAL: Final = frozenset(
    {"overrides", "reasons", "notes", "changes", "run_notes"}
)
_OVERRIDE_KEYS: Final = frozenset({"path", "equals", "outcome", "tone"})
_REASON_KEYS: Final = frozenset({"path", "text"})
_COVER_KEYS: Final = frozenset({"files", "embedded"})
_COVER_FLAGS: Final = frozenset(
    {"row_thumbnail", "show_on_finished", "show_squareness"}
)
#: How many overrides, and how many reasons, a `tracks` section may hold.
MAX_RULES: Final = 8
#: How many notes a `tracks` section may hold.
MAX_NOTES: Final = 32
#: How many cover file names `app.cover` may list.
MAX_COVER_FILES: Final = 16
_PICTURE_KEYS: Final = frozenset({"label", "files", "action"})
#: How many pictures an action may show, and how many paths each may try.
MAX_PICTURES: Final = 6
MAX_PICTURE_FILES: Final = 8
#: The longest caption over a picture: it sits over a picture drawn 160 points wide.
MAX_PICTURE_LABEL: Final = 40
#: The longest Choose button label: it is one toolbar button's title.
MAX_CHOOSE_LABEL: Final = 40
#: A reason placeholder: a lower-case key of the object its path reaches.
_PLACEHOLDER: Final = re.compile(r"[a-z_][a-z0-9_]*")
_SCHEMA_KEYS: Final = frozenset({"field", "equals"})
#: A dotted path inside a JSON object: identifier-like parts joined by dots.
_DOTTED: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
#: Characters a display name may not hold beyond a path part's: `:` is Finder's separator.
_DISPLAY_FORBIDDEN: Final = (":",)
#: The Unicode category of a control character (line breaks, escapes, NUL, DEL, C1).
#: Unicode categories refused in a display name: controls (Cc), and format characters
#: (Cf) such as a right-to-left override, which can make a bundle name read as another.
_CONTROL: Final = frozenset({"Cc", "Cf"})
#: Unicode's line and paragraph separators (U+2028, U+2029), which a one-line check of
#: carriage return and newline alone lets through.
_SEPARATORS: Final = frozenset({"Zl", "Zp"})
#: A details entry is a pair: a column title and a dotted path.
_DETAIL_PAIR: Final = 2


@dataclass(frozen=True)
class CoverSpec:
    """Where an item's cover is: file names tried in order, then the embedded picture."""

    files: tuple[str, ...]
    embedded: bool
    #: Whether each finished row of the list draws the cover beside its title.
    row_thumbnail: bool = False
    #: Whether a finished run's pane shows the cover, not only a running one's.
    show_on_finished: bool = False
    #: Whether an image's caption says how far off square it is.
    show_squareness: bool = False


@dataclass(frozen=True)
class PictureSpec:
    """An image beside the current cover, and the action whose button sits under it.

    *files* are paths below the item, tried in order; the first that exists wins.
    """

    label: str
    files: tuple[str, ...]
    action: str


@dataclass(frozen=True)
class AppSpec:
    """The installed app's names, icons, help line, and where an item's cover is.

    *choose_label* is the window's Choose button's title, or None for the app's own.
    """

    display_name: str
    icon: Path
    small_icon: Path
    menu_icon: Path | None
    help_line: str
    cover: CoverSpec | None = None
    choose_label: str | None = None


@dataclass(frozen=True)
class OutcomeOverride:
    """A track whose *path* holds the string *equals* is shown as *outcome*, in *tone*."""

    path: str
    equals: str
    outcome: str
    tone: str


@dataclass(frozen=True)
class ReasonSource:
    """Where a looked-at track's reason is (*path*), and the line it fills (*text*)."""

    path: str
    text: str


@dataclass(frozen=True)
class RecordSpec:
    """Where a run's record is: a folder its stdout names, and one file in it.

    The folder is relative to the item, or to the `folder` setting *under_setting*
    names when it is set (the manifest checks that the setting is declared).
    """

    pattern: re.Pattern[str]
    file: str
    under_setting: str | None = None


@dataclass(frozen=True)
class TracksSpec:
    """Where each track's fields live inside a run record, and each outcome's tone."""

    schema_field: str
    schema_value: int
    list_field: str
    name_field: str
    outcome_field: str
    unreached_field: str
    detail_fields: tuple[tuple[str, str], ...]
    look_if_nonempty: tuple[str, ...]
    outcomes: Mapping[str, str]
    overrides: tuple[OutcomeOverride, ...] = ()
    reasons: tuple[ReasonSource, ...] = ()
    notes: Mapping[str, str] = MappingProxyType({})
    #: Where a track's list of change lines is, inside the track.
    changes: str | None = None
    #: Where the run's own list of note lines is, inside the record.
    run_notes: str | None = None


# fuzz-target
def parse_app(value: object, tool_dir: Path) -> AppSpec:
    """*value* as an AppSpec, each icon a file inside *tool_dir*, the manifest's folder."""
    fields = json_object(value, "app")
    check_keys(fields, _APP_REQUIRED, _APP_OPTIONAL, "app")
    display_name = nonempty_string(fields["display_name"], "app.display_name")
    # It becomes a bundle's name and a plist string, where a control character has no
    # safe reading and a format character can disguise the name.
    if any(unicodedata.category(mark) in _CONTROL for mark in display_name):
        raise ManifestError(
            f"app.display_name holds a control character: {display_name!r}"
        )
    if not is_one_path_part(display_name) or any(
        mark in display_name for mark in _DISPLAY_FORBIDDEN
    ):
        raise ManifestError(
            f"app.display_name must be one path part with no colon: {display_name!r}"
        )
    menu_icon, cover = fields.get("menu_icon"), fields.get("cover")
    choose = fields.get("choose_label")
    return AppSpec(
        display_name=display_name,
        icon=_icon(fields["icon"], tool_dir, "app.icon"),
        small_icon=_icon(fields["small_icon"], tool_dir, "app.small_icon"),
        menu_icon=None
        if menu_icon is None
        else _icon(menu_icon, tool_dir, "app.menu_icon"),
        help_line=nonempty_string(fields["help_line"], "app.help_line"),
        cover=None if cover is None else _cover(cover),
        choose_label=None if choose is None else _choose_label(choose),
    )


def _choose_label(value: object) -> str:
    """*value* as a button title: one short line with no control or format character."""
    # Its own bound first, so a label past the shared one-line bound names this one.
    if len(nonempty_string(value, "app.choose_label")) > MAX_CHOOSE_LABEL:
        raise ManifestError(f"app.choose_label is over {MAX_CHOOSE_LABEL} characters")
    label = one_line(value, "app.choose_label")
    if any(unicodedata.category(mark) in _SEPARATORS for mark in label):
        raise ManifestError("app.choose_label holds a line break")
    if any(unicodedata.category(mark) in _CONTROL for mark in label):
        raise ManifestError(f"app.choose_label holds a control character: {label!r}")
    return label


def _cover(value: object) -> CoverSpec:
    """*value* as a CoverSpec: 1 to MAX_COVER_FILES plain file names, and its flags."""
    fields = json_object(value, "app.cover")
    check_keys(fields, _COVER_KEYS, _COVER_FLAGS, "app.cover")
    files = fields["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_COVER_FILES:
        raise ManifestError(
            f"app.cover.files must be a list of 1 to {MAX_COVER_FILES} file names"
        )
    names: list[str] = []
    for index, name in enumerate(files):
        label = f"app.cover.files[{index}]"
        if not is_one_path_part(nonempty_string(name, label)):
            raise ManifestError(f"{label} must be one plain file name: {name!r}")
        names.append(name)
    flags = {
        key: _flag(fields[key], f"app.cover.{key}")
        for key in sorted(_COVER_FLAGS)  # one order, so one refusal, every run
        if fields.get(key) is not None
    }
    embedded = _flag(fields["embedded"], "app.cover.embedded")
    return CoverSpec(tuple(names), embedded, **flags)


def _flag(value: object, label: str) -> bool:
    """*value* as true or false; a number is refused."""
    if not isinstance(value, bool):
        raise ManifestError(f"{label} must be true or false")
    return value


def parse_pictures(value: object, label: str) -> tuple[PictureSpec, ...]:
    """*value* as 1 to MAX_PICTURES PictureSpecs, each a caption, paths and an action.

    `null` reads as left out, none. The action is only checked to be a name here;
    `dk_action_offers` checks it is one the manifest declares and offers where the picture
    is shown.
    """
    if value is None:
        return ()
    return tuple(
        _picture(entry, where)
        for entry, where in bounded_list(value, MAX_PICTURES, label, "pictures")
    )


def _picture(value: object, label: str) -> PictureSpec:
    """*value* as one PictureSpec: a short caption, relative paths, an action name."""
    fields = json_object(value, label)
    check_keys(fields, _PICTURE_KEYS, frozenset(), label)
    caption = one_line(fields["label"], f"{label}.label")
    if len(caption) > MAX_PICTURE_LABEL:
        raise ManifestError(f"{label}.label is over {MAX_PICTURE_LABEL} characters")
    files = bounded_list(fields["files"], MAX_PICTURE_FILES, f"{label}.files", "paths")
    return PictureSpec(
        label=caption,
        files=tuple(relative_path(path, where) for path, where in files),
        action=nonempty_string(fields["action"], f"{label}.action"),
    )


def _icon(value: object, tool_dir: Path, label: str) -> Path:
    """*value* resolved against *tool_dir*, refused unless it is a file inside it."""
    relative = nonempty_string(value, label)
    if "\x00" in relative:
        raise ManifestError(f"{label} holds a NUL character")
    # Before 3.13, resolve() raises RuntimeError on a symlink loop and is_file() raises
    # OSError on a name too long; later versions answer False. Either is a refusal,
    # named by the error's type alone, since its text quotes the machine path.
    try:
        folder = tool_dir.resolve()
        path = (folder / relative).resolve()
        inside = path.is_relative_to(folder)
        is_file = inside and path.is_file()
    except (OSError, RuntimeError) as error:
        raise ManifestError(
            f"{label} cannot be resolved: {type(error).__name__}"
        ) from error
    if not inside:
        raise ManifestError(
            f"{label} must be inside the manifest's folder: {relative!r}"
        )
    if not is_file:
        raise ManifestError(f"{label} is not a file: {relative!r}")
    return path


# fuzz-target
def parse_record(value: object, label: str = "record") -> RecordSpec:
    """*value* as a RecordSpec: a pattern with one `dir` group and a plain file name.

    *label* names where it sits: `record`, or an action's own, `actions.<name>.record`.
    """
    fields = json_object(value, label)
    check_keys(fields, _RECORD_KEYS, _RECORD_OPTIONAL, label)
    pattern = compile_pattern(fields["pattern"], f"{label}.pattern")
    if pattern.groups != 1 or RECORD_GROUP not in pattern.groupindex:
        raise ManifestError(
            f"{label}.pattern must hold exactly one group, named {RECORD_GROUP}"
        )
    file = nonempty_string(fields["file"], f"{label}.file")
    if not is_one_path_part(file):
        raise ManifestError(f"{label}.file must be one plain file name: {file!r}")
    under = fields.get("under_setting")
    if under is not None:
        under = nonempty_string(under, f"{label}.under_setting")
    return RecordSpec(pattern, file, under)


# fuzz-target
def parse_tracks(value: object, label: str = "tracks") -> TracksSpec:
    """*value* as a TracksSpec: dotted paths into a record, and a tone per outcome.

    *label* names where it sits: `tracks`, or an action's own, `actions.<name>.tracks`.
    """
    fields = json_object(value, label)
    check_keys(fields, _TRACKS_KEYS, _TRACKS_OPTIONAL, label)
    schema = json_object(fields["schema"], f"{label}.schema")
    check_keys(schema, _SCHEMA_KEYS, frozenset(), f"{label}.schema")
    changes, run_notes = fields.get("changes"), fields.get("run_notes")
    return TracksSpec(
        schema_field=dotted_path(schema["field"], f"{label}.schema.field"),
        schema_value=whole_number(schema["equals"], f"{label}.schema.equals"),
        list_field=dotted_path(fields["list"], f"{label}.list"),
        name_field=dotted_path(fields["name"], f"{label}.name"),
        outcome_field=dotted_path(fields["outcome"], f"{label}.outcome"),
        unreached_field=dotted_path(fields["unreached"], f"{label}.unreached"),
        detail_fields=_details(fields["details"], f"{label}.details"),
        look_if_nonempty=_dotted_list(
            fields["look_if_nonempty"], f"{label}.look_if_nonempty"
        ),
        outcomes=_outcomes(fields["outcomes"], f"{label}.outcomes"),
        overrides=tuple(
            _override(entry, where)
            for entry, where in _capped(fields.get("overrides"), f"{label}.overrides")
        ),
        reasons=tuple(
            _reason(entry, where)
            for entry, where in _capped(fields.get("reasons"), f"{label}.reasons")
        ),
        notes=_notes(fields.get("notes"), f"{label}.notes"),
        changes=None if changes is None else dotted_path(changes, f"{label}.changes"),
        run_notes=None
        if run_notes is None
        else dotted_path(run_notes, f"{label}.run_notes"),
    )


def _capped(value: object, label: str) -> list[tuple[object, str]]:
    """*value* (absent reads as empty) as at most MAX_RULES (entry, label) pairs."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_RULES:
        raise ManifestError(f"{label} must be a list of at most {MAX_RULES}")
    return [(entry, f"{label}[{index}]") for index, entry in enumerate(value)]


def _override(value: object, label: str) -> OutcomeOverride:
    """*value* as an OutcomeOverride: a dotted path, a string, an outcome and a tone."""
    fields = json_object(value, label)
    check_keys(fields, _OVERRIDE_KEYS, frozenset(), label)
    equals = fields["equals"]
    if not isinstance(equals, str):
        raise ManifestError(f"{label}.equals must be a string")
    if fields["tone"] not in TONES:
        raise ManifestError(f"{label}.tone must be {_TONES_SHOWN}")
    return OutcomeOverride(
        path=dotted_path(fields["path"], f"{label}.path"),
        equals=equals,
        outcome=nonempty_string(fields["outcome"], f"{label}.outcome"),
        tone=str(fields["tone"]),
    )


def _reason(value: object, label: str) -> ReasonSource:
    """*value* as a ReasonSource: a dotted path and a one-line template of plain names."""
    fields = json_object(value, label)
    check_keys(fields, _REASON_KEYS, frozenset(), label)
    text = one_line(fields["text"], f"{label}.text")
    for field, spec, conversion in template_fields(text, f"{label}.text"):
        # A format spec, a conversion, or an attribute or index would let the template
        # reach past the one key it names; the app fills only plain names.
        if spec or conversion or _PLACEHOLDER.fullmatch(field) is None:
            raise ManifestError(
                f"{label}.text placeholders must be {{name}} in lower case: {field!r}"
            )
    return ReasonSource(path=dotted_path(fields["path"], f"{label}.path"), text=text)


def _notes(value: object, label: str) -> Mapping[str, str]:
    """*value* (absent reads as empty) as outcome value to one line of text."""
    if value is None:
        return MappingProxyType({})
    fields = json_object(value, label)
    if len(fields) > MAX_NOTES:
        raise ManifestError(f"{label} must hold at most {MAX_NOTES} entries")
    return MappingProxyType(
        {
            outcome: one_line(note, f"{label}.{outcome}")
            for outcome, note in fields.items()
        }
    )


def dotted_path(value: object, label: str) -> str:
    """*value* as a dotted path of identifier-like parts."""
    if not isinstance(value, str):
        raise ManifestError(f"{label} must be a string")
    if _DOTTED.fullmatch(value) is None:
        raise ManifestError(f"{label} is not a dotted path: {value!r}")
    return value


def _dotted_list(value: object, label: str) -> tuple[str, ...]:
    """*value* as a list of dotted paths."""
    if not isinstance(value, list):
        raise ManifestError(f"{label} must be a list of dotted paths")
    return tuple(dotted_path(path, f"{label} path") for path in value)


def _details(value: object, label: str) -> tuple[tuple[str, str], ...]:
    """*value* as (column title, dotted path) pairs."""
    if not isinstance(value, list):
        raise ManifestError(f"{label} must be a list of [title, path] pairs")
    pairs: list[tuple[str, str]] = []
    for entry in value:
        if (
            not isinstance(entry, list)
            or len(entry) != _DETAIL_PAIR
            or not isinstance(entry[0], str)
        ):
            raise ManifestError(
                f"{label} entry must be a [title, path] pair: {entry!r}"
            )
        title = nonempty_string(entry[0], f"{label} title")
        pairs.append((title, dotted_path(entry[1], f"{label} path")))
    return tuple(pairs)


def _outcomes(value: object, label: str) -> Mapping[str, str]:
    """*value* as outcome value to tone, each tone one of TONES."""
    fields = json_object(value, label)
    for outcome, tone in fields.items():
        if tone not in TONES:
            raise ManifestError(f"{label}.{outcome}: tone must be {_TONES_SHOWN}")
    return MappingProxyType({outcome: str(tone) for outcome, tone in fields.items()})
