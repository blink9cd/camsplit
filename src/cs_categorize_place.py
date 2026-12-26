"""Placing one categorized clip: its copy or hard link, its text record, its scratch reads.

`copy_clip` copies a clip into a part file it creates and publishes it; `link_clip` hard
links it instead; `publish_text` publishes the clip's text record beside it. None writes
over a file: a name another program holds is refused with `taken`'s error. `in_scratch`
runs one read in a fresh, empty temporary folder outside the work area and removes the
folder on every way out. `cs_categorize` runs them clip by clip.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import cs_cut
import cs_names
from cs_errors import UsageError
from cs_publish import publish_bytes, publish_file

#: The text record's suffix.
TXT_SUFFIX = ".txt"


def taken(path: Path) -> UsageError:
    """The error for a name another program holds: it is never written over."""
    return UsageError(f"{path} is taken; a file is never written over")


def copy_clip(source: Path, dest: Path) -> None:
    """Copy `source` into a part file created here, then publish it as `dest`."""
    part = cs_cut.part_path(dest)
    try:
        handle = part.open("xb")
    except FileExistsError as exc:
        # Not ours, so it is left as it is.
        raise taken(part) from exc
    try:
        with handle, source.open("rb") as src:
            shutil.copyfileobj(src, handle)
    except BaseException:
        # The part is ours: the exclusive open above made it.
        part.unlink(missing_ok=True)
        raise
    try:
        publish_file(part, dest)
    except FileExistsError as exc:
        raise taken(dest) from exc


def link_clip(source: Path, dest: Path) -> None:
    """Hard-link `source` as `dest`; a refused link says a copy needs no shared volume."""
    try:
        os.link(source, dest)
    except FileExistsError as exc:
        raise taken(dest) from exc
    except OSError as exc:
        cross = " (another volume)" if exc.errno == errno.EXDEV else ""
        raise UsageError(
            f"cannot link {dest} to {source}{cross}: {exc.strerror or cs_names.error_text(exc)}; "
            "run without --link to copy instead, which needs no shared volume"
        ) from exc


def in_scratch[T](
    read: Callable[[Path], T],
    failed: Callable[[str], T],
    folders: Sequence[Path] = (),
) -> tuple[T, str | None]:
    """`read` given a fresh, empty temporary folder, then why the folder stayed, if it did.

    Only making the folder and the read make a failed read. The folder is removed on
    every way out; an error removing it is returned for the clip to report, and never
    replaces an error the read raised. Each error is told with no path of `folders`
    (the clip's folder and the run folder, say) or of the machine's own folders in it,
    its file names spelled as they are (cs_names.error_text) so each can be found.
    """

    def hidden(exc: OSError) -> str:
        return cs_names.hide_machine(cs_names.error_text(exc), folders)

    try:
        holder = tempfile.TemporaryDirectory(prefix="camsplit-")
    except OSError as exc:
        return failed(hidden(exc)), None
    left = None
    try:
        try:
            result = read(Path(holder.name))
        except OSError as exc:
            result = failed(hidden(exc))
    finally:
        try:
            holder.cleanup()
        except OSError as exc:
            left = hidden(exc)
    return result, left


def place_clip(source: Path, dest: Path, *, link: bool) -> None:
    """Create *dest*'s parent folder and copy or hard-link *source* to *dest*."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    (link_clip if link else copy_clip)(source, dest)


def publish_text(dest: Path, text: str, *, txt_path: Path | None = None) -> None:
    """Publish the clip's text record beside its copy or at *txt_path*."""
    txt = dest.with_suffix(TXT_SUFFIX) if txt_path is None else txt_path
    txt.parent.mkdir(parents=True, exist_ok=True)
    try:
        publish_bytes(txt, text.encode("utf-8"))
    except FileExistsError as exc:
        raise taken(txt) from exc
