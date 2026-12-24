"""A stand-in for `dock.py`'s job commands, running them against `fake_camsplit.py`.

Run as `python fake_dock.py run --item <tape> [settings argv...]`, as the Dock app runs
the entry file. The drain suite swaps it in for `dock.py` in each argv the kit's drainer
builds, so a whole drop runs through the real queue and the real job runner with no real
camsplit run. It reads the fake's scripts from the environment, as the fake does.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - beside this file; puts the dock and camsplit on sys.path

import cd_cli  # noqa: E402 - the dock's src/, on sys.path through dock_case

if __name__ == "__main__":
    sys.exit(cd_cli.main(sys.argv[1:], camsplit_py=dock_case.FAKE_CAMSPLIT))
