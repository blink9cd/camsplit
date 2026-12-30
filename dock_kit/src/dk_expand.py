"""Folder expansion: a dropped folder queued as what is inside it, one job each.

The manifest's `accepts.expand` picks what a dropped folder becomes (`dk_accepts`):

- ``files``: each regular file directly inside it whose lowercased name ends with an
  accepted extension, sorted by name.
- ``files-recursive``: the same at any depth, sorted by path. A linked folder is never
  entered, so a link can neither lead outside the drop nor loop, and a folder the
  manifest's `skip_folders_holding` marks as the tool's own output is passed over whole.
- ``albums``: each music album it stands for. The kit knows no music: the tool's entry
  script hands ``dock_kit.main`` the finder that decides, an `AlbumFinder`.

Hidden names (a leading dot) are skipped, and a symlink to a file counts only when it
leads to a regular file. A dropped file passes through as itself, and with no mode every
item does. The drainer's own `refusal_reason` re-checks each job when it runs, so a file
that changes after the drop is still refused there.

Entry point assumptions: imported with this folder on ``sys.path``; reads no
environment, and touches the file system only to list each dropped folder and ask what
kind of entry each name in it is.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from dk_accepts import EXPAND_ALBUMS, EXPAND_FILES, Accepts

#: The most jobs one dropped folder may expand to. Not ``Final``: tests lower it.
MAX_EXPAND_ITEMS: int = 10_000
#: A name starting with this is hidden, and never queued.
_HIDDEN_PREFIX: Final = "."

#: Finds the albums a dropped folder stands for. Called with the folder, the extensions
#: that make a folder an album, the music library's folder (None for the finder's own
#: default), and a reporter for the name of each folder inside it could not list. It
#: raises OSError when the dropped folder itself cannot be listed.
AlbumFinder = Callable[
    [Path, Sequence[str], Path | None, Callable[[str], None]], list[Path]
]


class ExpandLimitError(ValueError):
    """A dropped folder holds more than ``MAX_EXPAND_ITEMS`` jobs."""


class Expanded(NamedTuple):
    """What a drop expands to."""

    #: What to queue, in drop order, each folder's own in the mode's order.
    items: list[Path]
    #: Dropped folders that held nothing to queue.
    empty: list[Path]
    #: The names of folders inside that could not be listed, and were passed over.
    skipped: list[str]


# fuzz-target
def expand_items(
    accepts: Accepts,
    items: Sequence[Path],
    albums: AlbumFinder | None = None,
    library: Path | None = None,
) -> Expanded:
    """*items* with each dropped folder replaced by what it holds, when expanding.

    *albums* and *library* serve the ``albums`` mode alone. Raises OSError when a dropped
    folder cannot be listed and ExpandLimitError when it holds too much; the caller
    refuses either.
    """
    expanded = Expanded([], [], [])
    for item in items:
        if accepts.expand is None or not item.is_dir():
            expanded.items.append(item)
            continue
        if accepts.expand == EXPAND_ALBUMS:
            found = _albums(accepts, item, albums, library, expanded.skipped)
        elif accepts.expand == EXPAND_FILES:
            found = _files_inside(accepts, item)
        else:
            found = _files_below(accepts, item, expanded.skipped)
        expanded.items.extend(found)
        if not found:
            expanded.empty.append(item)
    return expanded


def _albums(
    accepts: Accepts,
    folder: Path,
    albums: AlbumFinder | None,
    library: Path | None,
    skipped: list[str],
) -> list[Path]:
    """The albums *albums* finds for *folder*."""
    if albums is None:
        raise ValueError(
            "accepts.expand is albums, but the entry script gave dock_kit no album finder"
        )
    found = albums(folder, accepts.album_extensions, library, skipped.append)
    _check_limit(len(found), "albums")
    return found


def _files_inside(accepts: Accepts, folder: Path) -> list[Path]:
    """The files directly inside *folder* the tool takes, sorted by name."""
    found: list[Path] = []
    entries = list(folder.iterdir())
    _check_reachable(folder)
    for entry in entries:
        if _is_taken(accepts, entry):
            found.append(entry)
            _check_limit(len(found), "matching files")
    return sorted(found, key=lambda path: path.name)


def _files_below(accepts: Accepts, folder: Path, skipped: list[str]) -> list[Path]:
    """The files at any depth under *folder* the tool takes, sorted by path."""

    def unlistable(error: OSError) -> None:
        # Only the dropped folder itself is worth refusing the drop for.
        if error.filename is None or error.filename == str(folder):
            raise error
        skipped.append(os.path.basename(error.filename))

    found: list[Path] = []
    # os.walk lists a linked folder among the names but, by default, never enters it.
    for parent, folders, files in os.walk(folder, onerror=unlistable):
        if any(name in accepts.skip_folders_holding for name in (*folders, *files)):
            folders.clear()
            continue
        try:
            _check_reachable(Path(parent))
        except PermissionError as error:
            unlistable(error)
            folders.clear()
            continue
        # Trimmed and sorted in place, which is what keeps the walk out of hidden
        # folders, and the names it reports in one order.
        folders[:] = sorted(n for n in folders if not n.startswith(_HIDDEN_PREFIX))
        for name in files:
            entry = Path(parent, name)
            if _is_taken(accepts, entry):
                found.append(entry)
                _check_limit(len(found), "matching files")
    return sorted(found)


def _is_taken(accepts: Accepts, entry: Path) -> bool:
    """Whether *entry* is a visible regular file with an accepted extension."""
    return (
        not entry.name.startswith(_HIDDEN_PREFIX)
        and entry.name.lower().endswith(accepts.extensions)
        # It follows a symlink, so a link to a folder or to nothing is left out; unlike
        # Path.is_file before Python 3.14, it never raises.
        and os.path.isfile(entry)
    )


def _check_reachable(folder: Path) -> None:
    """Raise PermissionError when *folder* lists its names but lets none be reached.

    Mode 0444 does that. Each name would read as no file, and the folder as an empty one.
    """
    if not os.access(folder, os.X_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(folder))


def _check_limit(count: int, what: str) -> None:
    """Raise ExpandLimitError once *count* of *what* is past the cap."""
    if count > MAX_EXPAND_ITEMS:
        raise ExpandLimitError(f"it holds more than {MAX_EXPAND_ITEMS} {what}")


def empty_line(accepts: Accepts, folder: Path) -> str:
    """What stderr says about *folder*, a dropped folder holding nothing to queue."""
    start = f"nothing to queue in {folder}: no "
    if accepts.expand == EXPAND_ALBUMS:
        kinds = " or ".join(accepts.album_extensions)
        return f"{start}album inside (a folder of {kinds} files)"
    where = "directly inside" if accepts.expand == EXPAND_FILES else "inside"
    return f"{start}{' or '.join(accepts.extensions)} file {where}"


def empty_notice(accepts: Accepts) -> str:
    """The notification such a folder posts, under its name."""
    what = "album" if accepts.expand == EXPAND_ALBUMS else "matching file"
    return f"nothing to queue: no {what} inside"
