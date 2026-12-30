"""A dock manifest: the one tool-specific input the kit reads, loaded and refused.

The kit knows nothing about the tool it runs. Everything tool-specific (its name, the
Quick Action's title, what it accepts, the actions it runs per item, and the sections the
Dock app's window reads) comes from one JSON file the tool ships, read here into a frozen
`Manifest`. A manifest the loader cannot trust is a `ManifestError` naming the problem,
never a partial manifest.

The actions, their commands and their placeholders are `dk_actions`'; the `app`, `record`
and `tracks` sections are `dk_view_spec`'s; `media` is `dk_media_callouts`'; the shared
validators, `ManifestError` and `SummarySpec` are `dk_manifest_fields`', the last two
re-exported here. `Manifest.command`,
`timeout_seconds`, `summary` and `undo` read the `run` and `undo` actions, so a Phase 1
caller keeps working whichever shape the manifest has. The optional `settings` and
`collapsed_groups` are `dk_settings_spec`'s; a manifest that declares settings must hold
`{settings}` in its `run` command, and one that declares none may hold it nowhere. A
`record` (the top-level one or an action's own) whose `under_setting` names a key must name
a declared, required `folder` setting. `accepts` is `dk_accepts`'s.

Entry point assumptions: imported with this folder on ``sys.path``; reads no environment,
and touches the file system only to read the manifest, to check that each icon file it
names is a file inside its folder without opening it (`load_manifest`), and to ask what
kind of item a path is (`accepts_item`).
"""

from __future__ import annotations

import json
import os
import re
import string
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dk_accepts import Accepts, check_library_setting, parse_accepts
from dk_actions import (
    ITEM_PLACEHOLDER,
    PYTHON_PLACEHOLDER,
    PYTHON_ROLE_DEFAULT,
    RELATIVE_PREFIXES,
    RUN,
    UNDO,
    Action,
    parse_actions,
)
from dk_argv import action_argv
from dk_manifest_fields import (
    COUNT_WORD_SEPARATOR,
    ManifestError,
    SummarySpec,
    check_keys,
    count_words,
    is_one_path_part,
    json_object,
    nonempty_string,
)
from dk_media_callouts import MediaSpec, parse_media
from dk_secrets_spec import SecretSpec, parse_secrets
from dk_settings_spec import (
    SETTINGS_PLACEHOLDER,
    SettingSpec,
    group_titles,
    parse_collapsed,
    parse_settings,
)
from dk_toml_switches import TomlSwitchSpec, parse_toml_switches
from dk_view_spec import (
    AppSpec,
    RecordSpec,
    TracksSpec,
    parse_app,
    parse_record,
    parse_tracks,
)

__all__ = [
    "COUNT_WORD_SEPARATOR",
    "ITEM_PLACEHOLDER",
    "MAX_MANIFEST_BYTES",
    "PYTHON_PLACEHOLDER",
    "RELATIVE_PREFIXES",
    "Accepts",
    "Manifest",
    "ManifestError",
    "SummarySpec",
    "accepts_item",
    "count_words",
    "fill_template",
    "item_argv",
    "load_manifest",
    "parse_manifest",
    "render_summary",
    "summary_values",
]

#: The largest manifest read; a bigger file is refused before it is parsed.
MAX_MANIFEST_BYTES: Final = 64 * 1024

_REQUIRED_KEYS: Final = frozenset({"name", "action_title", "accepts"})
#: Phase 1's command keys, or `actions`, and the window's three sections; `dk_actions`
#: decides which command keys a manifest must hold.
_OPTIONAL_KEYS: Final = frozenset(
    {
        "command",
        "timeout_seconds",
        "summary",
        "undo",
        "actions",
        "app",
        "record",
        "tracks",
        "media",
        "settings",
        "collapsed_groups",
        "secrets",
        "toml_switches",
    }
)
#: A name the app's bundle id and URL scheme can carry, required when `app` is present:
#: it starts with a letter because a URL scheme must (RFC 3986).
_APP_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")


@dataclass(frozen=True)
class Manifest:
    """A loaded, validated manifest."""

    name: str
    action_title: str
    accepts: Accepts
    tool_dir: Path
    actions: Mapping[str, Action]
    app: AppSpec | None
    record: RecordSpec | None
    tracks: TracksSpec | None
    #: The tool's declared settings, in declaration order; none for most tools.
    settings: tuple[SettingSpec, ...] = ()
    #: The settings groups the Settings window opens collapsed.
    collapsed_groups: tuple[str, ...] = ()
    #: The tool's declared secrets, in declaration order; none for most tools.
    secrets: tuple[SecretSpec, ...] = ()
    #: The tool's declared TOML boolean switches, in declaration order; none for most tools.
    toml_switches: tuple[TomlSwitchSpec, ...] = ()
    #: Where a run record names its before and after images; an action's own wins.
    media: MediaSpec | None = None

    @property
    def command(self) -> tuple[str, ...]:
        """The `run` action's command template."""
        return self.actions[RUN].command

    @property
    def timeout_seconds(self) -> float:
        """The `run` action's time limit."""
        return self.actions[RUN].timeout_seconds

    @property
    def summary(self) -> SummarySpec:
        """The `run` action's summary rule."""
        return self.actions[RUN].summary

    def record_for(self, action: str) -> RecordSpec | None:
        """The record rule *action*'s runs keep: its own, else the manifest's."""
        named = self.actions.get(action)
        own = None if named is None else named.record
        return own or self.record

    @property
    def undo(self) -> tuple[str, ...] | None:
        """The `undo` action's command template, or None when there is no undo."""
        undo = self.actions.get(UNDO)
        return None if undo is None else undo.command


# fuzz-target
def load_manifest(path: Path) -> Manifest:
    """Read, parse and validate the manifest at *path*.

    Raises ManifestError for an unreadable, oversized, non-JSON or invalid file. The
    manifest's folder becomes `Manifest.tool_dir`.
    """
    document = _read_document(path)
    return parse_manifest(document, path.resolve().parent)


def _read_document(path: Path) -> object:
    """The JSON value in *path*, read no further than the size cap allows."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
    except OSError as error:
        raise ManifestError(f"cannot read the manifest: {error}") from error
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ManifestError(f"the manifest is larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        return json.loads(raw.decode("utf-8"))
    # ValueError covers JSONDecodeError, UnicodeDecodeError and an integer literal past
    # the interpreter's digit limit; RecursionError is nesting deeper than the parser's
    # stack, which the size cap alone does not prevent.
    except (ValueError, RecursionError) as error:
        raise ManifestError(f"the manifest is not valid JSON: {error}") from error


# fuzz-target
def parse_manifest(document: object, tool_dir: Path) -> Manifest:
    """Validate an already-parsed *document* into a Manifest rooted at *tool_dir*.

    A relative *tool_dir* is made absolute against the current folder here, so the argv
    parts `item_argv` resolves against it are always absolute paths.
    """
    fields = json_object(document, "the manifest")
    check_keys(fields, _REQUIRED_KEYS, _OPTIONAL_KEYS, "the manifest")
    name = _name(fields["name"])
    absolute_dir = Path(os.path.abspath(tool_dir))
    app = fields.get("app")
    if app is not None and _APP_NAME.fullmatch(name) is None:
        raise ManifestError(
            f"with an app, name must match {_APP_NAME.pattern}: {name!r}"
        )
    record, tracks = fields.get("record"), fields.get("tracks")
    actions = parse_actions(fields)
    settings, collapsed = _settings(fields, actions)
    declared_secrets = fields.get("secrets")
    secrets = () if declared_secrets is None else parse_secrets(declared_secrets)
    declared_switches = fields.get("toml_switches")
    toml_switches = (
        () if declared_switches is None else parse_toml_switches(declared_switches)
    )
    _check_secret_switch_conflicts(secrets, toml_switches)
    top_record = None if record is None else parse_record(record)
    _check_under_settings(top_record, actions, settings)
    accepts = parse_accepts(fields["accepts"])
    check_library_setting(accepts, settings)
    return Manifest(
        name=name,
        action_title=nonempty_string(fields["action_title"], "action_title"),
        accepts=accepts,
        tool_dir=absolute_dir,
        actions=actions,
        app=None if app is None else parse_app(app, absolute_dir),
        record=top_record,
        tracks=None if tracks is None else parse_tracks(tracks),
        settings=settings,
        collapsed_groups=collapsed,
        secrets=secrets,
        toml_switches=toml_switches,
        media=parse_media(fields.get("media"), "media"),
    )


def _settings(
    fields: Mapping[str, object], actions: Mapping[str, Action]
) -> tuple[tuple[SettingSpec, ...], tuple[str, ...]]:
    """The declared settings and collapsed groups, each command's `{settings}` checked.

    A `null` reads as left out, as the window's sections do.
    """
    declared, collapsed = fields.get("settings"), fields.get("collapsed_groups")
    settings = () if declared is None else parse_settings(declared)
    groups = (
        () if collapsed is None else parse_collapsed(collapsed, group_titles(settings))
    )
    for name, action in actions.items():
        label = _command_label(fields, name)
        uses = SETTINGS_PLACEHOLDER in action.command
        if settings and name == RUN and not uses:
            raise ManifestError(
                f"{label} must hold {SETTINGS_PLACEHOLDER} when settings are declared"
            )
        if uses and not settings:
            raise ManifestError(
                f"{label}: {SETTINGS_PLACEHOLDER} needs declared settings"
            )
    return settings, groups


def _check_secret_switch_conflicts(
    secrets: Sequence[SecretSpec], toml_switches: Sequence[TomlSwitchSpec]
) -> None:
    """Refuse target-format or (target, section, key) collisions across secrets and switches."""
    secret_formats = {spec.target: spec.format for spec in secrets}
    secret_toml_keys = {
        (spec.target, spec.section, spec.key)
        for spec in secrets
        if spec.format == "toml_key"
    }
    for index, switch in enumerate(toml_switches):
        fmt = secret_formats.get(switch.target)
        if fmt is not None and fmt != "toml_key":
            raise ManifestError(
                f"toml_switches[{index}].target conflicts with {fmt} secret: {switch.target!r}"
            )
        if (switch.target, switch.section, switch.key) in secret_toml_keys:
            raise ManifestError(
                f"toml_switches[{index}] conflicts with secret {switch.section}.{switch.key}"
                f" in {switch.target!r}"
            )


def _check_under_settings(
    record: RecordSpec | None,
    actions: Mapping[str, Action],
    settings: Sequence[SettingSpec],
) -> None:
    """Refuse a record whose `under_setting` names no declared, required `folder` setting."""
    declared = {spec.key: spec for spec in settings}
    rules = [("record", record)] + [
        (f"actions.{name}.record", action.record) for name, action in actions.items()
    ]
    for label, rule in rules:
        key = None if rule is None else rule.under_setting
        if key is None:
            continue
        spec = declared.get(key)
        if spec is None:
            raise ManifestError(f"{label}.under_setting names no setting: {key}")
        if spec.kind != "folder":
            raise ManifestError(
                f"{label}.under_setting names a {spec.kind} setting, not a folder: {key}"
            )
        if not spec.required:
            # Blank, the record would be read under the item, not where the tool wrote it.
            raise ManifestError(
                f"{label}.under_setting names a setting that is not required: {key}"
            )


def _command_label(fields: Mapping[str, object], name: str) -> str:
    """The label *name*'s command was parsed under: `actions.<name>.command`, or Phase 1's."""
    if fields.get("actions") is not None:
        return f"actions.{name}.command"
    return "command" if name == RUN else name


def _name(value: object) -> str:
    """*value* as a name that is one path part, so a folder named by it stays put."""
    name = nonempty_string(value, "name")
    if not is_one_path_part(name):
        raise ManifestError(f"name must be one path part: {name!r}")
    return name


def item_argv(
    manifest: Manifest,
    item: Path,
    python: str,
    *,
    action: str = RUN,
    settings: Sequence[str] = (),
) -> list[str]:
    """*action*'s command for *item*, with *python* as the `{python}` interpreter.

    *settings* are the parts `{settings}` stands for (`dk_argv.action_argv`). Raises
    ManifestError when the command names an interpreter role other than `{python}`, and
    KeyError when the manifest declares no *action*.
    """
    return action_argv(
        manifest.actions[action],
        manifest.tool_dir,
        item,
        {PYTHON_ROLE_DEFAULT: python},
        settings,
    )


def accepts_item(manifest: Manifest, item: Path) -> bool:
    """Whether *item* is a folder or a file the manifest's tool takes."""
    if item.is_dir():
        return manifest.accepts.folders
    if item.is_file():
        lowered = item.name.lower()
        return any(lowered.endswith(ext) for ext in manifest.accepts.extensions)
    return False


def render_summary(
    manifest: Manifest,
    stdout: str,
    exit_code: int,
    *,
    reason: str | None = None,
    action: str = RUN,
) -> str:
    """The one-line summary of an *action* run that printed *stdout* and exited *exit_code*.

    The pattern and template are *action*'s summary rule's. The template is filled
    from the last stdout line the pattern matches; a non-zero exit is appended as
    ", exit N". With no usable match it is "finished (exit 0)"; for a non-zero exit it
    is "failed: <reason>" when the caller gives the tool's *reason*, else
    "failed (exit N)".
    """
    filled = _fill_from_last_match(manifest.actions[action].summary, stdout)
    if filled is not None:
        return filled if exit_code == 0 else f"{filled}, exit {exit_code}"
    if exit_code == 0:
        return "finished (exit 0)"
    return f"failed: {reason}" if reason else f"failed (exit {exit_code})"


def summary_values(
    manifest: Manifest, stdout: str, *, action: str = RUN
) -> dict[str, str]:
    """The named groups and sums *action*'s summary was filled from, as strings.

    Read from the last stdout line the summary pattern matches; empty when no line
    matches or a summed group is not a whole number, as the summary itself then is.
    """
    return _last_match_values(manifest.actions[action].summary, stdout) or {}


def _fill_from_last_match(spec: SummarySpec, stdout: str) -> str | None:
    """The template filled from the last matching line, or None when none is usable."""
    values = _last_match_values(spec, stdout)
    return None if values is None else fill_template(spec.template, values)


def _last_match_values(spec: SummarySpec, stdout: str) -> dict[str, str] | None:
    """The last matching line's groups and *spec*'s sums, or None when none is usable."""
    lines = (line.removesuffix("\r") for line in stdout.split("\n"))
    matches = [m for m in map(spec.pattern.search, lines) if m]
    if not matches:
        return None
    # A group that took no part reads as its default, so a sum adds the default too.
    values = {
        name: spec.defaults.get(name, "") if text is None else text
        for name, text in matches[-1].groupdict().items()
    }
    try:
        for name, members in spec.sums.items():
            values[name] = str(sum(int(values[member]) for member in members))
    except ValueError:
        # A summed group that matched something other than a whole number: no count to show.
        return None
    return values


# fuzz-target
def fill_template(template: str, values: Mapping[str, str]) -> str:
    """*template* with each field filled from *values*, a validated template's names.

    ``{name}`` is the value itself; ``{name:singular|plural}`` is the singular word when
    the value is the number 1 and the plural word otherwise (text that is no number
    included), never the number.
    """
    parts: list[str] = []
    for literal, field, spec, _conversion in string.Formatter().parse(template):
        parts.append(literal)
        if field is None:
            continue
        value = values[field]
        words = count_words(spec) if spec else None
        parts.append(value if words is None else _pick_word(value, words))
    return "".join(parts)


def _pick_word(value: str, words: tuple[str, str]) -> str:
    """The singular of *words* when *value* is the number 1, else the plural."""
    try:
        count = int(value)
    except ValueError:
        return words[1]
    return words[0] if count == 1 else words[1]
