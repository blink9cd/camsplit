"""Put the libraries a tray's tool imports on `sys.path`, by a bounded search.

Importing this module does nothing; `install` does the work. Every library sits at one
place, a folder of its own name directly under the project root,
`<root>/<name>/<name>.py`. The search reads the caller's three nearest ancestors, which
reach that root from the kit's `src/` and never go above it, and takes the nearest match.

The caller names the libraries and passes its own file as `start`, so the bound counts
from the caller's place and an error names the caller.

Entry point assumptions: imported only. A library not found is an `ImportError` naming
it and where the search started, raised before anything is added, so a broken tree fails
at once.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: Where, inside an ancestor, a library's folder sits: directly in it, as this project
#: keeps every library at its root.
CONTAINERS: Final = ("",)
#: How many of the caller's ancestors the search reads by default: from the kit's
#: `src/`, that folder, the kit's own, and the project root, never a folder above it.
ANCESTORS_SEARCHED: Final = 3


def _find(start: Path, name: str, ancestors: int) -> Path | None:
    """The nearest `<container>/<name>` folder holding `<name>.py`, if any."""
    for base in list(start.parents)[:ancestors]:
        for container in CONTAINERS:
            candidate = base / container / name
            if (candidate / f"{name}.py").is_file():
                return candidate
    return None


def library_dirs(
    start: Path, names: Sequence[str], ancestors: int = ANCESTORS_SEARCHED
) -> list[Path]:
    """The folder holding each library in `names`, searching up from `start`.

    :raises ImportError: a library is not within `ancestors` folders of `start`.
    """
    found = []
    for name in names:
        folder = _find(start, name, ancestors)
        if folder is None:
            raise ImportError(f"{start.name}: library {name} not found")
        found.append(folder)
    return found


def install(start: Path, names: Sequence[str]) -> None:
    """Put each library folder on `sys.path` once, right after the caller's own `src/`.

    The folders go in order after the entry for the folder holding `start`, or at the
    front when it has none, so a same-named module installed in site-packages never
    shadows the copy found here. A folder already on the path stays where it is. Every
    folder is found before any is added, so a missing library changes nothing.
    """
    folders = library_dirs(start, names)
    position = _after_own_src(start.parent)
    for folder in folders:
        if str(folder) not in sys.path:
            sys.path.insert(position, str(folder))
            position += 1


def _after_own_src(src: Path) -> int:
    """The `sys.path` index just after `src`'s entry, or 0 when it has none."""
    try:
        return sys.path.index(str(src)) + 1
    except ValueError:
        return 0
