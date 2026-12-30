"""dk_notify: one macOS notification per finished item, through a fake runner.

No test here shows a notification: every `notify` call gets a fake runner. The one live
test runs the real `osascript` with the argv tail `notify` builds but a script that only
returns the title, proving a hostile title crosses the process boundary as one item.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_KIT.parent / "atomic_write"))
sys.path.insert(0, str(_KIT.parent / "bounded_run"))
sys.path.insert(0, str(_KIT / "src"))

import bounded_run  # noqa: E402 - on sys.path from the line above
import dk_manifest_fields  # noqa: E402 - on sys.path from the line above
import dk_notify  # noqa: E402 - on sys.path from the line above
import dk_spool  # noqa: E402 - on sys.path from the line above

#: A title holding a quote, a backslash and a leading dash, the three that break naive quoting.
HOSTILE_TITLE = '-e "do shell script \\"x\\"'
#: An AppleScript that returns its first argv item instead of showing a notification.
_ECHO_SCRIPT = ("on run argv", "return item 1 of argv", "end run")


class Recorder:
    """A fake runner that records each argv and answers with a fixed exit code."""

    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> int:
        self.calls.append(list(argv))
        return self.code


def raising_runner(_argv: Sequence[str]) -> int:
    """A runner whose process could not start."""
    raise OSError("no such program")


def timing_out_runner(argv: Sequence[str]) -> int:
    """A runner whose process outlived its timeout."""
    raise subprocess.TimeoutExpired(list(argv), dk_notify.TIMEOUT_S)


def sent(title: str, message: str) -> list[str]:
    """The argv `notify` hands its runner for *title* and *message*."""
    recorder = Recorder()
    with mock.patch.object(dk_spool, "is_win32", return_value=False):
        dk_notify.notify(title, message, recorder)
    return recorder.calls[0]


class ArgvShapeTests(unittest.TestCase):
    """Title and message travel as argv items after `--`, never in the script text."""

    def test_the_argv_shape(self) -> None:
        argv = sent("Album One", "12 written, 0 need a look")
        self.assertEqual(argv[0], "/usr/bin/osascript")
        self.assertEqual(argv[1:3], ["-e", "on run argv"])
        self.assertEqual(argv[-3:], ["--", "Album One", "12 written, 0 need a look"])
        script = argv[1:-3]
        self.assertEqual(script[0::2], ["-e"] * (len(script) // 2))
        self.assertEqual(script[-1], "end run")

    def test_a_hostile_title_is_one_argv_item(self) -> None:
        argv = sent(HOSTILE_TITLE, "done")
        self.assertEqual(argv[-2], HOSTILE_TITLE)
        self.assertEqual(argv.count(HOSTILE_TITLE), 1)
        for line in argv[1:-3]:
            self.assertNotIn("do shell script", line)

    def test_the_script_never_changes_with_the_fields(self) -> None:
        self.assertEqual(sent("a", "b")[:-2], sent(HOSTILE_TITLE, "-x")[:-2])

    def test_success_is_true(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertTrue(dk_notify.notify("t", "m", Recorder(0)))


class CleaningTests(unittest.TestCase):
    """Control characters are stripped and each field is bounded."""

    def test_control_characters_are_stripped(self) -> None:
        argv = sent("Al\x00bum\n\x1b[31m", "line one\r\nline\ttwo\x7f\ud800")
        self.assertEqual(argv[-2:], ["Album[31m", "line onelinetwo"])

    def test_ordinary_text_passes_unchanged(self) -> None:
        argv = sent("Café – Ünïcödé 🎵", "ok")
        self.assertEqual(argv[-2], "Café – Ünïcödé 🎵")

    def test_an_over_long_title_is_cut(self) -> None:
        title = sent("t" * 500, "m")[-2]
        self.assertEqual(len(title), dk_notify.TITLE_LIMIT)
        self.assertTrue(title.endswith(dk_manifest_fields.ELLIPSIS))

    def test_an_over_long_message_is_cut(self) -> None:
        message = sent("t", "m" * 500)[-1]
        self.assertEqual(len(message), dk_notify.MESSAGE_LIMIT)
        self.assertTrue(message.endswith(dk_manifest_fields.ELLIPSIS))

    def test_fields_at_the_limit_are_kept_whole(self) -> None:
        title = "t" * dk_notify.TITLE_LIMIT
        message = "m" * dk_notify.MESSAGE_LIMIT
        self.assertEqual(sent(title, message)[-2:], [title, message])

    def test_the_limits(self) -> None:
        self.assertEqual((dk_notify.TITLE_LIMIT, dk_notify.MESSAGE_LIMIT), (64, 200))

    def test_a_field_is_cut_after_stripping(self) -> None:
        title = sent("\n" * 100 + "short", "m")[-2]
        self.assertEqual(title, "short")


class FailureTests(unittest.TestCase):
    """A failed notification is False, never an exception."""

    def test_a_nonzero_exit_is_false(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertFalse(dk_notify.notify("t", "m", Recorder(1)))

    def test_an_os_error_is_false(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertFalse(dk_notify.notify("t", "m", raising_runner))

    def test_a_timeout_is_false(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertFalse(dk_notify.notify("t", "m", timing_out_runner))


@unittest.skipUnless(Path("/usr/bin/osascript").exists(), "needs macOS osascript")
class LiveBoundaryTests(unittest.TestCase):
    """The real osascript receives a hostile title as its first argv item, unchanged."""

    def test_the_title_reaches_osascript_whole(self) -> None:
        tail = sent(HOSTILE_TITLE, "-m")[-3:]
        argv = ["/usr/bin/osascript"]
        for line in _ECHO_SCRIPT:
            argv += ["-e", line]
        result = bounded_run.run_bounded(argv + tail, timeout=dk_notify.TIMEOUT_S)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), HOSTILE_TITLE)
