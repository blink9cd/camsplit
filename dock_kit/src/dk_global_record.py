"""Structured schema-1 records emitted by global dock actions.

A global action (such as ``doctor``, ``setup-models``, ``sweep``, ``rescan``, or
``triage``) may print one single-line marker on stdout:

    dock-record: {"schema": 1, "title": "...", "summary": "...", "items": [...]}

``extract_and_save`` validates the last line carrying that prefix against strict schema,
size, character, status, and allowlisted action rules, writes it canonically to
``<state>/records/<job_id>.json`` (mode ``0600``, folder ``0700``, refusing symlinks),
and returns ``"records/<job_id>.json"`` for the history entry's ``record`` field with
``record_base`` set to the resolved state folder.

``remove_records`` deletes those saved files when ``dk_history.forget`` removes their
history rows.

Entry point assumptions: imported with ``src/`` and sibling ``atomic_write`` on
``sys.path``. Touches only ``<state>/records/``.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Final, NoReturn

import atomic_write

from dk_spool import JOB_ID_PATTERN, PRIVATE_FILE_MODE, make_private_dir

#: Stdout line prefix carrying a single-line schema-1 global-action JSON record.
GLOBAL_RECORD_PREFIX: Final = "dock-record: "
#: The one schema version supported by this module and the Swift app.
GLOBAL_RECORD_SCHEMA: Final = 1
#: Subfolder under the state folder holding validated global-action records.
RECORDS_DIR: Final = "records"
#: Maximum encoded UTF-8 byte size accepted for one global-action record.
MAX_GLOBAL_RECORD_BYTES: Final = 512 * 1024
#: Maximum number of per-item rows allowed in one global-action record.
MAX_GLOBAL_RECORD_ITEMS: Final = 500
#: Allowed per-item status tokens.
GLOBAL_RECORD_STATUSES: Final = frozenset({"ok", "warn", "fail", "info"})
#: Allowlisted inline fix-action kinds (never shell commands or arbitrary URLs).
GLOBAL_ACTION_KINDS: Final = frozenset(
    {"open-settings", "reset-settings", "run-global", "open-secret", "reveal"}
)

MAX_TITLE_CHARS: Final = 120
MAX_SUMMARY_CHARS: Final = 400
MAX_ITEM_NAME_CHARS: Final = 200
MAX_BADGE_CHARS: Final = 32
MAX_DETAIL_CHARS: Final = 1000
MAX_ACTION_LABEL_CHARS: Final = 60
MAX_SETTINGS_TARGET_CHARS: Final = 64

_TOP_REQUIRED: Final = frozenset({"schema", "items"})
_TOP_OPTIONAL: Final = frozenset({"title", "summary"})
_TOP_ALLOWED: Final = _TOP_REQUIRED | _TOP_OPTIONAL
_ITEM_REQUIRED: Final = frozenset({"name", "status"})
_ITEM_OPTIONAL: Final = frozenset({"badge", "detail", "action"})
_ITEM_ALLOWED: Final = _ITEM_REQUIRED | _ITEM_OPTIONAL
_ACTION_REQUIRED: Final = frozenset({"label", "kind"})
_ACTION_OPTIONAL: Final = frozenset({"target"})
_ACTION_ALLOWED: Final = _ACTION_REQUIRED | _ACTION_OPTIONAL

_REFUSED_ONE_LINE: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
_REFUSED_MULTI_LINE: Final = frozenset({"Cc", "Cf", "Cs"})
_GLOBAL_ACTION_NAME: Final = re.compile(r"\A[a-z][a-z0-9-]{0,31}\Z")
_SECRET_ID_NAME: Final = re.compile(r"\A[a-z][a-z0-9_]{0,39}\Z")


def _reject_constant(constant: str) -> NoReturn:
    """Refuse non-standard JSON numeric constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"not JSON: {constant}")


def parse_global_record(raw_json: str) -> dict[str, object] | None:
    """Validate *raw_json* as a schema-1 global-action record; None when invalid."""
    raw_bytes = raw_json.encode("utf-8", errors="surrogatepass")
    if len(raw_bytes) > MAX_GLOBAL_RECORD_BYTES:
        return None
    try:
        document = json.loads(raw_json, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or not (
        _TOP_REQUIRED <= document.keys() <= _TOP_ALLOWED
    ):
        return None
    schema = document["schema"]
    if type(schema) is not int or schema != GLOBAL_RECORD_SCHEMA:
        return None
    title = _optional_text(document.get("title"), MAX_TITLE_CHARS)
    summary = _optional_text(document.get("summary"), MAX_SUMMARY_CHARS)
    if title is False or summary is False:
        return None
    raw_items = document["items"]
    if not isinstance(raw_items, list) or len(raw_items) > MAX_GLOBAL_RECORD_ITEMS:
        return None
    items: list[dict[str, object]] = []
    for entry in raw_items:
        parsed_item = _parse_item(entry)
        if parsed_item is None:
            return None
        items.append(parsed_item)
    result: dict[str, object] = {"schema": GLOBAL_RECORD_SCHEMA, "items": items}
    if title is not None:
        result["title"] = title
    if summary is not None:
        result["summary"] = summary
    return result


def _is_link_dir(path: Path) -> bool:
    """True when *path* exists as a symbolic link or Windows reparse point."""
    if os.path.islink(path):
        return True
    try:
        info = path.lstat()
    except OSError:
        return False
    return atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    )


def extract_and_save(
    state: Path,
    job_id: str,
    stdout: str,
    warn: Callable[[str], None] | None = None,
) -> str | None:
    """Validate and save the last ``dock-record:`` line in *stdout* for *job_id*.

    Returns ``"records/<job_id>.json"`` on success, or ``None`` when no record line was
    printed, the line was invalid, or saving failed. Raises ``ValueError`` for a
    malformed *job_id*.
    """
    if not JOB_ID_PATTERN.match(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    payload = _last_record_line(stdout)
    if payload is None:
        return None
    parsed = parse_global_record(payload)
    if parsed is None:
        if warn is not None:
            warn("ignored invalid global-action record\n")
        return None
    encoded = (
        json.dumps(parsed, ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False)
        + "\n"
    ).encode("ascii")
    records_dir = state / RECORDS_DIR
    if _is_link_dir(records_dir):
        if warn is not None:
            warn(f"refused symlinked {RECORDS_DIR} directory\n")
        return None
    try:
        make_private_dir(records_dir)
        atomic_write.replace_bytes(
            records_dir / f"{job_id}.json", encoded, mode=PRIVATE_FILE_MODE
        )
    except OSError as error:
        if warn is not None:
            warn(f"could not save global-action record: {type(error).__name__}\n")
        return None
    return f"{RECORDS_DIR}/{job_id}.json"


def maybe_save_record(
    state: Path,
    job_id: str,
    stdout: str,
    is_global: bool,
    existing_record: str | None,
    existing_base: str | None,
    warn: Callable[[str], None] | None = None,
) -> tuple[str | None, str | None]:
    """Keep an existing record pair, or save a global action's ``dock-record:`` line."""
    if not is_global or existing_record is not None:
        return existing_record, existing_base
    saved = extract_and_save(state, job_id, stdout, warn=warn)
    return (
        (existing_record, existing_base)
        if saved is None
        else (saved, str(state.resolve()))
    )


def remove_records(state: Path, job_ids: Collection[str]) -> None:
    """Remove saved global-action records for *job_ids* from ``<state>/records/``."""
    records_dir = state / RECORDS_DIR
    if _is_link_dir(records_dir) or not records_dir.is_dir():
        return
    for job_id in job_ids:
        if JOB_ID_PATTERN.match(job_id):
            try:
                (records_dir / f"{job_id}.json").unlink(missing_ok=True)
            except OSError:
                continue


def _last_record_line(stdout: str) -> str | None:
    """Return the JSON payload after the last ``GLOBAL_RECORD_PREFIX`` line, or None."""
    payload: str | None = None
    for raw_line in stdout.split("\n"):
        line = raw_line.removesuffix("\r")
        if line.startswith(GLOBAL_RECORD_PREFIX):
            payload = line.removeprefix(GLOBAL_RECORD_PREFIX)
    return payload


def _parse_item(entry: object) -> dict[str, object] | None:
    """Validate one row in a global-action record."""
    if not isinstance(entry, dict) or not (
        _ITEM_REQUIRED <= entry.keys() <= _ITEM_ALLOWED
    ):
        return None
    name = entry["name"]
    if not _is_clean_text(
        name, MAX_ITEM_NAME_CHARS, allow_newline=False, nonempty=True
    ):
        return None
    status = entry["status"]
    if not isinstance(status, str) or status not in GLOBAL_RECORD_STATUSES:
        return None
    badge = _optional_text(entry.get("badge"), MAX_BADGE_CHARS)
    detail = _optional_text(entry.get("detail"), MAX_DETAIL_CHARS, allow_newline=True)
    if badge is False or detail is False:
        return None
    action: dict[str, object] | None = None
    if "action" in entry and entry["action"] is not None:
        action = _parse_action(entry["action"])
        if action is None:
            return None
    item: dict[str, object] = {"name": name, "status": status}
    if badge is not None:
        item["badge"] = badge
    if detail is not None:
        item["detail"] = detail
    if action is not None:
        item["action"] = action
    return item


def _parse_action(entry: object) -> dict[str, object] | None:
    """Validate one inline fix action on a global-action record row."""
    if not isinstance(entry, dict) or not (
        _ACTION_REQUIRED <= entry.keys() <= _ACTION_ALLOWED
    ):
        return None
    label = entry["label"]
    if not _is_clean_text(
        label, MAX_ACTION_LABEL_CHARS, allow_newline=False, nonempty=True
    ):
        return None
    kind = entry["kind"]
    if not isinstance(kind, str) or kind not in GLOBAL_ACTION_KINDS:
        return None
    target = entry.get("target")
    if not _valid_target(kind, target):
        return None
    result: dict[str, object] = {"label": label, "kind": kind}
    if target is not None:
        result["target"] = target
    return result


def _valid_target(kind: str, target: object) -> bool:
    """Check that *target* matches the allowlisted rules for *kind*."""
    if kind == "reset-settings":
        return target is None
    if kind == "open-settings":
        return target is None or _is_clean_text(
            target, MAX_SETTINGS_TARGET_CHARS, allow_newline=False, nonempty=True
        )
    if not isinstance(target, str):
        return False
    if kind == "run-global":
        return _GLOBAL_ACTION_NAME.match(target) is not None
    if kind == "open-secret":
        return _SECRET_ID_NAME.match(target) is not None
    is_abs = target.startswith("/") or (
        len(target) >= 3
        and target[0].isalpha()
        and target[1] == ":"
        and target[2] in ("\\", "/")
    )
    return (
        is_abs
        and len(target) <= MAX_DETAIL_CHARS
        and not any(unicodedata.category(ch) in _REFUSED_ONE_LINE for ch in target)
    )


def _optional_text(
    value: object, max_chars: int, *, allow_newline: bool = False
) -> str | None | bool:
    """Return validated string, ``None`` when absent/null, or ``False`` when invalid."""
    if value is None:
        return None
    if not _is_clean_text(value, max_chars, allow_newline=allow_newline):
        return False
    return str(value)


def _is_clean_text(
    value: object,
    max_chars: int,
    *,
    allow_newline: bool = False,
    nonempty: bool = False,
) -> bool:
    """Return True when *value* is a bounded string with no forbidden characters."""
    if not isinstance(value, str) or len(value) > max_chars:
        return False
    if nonempty and not value.strip():
        return False
    refused = _REFUSED_MULTI_LINE if allow_newline else _REFUSED_ONE_LINE
    return not any(
        ch != ("\n" if allow_newline else "") and unicodedata.category(ch) in refused
        for ch in value
    )
