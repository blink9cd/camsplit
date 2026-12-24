"""menubar_kit: the shared Python half behind a menu-bar tray's build, install and status.

A tray here is a Swift menu-bar app with a small command line that builds, signs and
installs it under launchd and reports its health. The steps every tray shares live in the
modules under ``src/``: `mk_layout` (the layout file), `mk_libs` (the library lookup),
`mk_bundle` (build and sign), `mk_agent` (install, switch on and uninstall), `mk_switch`
(the switches the app runs) and `mk_status` (the status report). An app's own command
line supplies its layout file, its package folder, its settings document and its
messages, and calls them. See ``menubar_kit.md``.

Importing this module is how a caller reaches them: it puts ``src/`` on ``sys.path``,
then the shared libraries those modules import, found by searching upward from this file
(`signed_app` brings in its own ``src/`` and the libraries its modules import). It has no
command line of its own.

Entry point assumptions: imported only, with this folder on ``sys.path``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: The kit's modules' folder, beside this file.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import mk_libs  # noqa: E402 - after the bootstrap above

#: The shared libraries the kit's modules import directly.
LIBRARIES: Final = ("atomic_write", "launchd_agent", "signed_app", "status_report")

mk_libs.install(SRC_DIR / "mk_libs.py", LIBRARIES)
import signed_app  # noqa: E402, F401 - puts signed_app's src/ and its libraries on sys.path
