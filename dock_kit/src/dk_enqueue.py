"""Enqueueing a drop: check each item, expand each folder, ask about a large one, queue.

What a drop runs is the ``run`` action, so only ``run`` expands a folder. Every other item
action is offered on a finished row, whose item is already one job: expanding it again
could undo or accept something other than that row.

Entry point assumptions: imported with this folder and the kit's sibling libraries on
``sys.path``. Touches the state folder, lists the dropped folders, and posts
notifications and the question through the seams it is handed.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import dk_ask
import dk_drain
import dk_expand
import dk_notify
import dk_spool
from dk_accepts import EXPAND_ALBUMS
from dk_actions import RUN
from dk_settings_values import SettingsFileError, read_values

if (
    TYPE_CHECKING
):  # pragma: no cover - annotations only; dk_cli_modes imports this module
    from dk_cli_modes import Context

#: A drop whose folders bring it past this many jobs is asked about first. Above any one
#: artist's albums, below a library's. Not ``Final``: tests lower it.
ASK_ABOVE: int = 50
#: The nouns the question counts in, by what a dropped folder expands to.
_FILE: Final = "file"
_ALBUM: Final = "album"
_ITEM: Final = "item"


def enqueue(
    context: Context,
    items: Sequence[Path],
    action: str,
    *,
    ask: bool,
    file: Path | None = None,
) -> tuple[int, list[dk_spool.Job]]:
    """Queue what *items* stand for, reporting and notifying each item refused.

    Answers the number refused and the jobs queued. A drop past ``ASK_ABOVE`` that the
    person does not confirm queues nothing, and counts as every item refused.
    """
    accepted: list[Path] = []
    files: list[Path] = []
    refused = 0
    for item in items:
        reason = _refusal(context, item)
        if reason is None:
            reason = _expand_into(context, item, action, accepted, files)
        if reason is None:
            continue
        refused += 1
        print(f"refused {item}: {reason}", file=sys.stderr)
        # Dropped from Finder, stderr goes nowhere a person sees, so each refusal is
        # also a notification, titled like a run's by the item's name.
        dk_notify.notify(item.name, f"refused: {reason}", context.seams.notify)
    if _expands(context, action):
        # A folder dropped with something inside it names that thing twice, and so does a
        # link beside its target. Resolved, as the queue stores them, they are one.
        accepted, bad = _resolve_unique(context, accepted)
        refused += bad
        chosen = _resolve_files(files)
        if ask and not _confirmed(context, items, accepted, chosen):
            refused, accepted = len(items), []
    jobs = dk_spool.enqueue(
        context.state, accepted, context.seams.clock_ns, action=action, file=file
    )
    line = f"queued {counted(len(accepted), _ITEM)}"
    print(f"{line}, refused {refused}" if refused else line, file=context.out)
    return refused, jobs


def _expands(context: Context, action: str) -> bool:
    """Whether a folder queued for *action* is expanded."""
    return action == RUN and context.manifest.accepts.expand is not None


def _confirmed(
    context: Context, items: Sequence[Path], accepted: list[Path], chosen: set[Path]
) -> bool:
    """Whether *accepted* may be queued: few enough from folders, or said yes to.

    *chosen* are the files dropped by themselves, which count toward no question.
    """
    if sum(path not in chosen for path in accepted) <= ASK_ABOVE:
        return True
    noun = _FILE
    if context.manifest.accepts.expand == EXPAND_ALBUMS:
        noun = _ITEM if chosen else _ALBUM
    what = counted(len(accepted), noun)
    source = items[0].name if len(items) == 1 else f"{len(items)} dropped items"
    question = f"Queue {what} from {source}?"
    if dk_ask.confirm(context.manifest.action_title, question, context.seams.ask):
        return True
    print(
        f"refused: {what} were not confirmed (--yes queues without asking)",
        file=sys.stderr,
    )
    # The dialog may have closed by itself, or never opened, and osascript ends the same
    # way for both as for Cancel, so a drop that queued nothing always says so.
    dk_notify.notify(
        context.manifest.action_title,
        f"not queued: {what} not confirmed",
        context.seams.notify,
    )
    return False


def _expand_into(
    context: Context,
    item: Path,
    action: str,
    accepted: list[Path],
    files: list[Path],
) -> str | None:
    """Add what *item* queues to *accepted*; why it is refused, or None.

    An item that is itself a file is added to *files* too.

    A folder holding nothing to queue says so, on stderr and in a notification, without
    being refused, and so does one holding folders that could not be read.
    """
    if not _expands(context, action):
        accepted.append(item)
        return None
    accepts, notify = context.manifest.accepts, context.seams.notify
    try:
        library = _library(context) if item.is_dir() else None
        expanded = dk_expand.expand_items(accepts, [item], context.albums, library)
    except (dk_expand.ExpandLimitError, SettingsFileError) as error:
        prefix = "settings file: " if isinstance(error, SettingsFileError) else ""
        return f"{prefix}{error}"
    except OSError as error:
        return f"it cannot be read: {error.strerror}"
    accepted.extend(expanded.items)
    if not os.path.isdir(item):
        files.append(item)
    for name in expanded.skipped:
        print(f"skipped {name} in {item}: it cannot be read", file=sys.stderr)
    if expanded.skipped:
        folders = counted(len(expanded.skipped), "folder")
        dk_notify.notify(
            item.name, f"skipped {folders} inside that cannot be read", notify
        )
    for folder in expanded.empty:
        print(dk_expand.empty_line(accepts, folder), file=sys.stderr)
        dk_notify.notify(folder.name, dk_expand.empty_notice(accepts), notify)
    return None


def _library(context: Context) -> Path | None:
    """The music library the manifest's ``library_setting`` holds, or None when unset.

    Raises SettingsFileError when the stored settings do not read, since a wrong guess at
    the library would split a folder wrongly.
    """
    key = context.manifest.accepts.library_setting
    value = None if key is None else read_values(context.state).get(key)
    # A blank value means the setting is unset; Path("") would be the current folder.
    return Path(value) if isinstance(value, str) and value else None


def _refusal(context: Context, item: Path) -> str | None:
    """Why *item* is not queued, or None; an item that cannot be read is refused too."""
    try:
        return dk_drain.refusal_reason(context.manifest, item)
    except OSError as error:
        # One unreadable item must not stop the rest of the drop from being queued.
        return f"it cannot be read: {error.strerror}"


def _resolve_unique(context: Context, paths: Sequence[Path]) -> tuple[list[Path], int]:
    """Resolve and deduplicate *paths*, refusing any item whose resolve fails."""
    resolved: dict[Path, None] = {}
    refused = 0
    for path in paths:
        try:
            resolved[path.resolve()] = None
        except (OSError, RuntimeError) as error:
            refused += 1
            reason = f"it cannot be read: {type(error).__name__}"
            print(f"refused {path}: {reason}", file=sys.stderr)
            dk_notify.notify(path.name, f"refused: {reason}", context.seams.notify)
    return list(resolved), refused


def _resolve_files(paths: Sequence[Path]) -> set[Path]:
    """Resolve dropped file paths, skipping any that fail (already refused above)."""
    resolved: set[Path] = set()
    for path in paths:
        try:
            resolved.add(path.resolve())
        except (OSError, RuntimeError):
            continue
    return resolved


def counted(number: int, noun: str) -> str:
    """*number* and *noun*, plural unless the number is one, thousands separated."""
    return f"{number} {noun}" if number == 1 else f"{number:,} {noun}s"
