"""Lexical validation of run record paths and their optional ``record_base`` folders.

Shared by ``dk_history``, ``dk_running``, and ``dk_stream`` so every site applies the
same containment checks before persisting or reading a record path.

Entry point assumptions: pure standard-library module with no file system access.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

_PARENT_PART: Final = ".."


def checked_record_path(value: object) -> str | None:
    """*value* when it is a record path that stays inside the item's folder, else None.

    Kept: a non-empty string holding no NUL, with no leading/trailing/doubled slash and
    no ``..`` part. Anything else, None included, gives None.
    """
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    if any(part == "" or part == _PARENT_PART for part in value.split("/")):
        return None
    return value


def checked_record_base(value: object) -> str | None:
    """*value* when it is a record base: an absolute non-root path holding no NUL."""
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    if value.startswith("/"):
        return value if value.strip("/") else None
    if os.name != "nt":  # pragma: only-on posix
        return None
    path = Path(value)  # pragma: only-on win32
    return (  # pragma: only-on win32
        value if path.is_absolute() and path != path.parent else None
    )


def checked_record_pair(record: object, base: object) -> tuple[str | None, str | None]:
    """The record path *record* and its base *base*, as a reader keeps them.

    The path is kept by `checked_record_path`. A base that is given (not None) but fails
    `checked_record_base` drops the path with it: read against the item instead, the
    path would name another file than the run's.
    """
    checked = checked_record_base(base)
    if base is not None and checked is None:
        return None, None
    return checked_record_path(record), checked
