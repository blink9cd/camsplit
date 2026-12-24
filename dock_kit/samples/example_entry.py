#!/usr/bin/env python3
"""A tool's entry script for the dock kit, as the sample tool would ship it.

A real client keeps a file like this beside its own manifest. It puts the kit and the
sibling libraries the kit imports on ``sys.path``, found from this file's own location
(the kit's folder is this one's parent, and the libraries sit beside the kit wherever
the kit is installed), then hands its manifest and itself to
``dock_kit.main``. Run it with ``--help`` for the modes; ``README.md`` beside it walks
through a run by hand.

Entry point assumptions: Python 3.12 or later, with the kit's folder layout intact.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_KIT = _HERE.parent
for _sibling in (
    "run_lock",
    "bounded_run",
    "atomic_write",
    "stdio_utf8",
    "help_formatter",
    # Only --mode install-app and uninstall-app import it; the other modes never do.
    "signed_app",
):
    sys.path.insert(0, str(_KIT.parent / _sibling))
sys.path.insert(0, str(_KIT))

import dock_kit  # noqa: E402 - import follows the sys.path bootstrap above

if __name__ == "__main__":  # pragma: no cover - the sample's direct entry point
    sys.exit(dock_kit.main(manifest=_HERE / "manifest.json", entry=Path(__file__)))
