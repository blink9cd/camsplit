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

import subprocess
from collections.abc import Sequence
from typing import Final

from bounded_run import run_bounded

from dk_notify import (
    END_OF_OPTIONS,
    MESSAGE_LIMIT,
    OSASCRIPT,
    TITLE_LIMIT,
    Runner,
    clean_field,
)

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


def confirm(title: str, question: str, run: Runner) -> bool:
    """Ask *question*; True only when it was shown and answered Queue. Never raises."""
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
