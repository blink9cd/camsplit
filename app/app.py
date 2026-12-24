#!/usr/bin/env python3
"""The Camsplit Review PageAppLive app: check its manifest, and install or remove it.

Entry point assumptions: run as a script by Python 3.12 or later, with the project's
folder layout intact; ``app.md`` beside it covers checking, installing, and using the app.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, NoReturn

#: The shared kit that validates, builds, signs, installs, and removes page apps.
_KIT: Final = "page_app_kit"
#: Exit code when the kit cannot be found.
EXIT_COULD_NOT_RUN: Final = 2


def _stop(message: str) -> NoReturn:
    """Print *message* naming this file to stderr and exit could-not-run."""
    print(f"{Path(__file__).name}: {message}", file=sys.stderr)
    raise SystemExit(EXIT_COULD_NOT_RUN)


def find_library(start: Path, name: str) -> Path:
    """Return the folder holding the shared library *name*, directly under the root.

    *start* is a file in the root's ``app/`` folder. One fixed place, never a search of
    the ancestors, so a same-named folder above the checkout is never run.
    """
    folder = start.parents[1] / name
    if not (folder / f"{name}.py").is_file():
        _stop(f"no {name} library at {folder}")
    return folder


_KIT_DIR: Final = find_library(Path(__file__).resolve(), _KIT)
if str(_KIT_DIR) not in sys.path:  # pragma: no branch - idempotent path insert
    sys.path.append(str(_KIT_DIR))

import page_app_kit  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - on sys.path once page_app_kit is imported

#: The PageAppLive manifest beside this entry script.
MANIFEST: Final = Path(__file__).resolve().parent / "camsplit-review.page-app.json"


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``page_app_kit`` for Camsplit Review; return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    return page_app_kit.main(
        list(sys.argv[1:] if argv is None else argv),
        manifest=MANIFEST,
        entry=Path(__file__),
    )


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
