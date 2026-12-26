"""The manifest's ``secrets`` and ``doctor_action`` rules and baking helpers.

Kept beside `pak_manifest_extra` so every manifest module stays well under the file-length
cap. Imports only `pak_manifest_extra`'s shared error and shape helpers, never `pak_manifest`.

- ``secrets``: optional list of up to 16 declared secret targets under ``~/`` that the Swift
  app collects through a native secure sheet and writes atomically with user-only permissions
  (``0600`` by default, or ``0400``). Secret values never enter JavaScript or HTML.
- ``doctor_action``: optional action name referencing one declared key in ``actions``; when
  present, the Swift app exposes a native ``Preflight / Doctor…`` menu item in the app menu.

Entry point assumptions: imported with this folder on ``sys.path``; reads no environment and
never touches the file system.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from pak_manifest_extra import ManifestError, check_keys, json_object

__all__ = [
    "ALLOWED_SECRET_MODES",
    "DEFAULT_SECRET_MODE",
    "MAX_SECRETS",
    "MAX_SECRET_HELP",
    "MAX_SECRET_LABEL",
    "SecretSpec",
    "baked_secrets",
    "describe_secrets",
    "parse_doctor_action",
    "parse_secrets",
]

#: The most secrets a manifest may declare.
MAX_SECRETS: Final = 16
#: The longest secret label and help text accepted.
MAX_SECRET_LABEL: Final = 80
MAX_SECRET_HELP: Final = 400
#: Default POSIX file mode for a stored secret (user read/write only).
DEFAULT_SECRET_MODE: Final = 0o600
#: Allowed user-only, non-executable readable modes for a stored secret.
ALLOWED_SECRET_MODES: Final = frozenset({0o400, 0o600})

_SECRET_ID: Final = re.compile(r"[a-z][a-z0-9-]{0,31}")
# prose: ignore[review-tag] ASCII env-var regex
_ENV_KEY: Final = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_OCTAL_MODE: Final = re.compile(r"0[0-7]{3}")
_HOME_PREFIX: Final = "~/"
_SECRET_REQUIRED: Final = frozenset({"id", "label", "target"})
_SECRET_OPTIONAL: Final = frozenset({"help", "env_key", "mode"})
_REFUSED_CATEGORIES: Final = frozenset({"Cc", "Cf"})
_DOT_PARTS: Final = frozenset({".", ".."})
_NAME_FORM: Final[Literal["NFC"]] = "NFC"


@dataclass(frozen=True)
class SecretSpec:
    """One manifest-declared secret stored under the user's home folder."""

    id: str
    label: str
    target: str
    help: str = ""
    env_key: str | None = None
    mode: int = DEFAULT_SECRET_MODE


def parse_secrets(value: object) -> tuple[SecretSpec, ...]:
    """``secrets``: at most 16 declared secrets, with unique ids and unique ``~/`` targets."""
    if not isinstance(value, list):
        raise ManifestError("secrets must be a list of secret entries")
    if len(value) > MAX_SECRETS:
        raise ManifestError(f"secrets may hold at most {MAX_SECRETS} entries")
    specs = tuple(_secret(entry, f"secrets[{n}]") for n, entry in enumerate(value))
    seen_ids: set[str] = set()
    seen_targets: set[str] = set()
    for spec in specs:
        if spec.id in seen_ids:
            raise ManifestError(f"secrets names id {spec.id!r} twice")
        seen_ids.add(spec.id)
        folded = _folded(spec.target)
        if folded in seen_targets:
            raise ManifestError(
                f"secrets names target {spec.target!r} twice (ignoring case or form)"
            )
        seen_targets.add(folded)
    return specs


def parse_doctor_action(value: object, actions: Mapping[str, object]) -> str | None:
    """``doctor_action``: optional action name that must exist in *actions*."""
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ManifestError("doctor_action must be a nonempty action name or null")
    if value not in actions:
        raise ManifestError(
            f"doctor_action {value!r} does not name a declared action in actions"
        )
    return value


def baked_secrets(secrets: tuple[SecretSpec, ...]) -> list[dict[str, object]]:
    """Serialize *secrets* for ``page-app.json``."""
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "help": spec.help,
            "target": spec.target,
            "env_key": spec.env_key,
            "mode": spec.mode,
        }
        for spec in secrets
    ]


def describe_secrets(
    secrets: tuple[SecretSpec, ...], doctor_action: str | None
) -> list[str]:
    """Optional ``check-manifest`` report lines for *doctor_action* and *secrets*."""
    lines: list[str] = []
    if doctor_action is not None:
        lines.append(f"doctor action: {doctor_action}")
    if secrets:
        lines.append("secrets:")
        for spec in secrets:
            lines.append(f"  {spec.id}: {spec.target} (mode {spec.mode:04o})")
    return lines


def _secret(value: object, where: str) -> SecretSpec:
    """Validate one secret entry."""
    entry = json_object(value, where)
    check_keys(entry, _SECRET_REQUIRED, _SECRET_OPTIONAL, where)
    secret_id = entry["id"]
    if not isinstance(secret_id, str) or _SECRET_ID.fullmatch(secret_id) is None:
        raise ManifestError(
            f"{where}.id must match {_SECRET_ID.pattern}: {secret_id!r}"
        )
    label = _label(entry["label"], f"{where}.label")
    help_text = _help(entry.get("help", ""), f"{where}.help")
    target = _target(entry["target"], f"{where}.target")
    env_key = _env_key(entry.get("env_key"), f"{where}.env_key")
    mode = _mode(entry.get("mode", DEFAULT_SECRET_MODE), f"{where}.mode")
    return SecretSpec(
        id=secret_id,
        label=label,
        target=target,
        help=help_text,
        env_key=env_key,
        mode=mode,
    )


def _label(value: object, where: str) -> str:
    """Validate a secret label: 1..80 characters, not blank, no Cc/Cf."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= MAX_SECRET_LABEL
        or not value.strip()
        or any(unicodedata.category(ch) in _REFUSED_CATEGORIES for ch in value)
    ):
        raise ManifestError(
            f"{where} must be 1 to {MAX_SECRET_LABEL} non-blank characters, none a "
            "control or format character"
        )
    return value


def _help(value: object, where: str) -> str:
    """Validate optional secret help text: 0..400 characters, no Cc/Cf except newline."""
    if (
        not isinstance(value, str)
        or len(value) > MAX_SECRET_HELP
        or any(
            ch != "\n" and unicodedata.category(ch) in _REFUSED_CATEGORIES
            for ch in value
        )
    ):
        raise ManifestError(
            f"{where} must be at most {MAX_SECRET_HELP} characters, no control or "
            "format character except newline"
        )
    return value


def _target(value: object, where: str) -> str:
    """Validate a secret target: ``~/`` followed by a clean relative path under home."""
    if not isinstance(value, str) or not value.startswith(_HOME_PREFIX):
        raise ManifestError(f"{where} must start with {_HOME_PREFIX}: {value!r}")
    rest = value.removeprefix(_HOME_PREFIX)
    parts = rest.split("/")
    if (
        not rest
        or "\\" in rest
        or any(part in _DOT_PARTS or not part for part in parts)
        or any(unicodedata.category(ch) in _REFUSED_CATEGORIES for ch in rest)
    ):
        raise ManifestError(
            f"{where} must be a plain relative path under {_HOME_PREFIX} with no .. "
            f"or control characters: {value!r}"
        )
    return value


def _env_key(value: object, where: str) -> str | None:
    """Validate optional ``env_key``: ``None`` or an ASCII uppercase identifier (1..64 chars)."""
    if value is None:
        return None
    if not isinstance(value, str) or _ENV_KEY.fullmatch(value) is None:
        raise ManifestError(f"{where} must match {_ENV_KEY.pattern}: {value!r}")
    return value


def _mode(value: object, where: str) -> int:
    """Validate optional ``mode``: octal string ``0600``/``0400`` or matching int."""
    parsed: int
    if isinstance(value, str):
        if _OCTAL_MODE.fullmatch(value) is None:
            raise ManifestError(
                f"{where} must be a user-only mode (0600 or 0400): {value!r}"
            )
        parsed = int(value, 8)
    elif type(value) is int:
        parsed = value
    else:
        raise ManifestError(
            f"{where} must be a user-only mode (0600 or 0400): {value!r}"
        )
    if parsed not in ALLOWED_SECRET_MODES:
        raise ManifestError(
            f"{where} must be a user-only mode (0600 or 0400): {value!r}"
        )
    return parsed


def _folded(text: str) -> str:
    """*text* case-folded in NFC, matching a case-insensitive file system."""
    once = unicodedata.normalize(_NAME_FORM, text).casefold()
    return unicodedata.normalize(_NAME_FORM, once)
