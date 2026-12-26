"""dk_history: a history file that is no regular file is refused, never followed or hung on.

The drainer appends with the drain lock held, and the status and `forget` read the file,
so a pipe named ``history.jsonl`` must be refused at once, and a link must never lead an
append or a read to another file. A history within its cap is walked a line at a time,
never split into one list. Every state folder is made under a temporary folder
(see ``_dk_state``), never under the real home.
"""

from __future__ import annotations

import os
import sys
import threading
import tracemalloc
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_state import StateCase  # noqa: E402 - puts src/ and atomic_write on sys.path
import dk_history  # noqa: E402 - on sys.path once _dk_state is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported
from test_dk_history import record  # noqa: E402 - on sys.path above

#: How long a call on a planted pipe may take before the test calls it hung.
_HANG_TIMEOUT_S = 10.0


def make_fifo(test: unittest.TestCase, path: Path) -> None:
    """Make a FIFO at *path*, or skip *test* on Windows, which has none."""
    if sys.platform == "win32":  # pragma: no cover - the suite runs on POSIX hosts
        test.skipTest("FIFOs are POSIX only")
    else:
        os.mkfifo(path, 0o600)


def release_fifo(fifo: Path) -> None:  # pragma: no cover - only for a hung call
    """Open *fifo*'s writing end and close it, so a reader blocked opening it reads EOF."""
    if sys.platform != "win32":
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))


def raised_within_timeout(
    test: unittest.TestCase, fifo: Path, call: Callable[[], object]
) -> BaseException | None:
    """What *call* raised, or None when it returned; a failure when it hangs.

    The call runs on a thread. One blocked opening *fifo* is let go by opening the pipe's
    other end, so a regression fails the test instead of hanging the suite.
    """
    raised: list[BaseException | None] = []

    def attempt() -> None:
        try:
            call()
        except BaseException as error:  # noqa: BLE001 - handed back to the test to judge
            raised.append(error)
        else:
            raised.append(None)

    worker = threading.Thread(target=attempt, daemon=True)
    worker.start()
    worker.join(_HANG_TIMEOUT_S)
    if worker.is_alive():  # pragma: no cover - reached only when the call regresses
        release_fifo(fifo)
        worker.join(_HANG_TIMEOUT_S)
        test.fail(f"the call hung on the pipe for {_HANG_TIMEOUT_S} s")
    return raised[0]


class HistoryFileCase(StateCase):
    """A made state folder, its history path, and a regular file outside it."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)
        self.history = self.state / dk_history.HISTORY_NAME
        self.outside = self.home / "elsewhere.jsonl"

    def assert_refused(self, fifo: Path, call: Callable[[], object]) -> None:
        """Assert *call* raises OSError at once rather than hanging on *fifo*."""
        self.assertIsInstance(raised_within_timeout(self, fifo, call), OSError)

    def link_to_outside(self) -> bytes:
        """Make the history a link to the outside file, holding one record; its bytes."""
        if sys.platform == "win32":  # pragma: no cover - the suite runs on POSIX hosts
            self.skipTest("symlinks need privileges on Windows")
        data = (dk_history.format_record(record(1)) + "\n").encode("ascii")
        self.outside.write_bytes(data)
        self.history.symlink_to(self.outside)
        return data


class PipeTests(HistoryFileCase):
    """A pipe named like the history is refused by every reader and the append."""

    def test_reading_a_pipe_is_refused_without_hanging(self) -> None:
        make_fifo(self, self.history)
        self.assert_refused(
            self.history, lambda: dk_history.read_history(self.state, 5)
        )

    def test_forgetting_from_a_pipe_is_refused_without_hanging(self) -> None:
        make_fifo(self, self.history)
        self.assert_refused(
            self.history, lambda: dk_history.forget(self.state, [record(1).job_id])
        )

    def test_appending_to_a_pipe_is_refused(self) -> None:
        make_fifo(self, self.history)
        self.assert_refused(
            self.history, lambda: dk_history.append(self.state, record(1))
        )


class LinkTests(HistoryFileCase):
    """A link named like the history never leads a read or a write to its target."""

    def test_an_append_through_a_link_is_refused(self) -> None:
        data = self.link_to_outside()
        with self.assertRaises(OSError):
            dk_history.append(self.state, record(2))
        self.assertEqual(self.outside.read_bytes(), data)
        self.assertTrue(self.history.is_symlink())

    def test_reading_through_a_link_is_refused(self) -> None:
        self.link_to_outside()
        with self.assertRaises(OSError):
            dk_history.read_history(self.state, 5)

    def test_forgetting_through_a_link_is_refused(self) -> None:
        data = self.link_to_outside()
        with self.assertRaises(OSError):
            dk_history.forget(self.state, [record(1).job_id])
        self.assertEqual(self.outside.read_bytes(), data)
        self.assertTrue(self.history.is_symlink())


class FolderTests(HistoryFileCase):
    """A folder named like the history fails the append with the host's own error."""

    def test_an_append_to_a_folder_raises_the_hosts_error(self) -> None:
        self.history.mkdir()
        expected = PermissionError if sys.platform == "win32" else IsADirectoryError
        with self.assertRaises(expected):
            dk_history.append(self.state, record(1))


class CapTests(HistoryFileCase):
    """A history past ``MAX_HISTORY_BYTES`` is refused rather than read whole."""

    def test_a_history_past_the_cap_is_refused(self) -> None:
        dk_history.append(self.state, record(1))
        size = self.history.stat().st_size
        with mock.patch.object(dk_history, "MAX_HISTORY_BYTES", size):
            self.assertEqual(len(dk_history.recent(self.state, 5)), 1)
        with mock.patch.object(dk_history, "MAX_HISTORY_BYTES", size - 1):
            with self.assertRaises(OSError):
                dk_history.read_history(self.state, 5)
            with self.assertRaises(OSError):
                dk_history.forget(self.state, [record(1).job_id])

    def test_the_cap_admits_years_of_runs(self) -> None:
        line = len(dk_history.format_record(record(1))) + 1
        self.assertGreater(dk_history.MAX_HISTORY_BYTES // line, 100 * 365 * 10)


class LineTests(unittest.TestCase):
    """The reader walks the history's lines one at a time, never as one list.

    A history up to ``MAX_HISTORY_BYTES`` of bare newlines would otherwise build a list of
    hundreds of millions of entries on each status call.
    """

    def test_the_lines_are_yielded_lazily(self) -> None:
        lines = dk_history._lines(b"a\nb\n")
        self.assertNotIsInstance(lines, list)
        self.assertIsInstance(lines, Iterator)

    def test_a_long_run_of_newlines_costs_no_list_of_lines(self) -> None:
        data = _NEWLINES * _MANY_LINES
        tracemalloc.start()
        try:
            first = next(iter(dk_history._lines(data)))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(first, b"")
        self.assertLess(peak, _PEAK_BOUND_BYTES)

    def test_the_lines_match_the_split_rule(self) -> None:
        for data in (b"", b"\n", b"a", b"a\n", b"a\n\nb", b"\n\n", b"a\nb\n\n"):
            with self.subTest(data=data):
                self.assertEqual(list(dk_history._lines(data)), split_lines(data))

    @given(st.binary(max_size=64))
    def test_fuzz_lines_match_the_split_rule(self, data: bytes) -> None:
        self.assertEqual(list(dk_history._lines(data)), split_lines(data))


#: A newline, and how many of them make a history whose list of lines is large: a list
#: holds a pointer per line, 32 MiB here, while the lazy reader holds one line at a time.
_NEWLINES = b"\n"
_MANY_LINES = 1 << 22
#: The most the first line may cost to reach, far under the list's 32 MiB.
_PEAK_BOUND_BYTES = 1 << 20


def split_lines(data: bytes) -> list[bytes]:
    """*data*'s lines by the reference rule: split on newlines, no part after a final one."""
    parts = data.split(_NEWLINES)
    if parts[-1] == b"":
        parts.pop()
    return parts


if __name__ == "__main__":  # pragma: no cover - run directly by hand
    unittest.main()
