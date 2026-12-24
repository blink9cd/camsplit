"""The interpreter roles ``install-app`` records, for every later drain to fill commands with.

A command may name `{python:<role>}`, an interpreter other than the one running the kit
(a tool's separate environment, say). ``install-app`` takes each role's path from
``--python <role>=<path>`` and records them in ``roles.json`` in the state folder: one JSON
object mapping each role to an absolute path, written atomically and private to the
user. The CLI's drain reads the file and hands the roles to the drainer, so a job queued
from the Dock app or the Quick Action runs on the recorded interpreter. The default role
(`{python}`) is never recorded: it stays the interpreter running the drain.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path``. Touches only ``roles.json`` in the state folder it is handed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

import atomic_write

from dk_actions import ACTION_NAME_PATTERN
from dk_spool import PRIVATE_FILE_MODE

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from pathlib import Path

#: The roles file's name inside the state folder.
ROLES_FILE: Final = "roles.json"
#: The largest roles file read; a bigger one is not one install-app wrote.
MAX_ROLES_BYTES: Final = 64 * 1024


class RolesError(ValueError):
    """A roles file, or a set of roles, that is not a role-to-absolute-path mapping."""


def write_roles(state: Path, roles: Mapping[str, str]) -> None:
    """Record *roles* in *state*'s roles file, atomically, mode 0600, sorted by role.

    Raises RolesError, writing nothing, for a role or path `check_roles` refuses.
    """
    checked = check_roles(dict(roles))
    data = json.dumps(dict(sorted(checked.items())), ensure_ascii=True, indent=2)
    atomic_write.replace_bytes(
        state / ROLES_FILE, (data + "\n").encode("ascii"), mode=PRIVATE_FILE_MODE
    )


def read_roles(state: Path) -> dict[str, str]:
    """The roles recorded in *state*, or none when the file is absent.

    Raises RolesError naming why for a file that is a link, over the cap, not JSON, or
    not a role-to-absolute-path object.
    """
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / ROLES_FILE, max_bytes=MAX_ROLES_BYTES
        ).data
    except FileNotFoundError:
        return {}
    except OSError as error:
        # A link, a folder, or a file over the cap.
        raise RolesError(f"it cannot be read ({type(error).__name__})") from None
    try:
        document = json.loads(raw.decode("utf-8"))
    # ValueError covers bad JSON and bad UTF-8; RecursionError is nesting past the stack.
    except (ValueError, RecursionError):
        raise RolesError("it is not JSON") from None
    return check_roles(document)


def check_roles(document: object) -> dict[str, str]:
    """*document* as roles: each key a role name, each value an absolute path."""
    if not isinstance(document, dict):
        raise RolesError("it is not a JSON object")
    for role, path in document.items():
        if ACTION_NAME_PATTERN.match(role) is None:
            raise RolesError(f"not a role: {role!r}")
        if not _is_absolute_path(path):
            raise RolesError(f"the role {role!r} is not given an absolute path")
    return dict(document)


def _is_absolute_path(value: object) -> bool:
    """Whether *value* is an absolute POSIX path with no NUL, which no argv can carry."""
    return (
        isinstance(value, str)
        and "\0" not in value
        and PurePosixPath(value).is_absolute()
    )
