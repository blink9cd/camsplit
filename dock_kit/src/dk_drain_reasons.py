"""Why a drained job failed or was refused, and the drainer's own stderr copy of it.

`stderr_reason` gives a failed run's reason from its stderr, as one line fit for a
notification; `refusal_reason` says why the manifest's tool does not take an item; and
`write_through` copies a run's stderr, or the kit's own warning, to the kit's stderr.
``dk_drain`` re-exports all three, so its callers keep ``dk_drain.refusal_reason`` and the
rest.

Entry point assumptions: imported with this folder on ``sys.path``. Reads only the item's
own file-system entry, to say what kind it is, and writes only to its own stderr.
"""

from __future__ import annotations

import sys
from pathlib import Path

import dk_spool
from dk_manifest import Manifest, accepts_item


def stderr_reason(stderr: str, item: Path | None) -> str | None:
    """The last non-blank line of *stderr*, with *item*'s path cut to its name; or None.

    Cut because a full path names the home folder, and the line becomes a notification.
    """
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if not lines:
        return None
    return lines[-1] if item is None else lines[-1].replace(str(item), item.name)


def refusal_reason(manifest: Manifest, item: Path) -> str | None:
    """Why the manifest's tool does not take *item*, or None when it does."""
    if accepts_item(manifest, item):
        return None
    if not item.exists():
        return "it no longer exists"
    if not (item.is_dir() or item.is_file()):
        return "it is neither a file nor a folder"
    kinds = " or ".join(manifest.accepts.extensions)
    if item.is_dir():
        return f"this tool takes {kinds} files, not folders"
    if not kinds:
        return "this tool takes folders, not files"
    if manifest.accepts.folders:
        return f"this tool takes folders or {kinds} files"
    return f"this tool takes {kinds} files"


def _is_strictly_inside(path: Path, folder: Path) -> bool:
    """Whether *path* resolves to an entry strictly inside *folder*."""
    try:
        resolved_folder = folder.resolve()
        resolved_path = path.resolve()
    except (OSError, RuntimeError):
        # Python 3.12 raises RuntimeError on symlink loops in Path.resolve().
        return False
    return resolved_path != resolved_folder and resolved_path.is_relative_to(
        resolved_folder
    )


def job_refusal(manifest: Manifest, job: dk_spool.Job) -> str | None:
    """Why *job* is refused before running its action, or None when it may run."""
    item, name = job.item, job.action
    action = manifest.actions.get(name)
    if action is None:
        return f"no action {name}"
    if action.is_global:
        if item is not None:
            return "global action takes no item"
        if job.file is not None:
            return f"{name} takes no file"
        return None
    if item is None:
        return f"{name} needs an item"
    reason = refusal_reason(manifest, item)
    if reason is not None:
        return reason
    if action.pick_file is None:
        return f"{name} takes no file" if job.file is not None else None
    if job.file is None:
        return f"{name} needs a file"
    if action.pick_file.in_item and not _is_strictly_inside(job.file, item):
        return f"{name} file must be inside {item.name}"
    return None


def write_through(text: str | bytes | None) -> None:
    """Write *text* to the kit's own stderr, for a person running the kit by hand.

    A run's captured stderr, or the kit's own warning. A timed-out run's partial stderr
    may arrive as bytes, or not at all. A text that does not end its line is ended, so
    the next line written (the ``announced`` line) starts on its own. Never raises: the
    text is only a copy for a person at a terminal, and no record depends on it.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    stream = sys.stderr
    if not text or stream is None:
        # None when the kit was started with no stderr at all.
        return
    try:
        stream.write(text if text.endswith("\n") else text + "\n")
        stream.flush()
    except (OSError, ValueError):
        # BrokenPipeError (an OSError) when the reader has gone, ValueError when the
        # stream is closed: either way there is no one to show it to.
        return
