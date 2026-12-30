"""The question a large drop raises: a dialog shown through ``osascript``.

A drop reaches the kit from the Dock app or from Finder, neither with a terminal, so the
question is a macOS dialog either way. As in ``dk_notify``, the words go to AppleScript as
argv items after ``--``, never pasted into the script, so a folder's name cannot change
what runs.

Only a click on Queue is a yes. Cancel, the Return key, no answer within
``ANSWER_SECONDS``, and a dialog that cannot be shown at all are each a no: a drop not
queued is dropped again, where a queue wrongly started is already writing.

Entry point assumptions: imported with this folder and the sibling ``bounded_run``
library on ``sys.path``.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Final

from bounded_run import run_bounded

import dk_spool
from dk_notify import (
    END_OF_OPTIONS,
    MESSAGE_LIMIT,
    OSASCRIPT,
    TITLE_LIMIT,
    Runner,
    clean_field,
)

#: Win32 MessageBoxW flags for the large-drop confirmation dialog.
MB_OKCANCEL: Final = 0x00000001
MB_ICONQUESTION: Final = 0x00000020
MB_SETFOREGROUND: Final = 0x00010000
#: Win32 MessageBoxW return value when the user chooses OK.
IDOK: Final = 1
#: Combined Win32 MessageBoxW flags used by `confirm`.
WIN32_DIALOG_FLAGS: Final = MB_OKCANCEL | MB_ICONQUESTION | MB_SETFOREGROUND
#: Injectable Win32 MessageBoxW seam: (title, question, flags) -> button id.
WinMessageBox = Callable[[str, str, int], int]

#: How long the dialog waits for an answer before it counts as a no.
ANSWER_SECONDS: Final = 300
#: How long ``real_run`` lets osascript take: the wait, then time to close.
TIMEOUT_S: Final = ANSWER_SECONDS + 30.0
#: The exit code osascript ends with when the script raises, as Cancel does.
_DECLINED: Final = 1
_SCRIPT: Final = (
    "on run argv",
    # Without it a dialog from a background process opens behind the front window.
    "tell current application to activate",
    # prose: ignore[item-tag] AppleScript's own list syntax, not a cross-reference
    "set answer to display dialog (item 2 of argv) with title (item 1 of argv)"
    ' buttons {"Cancel", "Queue"} default button "Cancel" cancel button "Cancel"'
    f" giving up after {ANSWER_SECONDS}",
    # Giving up ends the script normally, so it is turned into Cancel's own error.
    "if gave up of answer then error number -128",
    "end run",
)


def dialog_argv(title: str, question: str) -> list[str]:
    """The osascript argv asking *question* under *title*, both cleaned and bounded."""
    argv = [OSASCRIPT]
    for line in _SCRIPT:
        argv += ["-e", line]
    return argv + [
        END_OF_OPTIONS,
        clean_field(title, TITLE_LIMIT),
        clean_field(question, MESSAGE_LIMIT),
    ]


def _win32_message_box(
    title: str, question: str, flags: int
) -> int:  # pragma: no cover - real Win32 UI dialog, replaced in every test
    """Show a native Win32 MessageBoxW dialog and return its button id."""
    if sys.platform != "win32":
        raise OSError("MessageBoxW is Windows-only")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    box = user32.MessageBoxW
    box.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
    ]
    box.restype = ctypes.c_int
    return int(box(None, question, title, flags))


def confirm(
    title: str,
    question: str,
    run: Runner,
    *,
    message_box: WinMessageBox | None = None,
) -> bool:
    """Ask *question*; True only when it was shown and confirmed. Never raises."""
    if dk_spool.is_win32():
        if message_box is not None or run is real_run:
            box = _win32_message_box if message_box is None else message_box
            try:
                return (
                    box(
                        clean_field(title, TITLE_LIMIT),
                        clean_field(question, MESSAGE_LIMIT),
                        WIN32_DIALOG_FLAGS,
                    )
                    == IDOK
                )
            except (OSError, ValueError):
                return False
    try:
        return run(dialog_argv(title, question)) == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def decline(_argv: Sequence[str]) -> int:
    """The runner that answers no without asking, so only a real run shows a dialog."""
    return _DECLINED


def real_run(
    argv: Sequence[str],
) -> int:  # pragma: no cover - the real process seam, replaced in every test
    """Run *argv* under a tree-killing ``TIMEOUT_S`` timeout and return its exit code."""
    return run_bounded(argv, timeout=TIMEOUT_S).returncode
