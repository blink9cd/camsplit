"""An action's command template filled into argv for one item.

`{item}` becomes the item's path, an interpreter part (`{python}` or `{python:<role>}`)
the interpreter the caller gives that role, `{settings}` the settings parts the caller
gives (zero or more, each kept whole, never joined into one part or a shell string), and a
part starting `./` or `../` an absolute path under the manifest's folder; every other part
passes unchanged. The placeholder rules themselves are `dk_actions`'.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access (`os.path.normpath` is string work only).
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from dk_actions import (
    FILE_PLACEHOLDER,
    ITEM_PLACEHOLDER,
    PYTHON_PLACEHOLDER,
    PYTHON_ROLE_DEFAULT,
    RELATIVE_PREFIXES,
    Action,
    python_role,
)
from dk_manifest_fields import ManifestError
from dk_settings_spec import SETTINGS_PLACEHOLDER


def action_argv(
    action: Action,
    tool_dir: Path,
    item: Path | None,
    pythons: Mapping[str, str],
    settings: Sequence[str] = (),
    *,
    file: Path | None = None,
) -> list[str]:
    """*action*'s command for *item*, each interpreter role filled from *pythons*.

    `{settings}` becomes the *settings* parts in place, zero or more, each one whole part;
    `{file}` becomes *file* when given; every other part maps to one. Raises ManifestError
    naming the role when *pythons* has no interpreter for it or when `{file}` has no *file*.
    """
    argv: list[str] = []
    for part in action.command:
        if part == SETTINGS_PLACEHOLDER:
            argv.extend(settings)
        else:
            argv.append(_argv_part(part, tool_dir, item, pythons, file))
    return argv


def _argv_part(
    part: str,
    tool_dir: Path,
    item: Path | None,
    pythons: Mapping[str, str],
    file: Path | None,
) -> str:
    """One command part with its placeholder filled or its relative path resolved."""
    if part == ITEM_PLACEHOLDER:
        if item is None:
            raise ManifestError(f"no item given for {ITEM_PLACEHOLDER}")
        return str(item)
    if part == FILE_PLACEHOLDER:
        if file is None:
            raise ManifestError(f"no file given for {FILE_PLACEHOLDER}")
        return str(file)
    role = python_role(part)
    if role is not None:
        return _interpreter(role, pythons)
    if part.startswith(RELATIVE_PREFIXES):
        # normpath, not resolve: the argv must not depend on symlinks or the file system.
        return os.path.normpath(tool_dir / part)
    return part


def _interpreter(role: str, pythons: Mapping[str, str]) -> str:
    """The interpreter *pythons* gives *role*, or a ManifestError naming the role."""
    python = pythons.get(role)
    if python is None:
        shown = (
            PYTHON_PLACEHOLDER if role == PYTHON_ROLE_DEFAULT else f"the role {role!r}"
        )
        raise ManifestError(f"no interpreter given for {shown}")
    return python
