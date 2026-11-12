"""The one place camsplit starts other programs: timeouts, tool lookup, watched children."""

from __future__ import annotations

import contextlib
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

# The shared bounded_run library ships at the repository root as bounded_run/, one level
# above this file's src/ folder. That folder is the one candidate, never a search up the
# ancestors, so a same-named folder above the checkout is never imported; it is appended,
# so nothing in it can shadow the standard library.
sys.path.append(str(Path(__file__).resolve().parents[1] / "bounded_run"))

import bounded_run  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import MissingToolError, ProcessError  # noqa: E402 - same bootstrap

Runner = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]

# How much of a failed program's stderr an error message carries.
STDERR_TAIL_CHARS = 600
# The stderr bytes a watched child's drain keeps: room for the tail's characters even
# if each is four bytes of UTF-8.
_TAIL_BYTES = STDERR_TAIL_CHARS * 4
# How much the drain reads at a time: one pipe buffer's worth. Each read empties the pipe as
# the child fills it, so the child never blocks while a read gathers its bytes.
_READ_BYTES = 64 * 1024
# Seconds a killed child is given to be reaped past its bound: SIGKILL cannot be caught,
# so the wait ends as soon as the system delivers it.
REAP_GRACE_S = 5.0
# Seconds an exited child's stderr drain is waited for, at most: an exited child has
# written everything, so only a grandchild holding the pipe open makes the drain wait.
DRAIN_GRACE_S = 1.0
#: ffmpeg's protocol for a local file, prefixed to every path it is handed.
FILE_PROTOCOL = "file:"


def ffmpeg_file(path: Path) -> str:
    """`path` as ffmpeg and ffprobe must be given it, input or output: a local file.

    Handed over bare, a name is parsed first: one starting `-` is read as an option, and
    one starting `concat:`, `http:` or another protocol's prefix opens that protocol
    instead of the file. ffmpeg's own `file:` protocol takes the rest literally.
    """
    return FILE_PROTOCOL + str(path)


def require_tool(name: str) -> str:
    """Return the absolute path of `name` on PATH, or raise MissingToolError naming it."""
    found = shutil.which(name)
    if found is None:
        raise MissingToolError(f"{name} is required but was not found on PATH")
    return found


def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run argv to completion within `timeout` seconds; raise ProcessError on failure."""
    try:
        # run_bounded, not subprocess.run: on expiry it kills the whole process tree before
        # reading the pipes, so a grandchild holding them open cannot outlast the bound. It
        # also decodes as UTF-8, never with the locale's code page.
        done = bounded_run.run_bounded(list(argv), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ProcessError(f"{argv[0]} timed out after {timeout:g} s") from exc
    if done.returncode != 0:
        tail = done.stderr[-STDERR_TAIL_CHARS:]
        raise ProcessError(f"{argv[0]} exited {done.returncode}: {tail}")
    return done


def stream_raw(
    argv: Sequence[str], frame_bytes: int, timeout: float
) -> Iterator[bytes]:
    """Yield fixed-size frames from argv's stdout; the child is killed past `timeout`.

    `timeout` bounds the whole run, the reading and the wait for the exit together.
    """
    # stdin is DEVNULL so the child cannot swallow the operator's keystrokes, or stop on
    # SIGTTIN in a background job, by reading the caller's terminal.
    child = Watched(argv, timeout, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    try:
        assert child.proc.stdout is not None  # set by stdout=PIPE above
        while chunk := child.proc.stdout.read(frame_bytes):
            if len(chunk) < frame_bytes:
                break  # a partial tail frame is dropped, never padded
            yield chunk
        child.wait()
    finally:
        # Runs on every exit, a reader that stopped early included, so the child never
        # outlives the generator.
        child.reap()
    child.check()


class Watched:
    """A started program under a watchdog: killed at its deadline, its stderr drained.

    A blocking pipe read or write cannot take a timeout itself, so a timer thread kills
    the child at the deadline, which ends the read or write: every blocking call is
    bounded. A second thread drains stderr as the child writes it, keeping only the
    tail, so a child writing a lot there never blocks on a full pipe. The waits use
    what is left of the one deadline, so `timeout` bounds the whole run.
    """

    def __init__(
        self, argv: Sequence[str], timeout: float, *, stdin: int, stdout: int
    ) -> None:
        """Start argv, its watchdog, and its drain; `stdin` and `stdout` are as Popen takes."""
        self.name, self.timeout = argv[0], timeout
        self._deadline = time.monotonic() + timeout
        self.proc = subprocess.Popen(
            list(argv), stdin=stdin, stdout=stdout, stderr=subprocess.PIPE
        )
        self.expired = threading.Event()
        self._tail = bytearray()
        self._drain = threading.Thread(target=self._read_stderr, daemon=True)
        self._drain.start()
        self._timer = threading.Timer(timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _read_stderr(self) -> None:
        """Read stderr to its end, keeping the last _TAIL_BYTES; the drain thread's body."""
        assert self.proc.stderr is not None  # set by stderr=PIPE in __init__
        with self.proc.stderr as pipe:
            while chunk := pipe.read(_READ_BYTES):
                self._tail += chunk
                del self._tail[:-_TAIL_BYTES]

    def _expire(self) -> None:
        """Kill the child as timed out: the watchdog's action, and a wait's past the deadline."""
        self.expired.set()
        self.proc.kill()

    def _remaining(self) -> float:
        """Seconds left before the deadline, never below 0."""
        return max(0.0, self._deadline - time.monotonic())

    def wait(self) -> None:
        """Wait for the child's exit in what is left of the bound; past it, kill it as timed out."""
        try:
            self.proc.wait(timeout=self._remaining())
        except subprocess.TimeoutExpired:
            self._expire()

    def reap(self) -> None:
        """Stop the watchdog, kill the child if it still runs, close its pipes, collect stderr.

        A child that exited has written all its stderr, so the drain finishes at once;
        it is waited for only briefly, since a grandchild may hold the pipe open.
        """
        self._timer.cancel()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=REAP_GRACE_S)
        self._drain.join(timeout=min(self._remaining(), DRAIN_GRACE_S))
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        if self.proc.stdin is not None:
            # Closing flushes what is buffered into a pipe whose reader is gone; that data
            # has nowhere to go, and the exit status or the raised error already says why.
            with contextlib.suppress(BrokenPipeError):
                self.proc.stdin.close()

    def check(self) -> None:
        """ProcessError if the child timed out or exited nonzero, with its stderr's tail."""
        if self.expired.is_set():
            raise ProcessError(f"{self.name} timed out after {self.timeout:g} s")
        if self.proc.returncode != 0:
            tail = bytes(self._tail).decode(errors="replace")[-STDERR_TAIL_CHARS:]
            raise ProcessError(f"{self.name} exited {self.proc.returncode}: {tail}")
