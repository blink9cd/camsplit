"""The Dock app build's temporary folder, and the removal of the cache earlier installs kept.

``install-app`` builds the Swift package into a private folder made fresh under the
system temporary folder (``TMPDIR``) and removed once the bundle is signed, on success
and failure alike, so no build cache is left anywhere. Earlier installs kept that cache
in the state folder as ``.scratch``; `remove_old_cache` removes it once, and every later
install finds nothing there.

Entry point assumptions: imported by ``dk_app_install``; reads no environment except
the temporary folder `tempfile` takes from it. Nothing here follows a link it removes.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, TextIO

#: The build cache's folder in the state folder, where earlier installs kept it.
SCRATCH_DIRNAME: Final = ".scratch"
#: What follows the bundle id in the build folder's name, before tempfile's random part.
BUILD_PREFIX_SUFFIX: Final = "-build-"
#: The line printed once the old cache is gone.
REMOVED_LINE: Final = "removed the old build cache in the state folder"


@contextmanager
def build_scratch(
    bundle_id: str, temp_root: Path | None, *, err: TextIO
) -> Iterator[Path]:
    """A private build folder named for *bundle_id*, removed when the block ends.

    Made under *temp_root*, or the system temporary folder when it is None; `mkdtemp`
    makes it readable by the user alone. A folder that cannot be removed is a warning
    on *err*, never a failure, so it cannot hide the error that ended the block.
    """
    folder = Path(
        tempfile.mkdtemp(prefix=bundle_id + BUILD_PREFIX_SUFFIX, dir=temp_root)
    )
    try:
        yield folder
    finally:
        try:
            shutil.rmtree(folder)
        except OSError as error:
            print(
                f"WARNING: could not remove the build folder {folder} "
                f"({type(error).__name__}); remove it by hand",
                file=err,
            )


def remove_old_cache(state: Path, err: TextIO) -> bool:
    """Remove ``<state>/.scratch``, the cache earlier installs kept; whether it went.

    A folder there is removed, and a link is unlinked without being followed, so what it
    leads to is untouched. Anything else (nothing, a plain file) is left alone. A
    removal that fails is a warning on *err*, never a failure: the cache only costs
    space. The line saying it went is printed on *err* too, beside install's warnings.
    """
    cache = state / SCRATCH_DIRNAME
    try:
        mode = os.lstat(cache).st_mode
    except FileNotFoundError:
        return False
    except OSError as error:
        print(
            f"WARNING: could not remove the old build cache {cache} "
            f"({type(error).__name__}); remove it by hand",
            file=err,
        )
        return False
    try:
        if stat.S_ISLNK(mode):
            cache.unlink()
        elif stat.S_ISDIR(mode):
            shutil.rmtree(cache)
        else:
            return False
    except OSError as error:
        print(
            f"WARNING: could not remove the old build cache {cache} "
            f"({type(error).__name__}); remove it by hand",
            file=err,
        )
        return False
    print(REMOVED_LINE, file=err)
    return True
