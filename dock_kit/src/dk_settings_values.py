"""The tool settings' stored values: the values file, each value's check, and its argv.

The Dock app's Settings window writes the values a manifest's declared settings hold into
``tool-settings.json`` in the app's state folder, beside the kit's own
``app-settings.json`` and never in the sealed ``dock-app.json``: one JSON object,
``{"schema": 1, "values": {"<key>": <value>, ...}}``, written atomically and private to
the user. A switch's value is true or false; a choice, folder or text value a string; a
number value a JSON number. A key left out, ``null`` or ``""`` is blank, and blank means
the tool's default: it adds no argv parts. A key no setting declares is kept on reading,
and only the declared settings are ever checked or turned into argv, so a setting removed
from the manifest never fails a job.

`check_value` says why one value fails its declaration (the same reasons the Swift app's
`SettingCheck` gives, held together by a shared fixture); `check_values` names the first
setting that fails; `settings_argv` gives the parts `{settings}` stands for, each value one
whole part.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path``. Touches only ``tool-settings.json`` in the state folder it is
handed, and asks whether a folder setting's path is a folder (`os.path.isdir`, injectable).
"""

from __future__ import annotations

import json
import math
import os
import secrets
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, NoReturn

import atomic_write

from dk_spool import PRIVATE_FILE_MODE

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from pathlib import Path

    from dk_settings_spec import SettingSpec

#: The values file's name inside the state folder.
SETTINGS_FILE: Final = "tool-settings.json"
#: The largest values file read or written; a bigger one is not one the app wrote.
MAX_SETTINGS_BYTES: Final = 64 * 1024
#: The longest string a single folder or text setting value may hold.
MAX_VALUE_CHARS: Final = 4096
#: The values file's schema, the one this kit reads and writes.
SCHEMA: Final = 1
_TOP_KEYS: Final = frozenset({"schema", "values"})
#: The characters that would make a value more than one line, or cut an argv part.
_LINE_MARKS: Final = ("\n", "\r", "\0", "\u0085", "\u2028", "\u2029")
#: Unicode general categories refused in text and folder values (control, format,
#: line/paragraph separators, surrogates).
_FORBIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})

SettingValue = bool | int | float | str


class SettingsFileError(ValueError):
    """A values file, or a set of values, that is not the shape the kit writes."""


def read_values(state: Path) -> dict[str, SettingValue]:
    """The values stored in *state*, or none when the file is absent.

    A ``null`` value is blank and left out. Raises SettingsFileError naming why for a file
    that is a link, over the cap, not JSON, or not the values file's shape.
    """
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / SETTINGS_FILE, max_bytes=MAX_SETTINGS_BYTES
        ).data
    except FileNotFoundError:
        return {}
    except OSError as error:
        # A link, a folder, or a file over the cap.
        raise SettingsFileError(f"it cannot be read ({type(error).__name__})") from None
    try:
        document = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    # ValueError covers bad JSON and bad UTF-8; RecursionError is nesting past the stack.
    except (ValueError, RecursionError):
        raise SettingsFileError("it is not JSON") from None
    return _checked_document(document)


def _reject_constant(constant: str) -> NoReturn:
    """Refuse non-standard JSON constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"not JSON: {constant}")


def write_values(
    state: Path,
    values: Mapping[str, SettingValue | None],
    *,
    known: Collection[str] | None = None,
) -> None:
    """Store *values* in *state*'s values file, atomically, mode 0600, keys sorted.

    A key outside *known*, when it is given, is dropped. Raises SettingsFileError,
    writing nothing, for a value that is not a switch, number or text, or not finite.
    """
    kept = {
        key: value for key, value in values.items() if known is None or key in known
    }
    checked = _checked_values(kept)
    document = {"schema": SCHEMA, "values": checked}
    try:
        text = json.dumps(
            document, ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False
        )
    except ValueError:
        raise SettingsFileError("a number value is not finite") from None
    encoded = (text + "\n").encode("ascii")
    if len(encoded) > MAX_SETTINGS_BYTES:
        raise SettingsFileError(
            f"the settings file would be over {MAX_SETTINGS_BYTES} bytes"
        )
    atomic_write.replace_bytes(state / SETTINGS_FILE, encoded, mode=PRIVATE_FILE_MODE)


def reset_values(state: Path, *, stamp: str | None = None) -> Path | None:
    """Move an existing ``tool-settings.json`` aside and write empty defaults.

    Uses ``os.replace`` so symlinks and directories standing at the path are moved aside
    rather than followed or deleted. Returns the backup path, or ``None`` when no file
    existed.
    """
    path = state / SETTINGS_FILE
    if not os.path.lexists(path):
        return None
    stamp_text = (
        stamp if stamp is not None else datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    )
    backup = state / f"{SETTINGS_FILE}.corrupt-{stamp_text}-{secrets.token_hex(4)}"
    os.replace(path, backup)
    write_values(state, {})
    return backup


def _checked_document(document: object) -> dict[str, SettingValue]:
    """*document* as the values it stores; SettingsFileError when it is no values file."""
    if not isinstance(document, dict):
        raise SettingsFileError("it is not a JSON object")
    if set(document) != _TOP_KEYS:
        raise SettingsFileError("it must hold only schema and values")
    schema = document["schema"]
    # `true == 1` in Python, so the type is checked, not just the value.
    if type(schema) is not int or schema != SCHEMA:
        raise SettingsFileError(f"its schema is not {SCHEMA}")
    values = document["values"]
    if not isinstance(values, dict):
        raise SettingsFileError("its values are not a JSON object")
    return {
        key: value
        for key, value in _checked_values(values).items()
        if value is not None
    }


def _checked_values(
    values: Mapping[str, object],
) -> dict[str, SettingValue | None]:
    """*values* with each value a switch, number, text or null, else SettingsFileError."""
    checked: dict[str, SettingValue | None] = {}
    for key, value in values.items():
        if value is not None and not isinstance(value, bool | int | float | str):
            raise SettingsFileError(
                f"the value of {key!r} is not on or off, a number, or text"
            )
        checked[key] = value
    return checked


def check_value(
    spec: SettingSpec,
    value: SettingValue | None,
    is_folder: Callable[[str], bool] = os.path.isdir,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> str | None:
    """Why *value* fails *spec*, or None; blank passes unless the setting is required."""
    if value is None or value == "":
        return "is required" if spec.required else None
    if spec.kind == "switch":
        return None if isinstance(value, bool) else "must be on or off"
    if spec.kind == "number":
        return _number_reason(spec, value)
    if not isinstance(value, str):
        return "must be text"
    if spec.kind == "choice":
        return None if value in spec.choices else f"{value!r} is not one of its choices"
    if (forbidden := _forbidden_text_reason(value)) is not None:
        return forbidden
    if spec.kind == "folder":
        return _folder_reason(value, is_folder)
    if spec.kind == "file":
        return _file_reason(value, is_file)
    return (
        None
        if spec.pattern is None or spec.pattern.fullmatch(value)
        else f"{value!r} is not in the expected form"
    )


def _forbidden_text_reason(value: str) -> str | None:
    """Why *value* is refused for any text or folder setting, or None."""
    if len(value) > MAX_VALUE_CHARS:
        return f"must be at most {MAX_VALUE_CHARS} characters"
    if any(mark in value for mark in _LINE_MARKS):
        return "must be one line"
    if any(unicodedata.category(ch) in _FORBIDDEN_CATEGORIES for ch in value):
        return "must not contain control characters"
    return None


def _number_reason(spec: SettingSpec, value: SettingValue) -> str | None:
    """Why *value* fails the number setting *spec*, or None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "must be a number"
    # An int is always finite and whole; a float is checked, an int never converted, so a
    # JSON integer past float's range still compares exactly with the bounds.
    if isinstance(value, float) and not math.isfinite(value):
        return "must be a finite number"
    if spec.integer and isinstance(value, float) and not value.is_integer():
        return "must be a whole number"
    if spec.minimum is not None and value < spec.minimum:
        return f"must be at least {spec.minimum:g}"
    if spec.maximum is not None and value > spec.maximum:
        return f"must be at most {spec.maximum:g}"
    return None


def _folder_reason(value: str, is_folder: Callable[[str], bool]) -> str | None:
    """Why *value* is no folder setting's value, or None."""
    if not os.path.isabs(value):
        return "must be a full path"
    return None if is_folder(value) else "is not a folder that exists"


def _file_reason(value: str, is_file: Callable[[str], bool]) -> str | None:
    """Why *value* is no file setting's value, or None; expands a leading `~`."""
    expanded = os.path.expanduser(value)
    if not os.path.isabs(expanded):
        return "must be a full path"
    return None if is_file(expanded) else "is not a file that exists"


def check_values(
    specs: Sequence[SettingSpec],
    values: Mapping[str, SettingValue],
    is_folder: Callable[[str], bool] = os.path.isdir,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> str | None:
    """The first of *specs* whose value fails, as ``setting "<label>": <why>``, or None."""
    for spec in specs:
        reason = check_value(spec, values.get(spec.key), is_folder, is_file)
        if reason is not None:
            return f'setting "{spec.label}": {reason}'
    return None


def settings_argv(
    specs: Sequence[SettingSpec], values: Mapping[str, SettingValue]
) -> list[str]:
    """The argv parts *values* give *specs*, in declaration order; blank gives none.

    Each value is one whole part after its option, never joined to it. The values are
    assumed checked (`check_values`); a choice not in its map gives no parts.
    """
    argv: list[str] = []
    for spec in specs:
        value = values.get(spec.key)
        if value is None or value == "":
            continue
        if spec.kind == "switch":
            argv.extend(dict(spec.args)["flag"] if value is True else ())
        elif spec.kind == "choice":
            argv.extend(dict(spec.args).get(str(value), ()))
        else:
            ((_name, (option,)),) = spec.args
            text = _argv_text(value)
            rendered = os.path.expanduser(text) if spec.kind == "file" else text
            argv.extend((option, rendered))
    return argv


def _argv_text(value: SettingValue) -> str:
    """*value* as one argv part: a whole float without its `.0`."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else repr(value)
