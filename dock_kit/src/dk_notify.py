"""One macOS notification per finished item, posted through ``osascript``.

The title and message go to AppleScript as argv items after ``--``, never pasted into the
script text, so a quote, a backslash or a leading dash in an item's name cannot change
what runs. Each field has its control characters stripped and is bounded, so a name
holding a line break cannot forge a second line and a lone surrogate or NUL cannot stop
the argv from being built. Nothing here builds a file path into a notification: the
caller passes the item folder's name as the title, never a full path, which names the
home folder. Phase 1 notifications carry no click action.

The process runner is a seam: tests pass a fake, so a test run never shows a
notification, and ``real_run`` is the one real seam.

Entry point assumptions: imported with this folder and the sibling ``bounded_run``
library on ``sys.path`` (the caller puts them there; this module never locates them).
"""

from __future__ import annotations

import subprocess
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Final

from bounded_run import run_bounded

import dk_spool
from dk_manifest_fields import cut_to_limit

#: Runs one argv and returns its exit code; tests pass a fake.
Runner = Callable[[Sequence[str]], int]
#: Runs one argv with a timeout and child environment (matching desktop_notify.RunCmd).
WinRunner = Callable[[Sequence[str], float, Mapping[str, str]], int]


OSASCRIPT: Final = "/usr/bin/osascript"
#: How long ``real_run`` lets osascript take before its process tree is killed.
TIMEOUT_S: Final = 10.0
#: The most characters a title holds; the banner shows little more anyway.
TITLE_LIMIT: Final = 64
#: The most characters a message holds.
MESSAGE_LIMIT: Final = 200
END_OF_OPTIONS: Final = "--"
#: Unicode categories stripped from a field: controls (line breaks, escapes, NUL) and
#: lone surrogates, which cannot be encoded into an argv item.
_STRIPPED_CATEGORIES: Final = frozenset({"Cc", "Cs"})
_SCRIPT: Final = (
    "on run argv",
    # prose: ignore[item-tag] AppleScript's own list syntax, not a cross-reference
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)


def clean_field(text: str, limit: int) -> str:
    """*text* with control characters stripped, cut to *limit* ending in an ellipsis."""
    kept = "".join(
        char for char in text if unicodedata.category(char) not in _STRIPPED_CATEGORIES
    )
    return cut_to_limit(kept, limit)


def notification_argv(title: str, message: str) -> list[str]:
    """The osascript argv posting *message* under *title*, both cleaned and bounded."""
    argv = [OSASCRIPT]
    for line in _SCRIPT:
        argv += ["-e", line]
    return argv + [
        END_OF_OPTIONS,
        clean_field(title, TITLE_LIMIT),
        clean_field(message, MESSAGE_LIMIT),
    ]


def _notify_win32(
    title: str,
    message: str,
    run: Runner,
    *,
    app_id: str | None = None,
    win_run: WinRunner | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Windows toast notifications are unavailable in this export; return False."""
    del title, message, run, app_id, win_run, environ
    return False


def notify(
    title: str,
    message: str,
    run: Runner,
    *,
    app_id: str | None = None,
    win_run: WinRunner | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Post *message* under *title*; True only when the platform accepted it. Never raises."""
    if dk_spool.is_win32():
        return _notify_win32(
            title, message, run, app_id=app_id, win_run=win_run, environ=environ
        )
    try:
        return run(notification_argv(title, message)) == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        # A notification is a courtesy: a missing osascript, an argv the OS refuses or a
        # timeout must never stop the drainer, so each is reported as False.
        return False


def real_run(
    argv: Sequence[str],
) -> int:  # pragma: no cover - the real process seam, replaced in every test
    """Run *argv* under a tree-killing ``TIMEOUT_S`` timeout and return its exit code."""
    return run_bounded(argv, timeout=TIMEOUT_S).returncode
