"""camsplit's Dock app entry: the kit's queue and app, and the job commands it runs.

    python dock.py --mode <mode> [kit options...]
    python dock.py run --item <tape> [settings argv...]
    python dock.py show --item <tape> [settings argv...]
    python dock.py report --item <tape> [settings argv...]
    python dock.py review --item <tape> [settings argv...]
    python dock.py doctor [settings argv...]
    python dock.py setup-models [settings argv...]

The queue, the runs, the history, the notifications, and the app are the dock kit's, and
what it runs for each dropped tape or global action is the manifest beside this file
(``camsplit.dock.json``): this file again, with `run`, `show`, `report`, `review`,
`doctor`, or `setup-models`. Those six go to `cd_cli.main` in ``src/``, which its companion
``src/cd_cli.md`` documents; every other argv goes to the kit. Importing it puts the
shared libraries the project's ``pyproject.toml`` names on ``sys.path``, the kit among
them, through the manifest reader at the project root (``camsplit_project/``), so the kit
and its libraries import by bare name wherever the project is moved.

Entry point assumptions: run as a script by Python 3.12 or later, with the project's
folder layout intact; ``dock.md`` beside it covers installing the app.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

# The project's manifest reader, in its own folder under the project root: it puts the
# shared libraries the project's pyproject.toml names on sys.path, or fails naming the
# one that is missing (camsplit_project/camsplit_project.md).
_PROJECT_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_PROJECT_DIR / "camsplit_project")
# Moved first on sys.path, so no same-named module can stand in for the reader.
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]
import camsplit_project  # noqa: E402 - import follows the sys.path bootstrap above

# Run as a script, a failure exits 2 naming it; imported, it raises.
camsplit_project.add_shared_libraries(exit_on_failure=__name__ == "__main__")

import dock_kit  # noqa: E402 - import follows the sys.path bootstrap above

if TYPE_CHECKING:  # pragma: no cover - annotations only
    import dk_drain  # the kit's src/, on sys.path once dock_kit is imported

# The job modules live in src/ beside this file, which is not what a script's
# sys.path[0] points at; cd_cli puts camsplit's own folders on sys.path itself.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import cd_cli  # noqa: E402 - import follows the sys.path bootstrap above

#: The dock manifest: what a drop accepts, the commands run for it, and its settings.
MANIFEST: Final = Path(__file__).resolve().parent / "camsplit.dock.json"


def main(
    argv: Sequence[str],
    *,
    home: Path | None = None,
    seams: dk_drain.Seams | None = None,
) -> int:
    """Run a job command when *argv* starts with one, else the kit; return the exit code.

    *home* and *seams* reach the kit only: the real home and seams unless a test passes
    a temporary home and fakes.
    """
    if argv and argv[0] in cd_cli.COMMANDS:
        return cd_cli.main(argv)
    return dock_kit.main(
        argv, manifest=MANIFEST, entry=Path(__file__), home=home, seams=seams
    )


if __name__ == "__main__":  # pragma: no cover - the entry file's direct entry point
    sys.exit(main(sys.argv[1:]))
