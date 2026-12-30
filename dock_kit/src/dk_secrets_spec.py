"""A manifest's declared secrets: where the Dock app's Settings sheet saves credentials.

A manifest may hold a top-level `secrets` list, each entry one credential the tool needs:
its `id`, the Settings label (`label`), optional `help`, the `target` path under `~/`
(no `..` traversal, no absolute path outside `~/`), and `format`:

- `raw`: the secret value alone (mode 0600).
- `env`: a `<env_key>="<value>"` line in a dotenv-style file (`env_key` required).
- `toml_key`: a `<key> = "<value>"` entry in a TOML file (`key` required; optional
  `section` table header such as `provider.api`).

The values themselves never enter `dock-app.json` or any status document; only the
declarations are baked into the signed `dock-app.json` so the app knows which targets it
is allowed to write.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, cast, get_args

from dk_manifest_fields import (
    ManifestError,
    bounded_list,
    check_keys,
    json_object,
    one_line,
    relative_path,
)

SecretFormat = Literal["raw", "env", "toml_key"]

#: The most secrets one manifest declares.
MAX_SECRETS: Final = 32
#: The longest secret label, matching settings labels.
MAX_LABEL: Final = 80
#: The longest dotted TOML section path.
MAX_SECTION: Final = 120
#: The required prefix for every secret target path.
HOME_PREFIX: Final = "~/"
#: A secret's id: lowercase identifier, matching setting keys.
_ID_RULE: Final = "[a-z][a-z0-9_]{0,39}"
_ID: Final = re.compile(_ID_RULE)
#: A POSIX-style environment variable key for `env` secrets.
_ENV_KEY_RULE: Final = "[A-Za-z_][A-Za-z0-9_]{0,63}"
_ENV_KEY: Final = re.compile(_ENV_KEY_RULE)
#: A bare TOML key name for `toml_key` secrets.
_TOML_KEY_RULE: Final = "[A-Za-z0-9_-]{1,64}"
_TOML_KEY: Final = re.compile(_TOML_KEY_RULE)
#: One segment of a dotted TOML section header.
_TOML_SECTION_PART: Final = re.compile(r"[A-Za-z0-9_-]{1,40}")
_FORMATS: Final = frozenset(get_args(SecretFormat))
_REQUIRED_KEYS: Final = frozenset({"id", "label", "target", "format"})
_OPTIONAL_KEYS: Final = frozenset({"help", "env_key", "section", "key"})
#: Format-specific keys mapped to the format that owns them.
_FORMAT_KEYS: Final[Mapping[str, tuple[SecretFormat, str]]] = {
    "env_key": ("env", "an env"),
    "section": ("toml_key", "a toml_key"),
    "key": ("toml_key", "a toml_key"),
}


@dataclass(frozen=True)
class SecretSpec:
    """One declared secret, validated."""

    id: str
    label: str
    target: str
    format: SecretFormat
    help: str | None = None
    env_key: str | None = None
    section: str | None = None
    key: str | None = None


# fuzz-target
def parse_secrets(value: object, label: str = "secrets") -> tuple[SecretSpec, ...]:
    """*value*, a manifest's `secrets` list, as SecretSpecs in declaration order.

    Raises ManifestError naming the entry (``secrets[<i>]``) and the rule it breaks.
    """
    specs: list[SecretSpec] = []
    target_formats: dict[str, SecretFormat] = {}
    raw_targets: set[str] = set()
    env_keys: set[tuple[str, str]] = set()
    toml_keys: set[tuple[str, str | None, str]] = set()
    for entry, entry_label in bounded_list(value, MAX_SECRETS, label, "secrets"):
        spec = _secret(entry, entry_label)
        if any(spec.id == seen.id for seen in specs):
            raise ManifestError(f"{entry_label}.id repeats {spec.id!r}")
        existing_fmt = target_formats.get(spec.target)
        if existing_fmt is not None and existing_fmt != spec.format:
            raise ManifestError(
                f"{entry_label}.target conflicts with {existing_fmt} format: {spec.target!r}"
            )
        target_formats[spec.target] = spec.format
        if spec.format == "raw":
            if spec.target in raw_targets:
                raise ManifestError(
                    f"{entry_label}.target repeats raw target {spec.target!r}"
                )
            raw_targets.add(spec.target)
        elif spec.format == "env":
            assert spec.env_key is not None
            pair = (spec.target, spec.env_key)
            if pair in env_keys:
                raise ManifestError(
                    f"{entry_label} repeats env key {spec.env_key!r} in {spec.target!r}"
                )
            env_keys.add(pair)
        else:
            assert spec.key is not None
            triple = (spec.target, spec.section, spec.key)
            if triple in toml_keys:
                raise ManifestError(
                    f"{entry_label} repeats toml key {spec.key!r} in {spec.target!r}"
                )
            toml_keys.add(triple)
        specs.append(spec)
    return tuple(specs)


def _secret(value: object, label: str) -> SecretSpec:
    """*value* as one SecretSpec, format-specific keys checked before fields."""
    fields = json_object(value, label)
    check_keys(fields, _REQUIRED_KEYS, _OPTIONAL_KEYS, label)
    secret_id = _secret_id(fields["id"], f"{label}.id")
    fmt = _format(fields["format"], f"{label}.format")
    for name, (owner, article) in _FORMAT_KEYS.items():
        if fields.get(name) is not None and owner != fmt:
            raise ManifestError(f"{label}.{name} is only for {article} secret")
    help_value = fields.get("help")
    return SecretSpec(
        id=secret_id,
        label=_label(fields["label"], f"{label}.label"),
        target=_target(fields["target"], f"{label}.target"),
        format=fmt,
        help=None if help_value is None else one_line(help_value, f"{label}.help"),
        env_key=(
            _env_key(fields.get("env_key"), f"{label}.env_key")
            if fmt == "env"
            else None
        ),
        section=(
            _toml_section(fields.get("section"), f"{label}.section")
            if fmt == "toml_key"
            else None
        ),
        key=(
            _toml_key(fields.get("key"), f"{label}.key") if fmt == "toml_key" else None
        ),
    )


def _secret_id(value: object, label: str) -> str:
    """*value* as a secret id matching `_ID_RULE`."""
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ManifestError(f"{label} must match {_ID_RULE}: {value!r}")
    return value


def _label(value: object, label: str) -> str:
    """*value* as a nonempty one-line label of at most MAX_LABEL characters."""
    text = one_line(value, label)
    if len(text) > MAX_LABEL:
        raise ManifestError(f"{label} is over {MAX_LABEL} characters")
    return text


def _format(value: object, label: str) -> SecretFormat:
    """*value* as one of the supported secret file formats."""
    if not isinstance(value, str) or value not in _FORMATS:
        raise ManifestError(f"{label} must be one of {', '.join(sorted(_FORMATS))}")
    return cast("SecretFormat", value)


def _target(value: object, label: str) -> str:
    """*value* as a `~/...` path with no `..` traversal or unsafe path marks."""
    if not isinstance(value, str) or not value.startswith(HOME_PREFIX):
        raise ManifestError(
            f"{label} must start with {HOME_PREFIX!r} and stay under the home folder"
        )
    suffix = value.removeprefix(HOME_PREFIX)
    return HOME_PREFIX + relative_path(suffix, label)


def _env_key(value: object, label: str) -> str:
    """*value* as a POSIX environment variable key."""
    if not isinstance(value, str) or _ENV_KEY.fullmatch(value) is None:
        raise ManifestError(f"{label} must match {_ENV_KEY_RULE}: {value!r}")
    return value


def _toml_key(value: object, label: str) -> str:
    """*value* as a bare TOML key name."""
    if not isinstance(value, str) or _TOML_KEY.fullmatch(value) is None:
        raise ManifestError(f"{label} must match {_TOML_KEY_RULE}: {value!r}")
    return value


def _toml_section(value: object, label: str) -> str | None:
    """*value* as an optional dotted TOML section name; None when omitted or null."""
    if value is None:
        return None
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


def secret_document(spec: SecretSpec) -> dict[str, object]:
    """*spec* as the manifest spelled it, for the sealed ``dock-app.json``."""
    document: dict[str, object] = {
        "id": spec.id,
        "label": spec.label,
        "target": spec.target,
        "format": spec.format,
    }
    optional: dict[str, object | None] = {
        "help": spec.help,
        "env_key": spec.env_key,
        "section": spec.section,
        "key": spec.key,
    }
    document.update({key: item for key, item in optional.items() if item is not None})
    return document
