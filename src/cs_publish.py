"""Publish a finished output file without ever overwriting one already there.

Every camsplit output publishes through here, so none ever overwrites. The bytes are
finished and synced under a temporary name, which is then hard-linked to the final name:
a link fails rather than replace, so a name another program claims even mid-write
survives. A volume without hard links (exFAT, FAT) gets an exclusive create of the final
name instead, and a failure mid-write there removes only that partial file, which is
ours. Either route raises FileExistsError when the name is taken; each caller maps that
to its own UsageError. The temporary file is always removed.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from cs_errors import UsageError

#: rw-r--r--, before the umask: what an exclusively created output gets, as a fresh
#: file or a hard link's would.
NEW_FILE_MODE = 0o644


def publish_bytes(target: Path, payload: bytes) -> None:
    """Publish `payload` at `target`, whole or not at all; FileExistsError if taken.

    The temporary file sits beside `target`, so the hard link stays on one volume. It is
    created exclusively: a stale file of the same name (a crashed run's, with this pid
    reused) is refused with UsageError and kept, never overwritten or removed.
    """
    temp = target.with_name(f"{target.name}.tmp-{os.getpid()}")
    try:
        handle = temp.open("xb")
    except FileExistsError as exc:
        raise UsageError(
            f"{temp} is left over from an earlier run; remove it and try again"
        ) from exc
    try:
        with handle:
            handle.write(payload)
        publish_file(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def publish_file(tmp: Path, target: Path) -> None:
    """Give the finished file `tmp` the name `target`; FileExistsError if it is taken.

    `tmp` must sit on `target`'s volume, and is removed on every route.
    """
    try:
        _sync(tmp)
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise
        except OSError:
            _copy_exclusive(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _sync(path: Path) -> None:
    """Flush `path`'s bytes to disk, so the name published next never names a hole."""
    # Opened for writing: fsync on a read-only descriptor fails on some platforms.
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _copy_exclusive(tmp: Path, target: Path) -> None:
    """Copy `tmp` into a `target` created here; a failed copy removes only that file."""
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, NEW_FILE_MODE)
    try:
        with os.fdopen(fd, "wb") as dst, tmp.open("rb") as src:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
    except BaseException:
        # The file is ours: the exclusive create above made it a moment ago.
        target.unlink(missing_ok=True)
        raise
