"""The one place camsplit starts other programs: timeouts, memory bounds, tool lookup.

A child it streams from runs under bounded_run's streaming entry point, and one it
streams into is watched here (Watched), so none outlives its bound.
"""

from __future__ import annotations

import contextlib
import math
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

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
# Bytes in a mebibyte, the unit a memory bound is named in.
_MIB = 1 << 20
#: The memory a raw stream's process tree may use: far over what it needs, so only a
#: runaway trips it. Measured on ffmpeg 9, plainly and under guard malloc, decoding a
#: 60 s 720x480 clip and a 20 s 1920x1080 one to the feature planes, a stamp read's gray
#: crop, and the 8 kHz sound: the picture reads peaked at 39 / 95 MiB on the first and
#: 109 / 164 MiB on the second, the sound at 21 / 40 MiB. A larger picture costs more;
#: the bound leaves room for that without having been measured there.
STREAM_MEMORY_LIMIT = 2 << 30
#: Upper bound in seconds for any duration-scaled subprocess timeout (4 hours).
MAX_DURATION_TIMEOUT_S = 14400.0
# Where bounded_run refuses a memory bound before spawning: its module and function.
_MEMORY_MODULE, _MEMORY_CHECK = "boundedrun_memory", "memory_bound"


def cap_timeout(seconds: float, *, maximum: float = MAX_DURATION_TIMEOUT_S) -> float:
    """Return `seconds` capped at `maximum`, falling back to `maximum` if non-finite."""
    if not math.isfinite(seconds):
        return maximum
    return min(seconds, maximum)


def ffmpeg_file(path: Path) -> str:
    """`path` as ffmpeg and ffprobe must be given it, input or output: a local file.

    Handed over bare, a name is parsed first: one starting `-` is read as an option, and
    one starting `concat:`, `http:` or another protocol's prefix opens that protocol
    instead of the file. ffmpeg's own `file:` protocol takes the rest literally.
    """
    return FILE_PROTOCOL + str(path)


#: Standard macOS and POSIX install folders probed when PATH is minimal (GUI launches).
STANDARD_TOOL_DIRS: Final[tuple[Path, ...]] = (
    ()
    if sys.platform == "win32"
    else (
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        Path("/usr/bin"),
        Path("/bin"),
    )
)
#: Extra install folders holding the Ollama CLI inside the desktop app bundle.
OLLAMA_APP_DIRS: Final[tuple[Path, ...]] = (
    ()
    if sys.platform == "win32"
    else (Path("/Applications/Ollama.app/Contents/Resources"),)
)


def _is_executable_file(path: Path) -> bool:
    """True when *path* is an existing regular file with execute permission."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and os.access(path, os.X_OK)


def find_tool(name: str, *, standard_dirs: Sequence[Path] | None = None) -> str | None:
    """Locate *name* on PATH, falling back to standard install folders for GUI launches."""
    found = shutil.which(name)
    if found is not None:
        return found
    if not name or "/" in name or "\\" in name or "\x00" in name:
        return None
    dirs: Sequence[Path]
    if standard_dirs is not None:
        dirs = standard_dirs
    elif name == "ollama":
        dirs = (*STANDARD_TOOL_DIRS, *OLLAMA_APP_DIRS)
    else:
        dirs = STANDARD_TOOL_DIRS
    for folder in dirs:
        candidate = folder / name
        if _is_executable_file(candidate):
            return str(candidate)
    return None


def require_tool(name: str) -> str:
    """Return the absolute path of `name` on PATH or standard folders, else MissingToolError."""
    found = find_tool(name)
    if found is None:
        raise MissingToolError(
            f"{name} is required but was not found on PATH or standard install folders"
        )
    return found


def kill_tree(pid: int) -> None:
    """Kill process `pid` and every descendant; on POSIX `pid` must lead its own group.

    For a long-running child camsplit started itself with `start_new_session=True`, such
    as its private Ollama server, whose runner processes must not outlive it.
    """
    bounded_run.kill_tree(pid)


def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run argv to completion within `timeout` seconds; raise ProcessError on failure."""
    try:
        # run_bounded, not subprocess.run: on expiry it kills the whole process tree before
        # reading the pipes, so a grandchild holding them open cannot outlast the bound. It
        # also decodes as UTF-8, never with the locale's code page.
        done = bounded_run.run_bounded(list(argv), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ProcessError(f"{argv[0]} timed out after {timeout:g} s") from exc
    return _succeeded(argv, done)


def run_bounded(
    argv: Sequence[str], timeout: float, *, memory_limit: int
) -> subprocess.CompletedProcess[str]:
    """Run argv as `run` does, its process tree also held under `memory_limit` bytes.

    Past the bound the tree is killed and ProcessError says so; so it is when the bound
    cannot be watched, since the child would otherwise run on with no bound at all.
    """
    with bounded_errors(argv, timeout, memory_limit):
        done = bounded_run.run_bounded(
            list(argv), timeout=timeout, memory_limit=memory_limit
        )
    return _succeeded(argv, done)


def run_bounded_pipe(
    argv: Sequence[str], payload: bytes, timeout: float, *, memory_limit: int
) -> None:
    """Run argv feeding `payload` on stdin under timeout and `memory_limit` bytes."""
    with bounded_errors(argv, timeout, memory_limit):
        done = bounded_run.run_bounded_bytes(
            list(argv),
            timeout=timeout,
            stdin_bytes=payload,
            memory_limit=memory_limit,
        )
    if done.returncode != 0:
        tail = done.stderr.decode(errors="replace")[-STDERR_TAIL_CHARS:]
        raise ProcessError(f"{argv[0]} exited {done.returncode}: {tail}")


@contextlib.contextmanager
def bounded_errors(
    argv: Sequence[str], timeout: float, memory_limit: int
) -> Iterator[None]:
    """Word each way a bounded run of argv can fail as a ProcessError naming its bound.

    A timeout, a breach, a watch that failed, and a platform that cannot watch the bound;
    any other ValueError is a defect of its own and propagates unchanged.
    """
    bound = f"{memory_limit // _MIB} MiB"
    try:
        yield
    except subprocess.TimeoutExpired as exc:
        raise ProcessError(f"{argv[0]} timed out after {timeout:g} s") from exc
    except bounded_run.MemoryLimitExceeded as exc:
        raise ProcessError(f"{argv[0]} passed its memory bound of {bound}") from exc
    except bounded_run.MemoryWatchFailed as exc:
        raise ProcessError(
            f"{argv[0]} was stopped: {argv[0]}'s memory could not be watched against "
            f"its bound of {bound}"
        ) from exc
    except ValueError as exc:
        if not _refused_for_platform(exc, memory_limit):
            raise
        raise ProcessError(
            f"{argv[0]} was not started: {argv[0]}'s memory bound of {bound} cannot be "
            "enforced on this platform"
        ) from exc


def _refused_for_platform(exc: ValueError, memory_limit: int) -> bool:
    """Whether `exc` is bounded_run refusing, before spawning, a platform it cannot watch.

    bounded_run raises that refusal as a plain ValueError, with no type of its own, from
    its pre-spawn check `memory_bound`; that check also refuses a limit that is not a
    positive int. So the refusal is a ValueError whose innermost frame is that check, for
    a limit the check accepts. Any other ValueError, Popen's refusal of an argument
    holding a NUL say, is a defect of its own and is left to propagate unchanged.
    """
    frame = exc.__traceback__
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    raised_by_check = (
        frame is not None
        and frame.tb_frame.f_code.co_name == _MEMORY_CHECK
        and frame.tb_frame.f_globals.get("__name__") == _MEMORY_MODULE
    )
    limit_ok = not isinstance(memory_limit, bool) and memory_limit > 0
    return raised_by_check and limit_ok


def _succeeded(
    argv: Sequence[str], done: subprocess.CompletedProcess[str]
) -> subprocess.CompletedProcess[str]:
    """`done`, or ProcessError carrying its stderr's tail when it exited nonzero."""
    if done.returncode != 0:
        tail = done.stderr[-STDERR_TAIL_CHARS:]
        raise ProcessError(f"{argv[0]} exited {done.returncode}: {tail}")
    return done


def stream_raw(
    argv: Sequence[str], frame_bytes: int, timeout: float
) -> Iterator[bytes]:
    """Yield fixed-size frames from argv's stdout; the child is killed past its bounds.

    `timeout` bounds the whole run, the reading and the wait for the exit together, and
    STREAM_MEMORY_LIMIT the memory of the child's whole process tree; either kill is a
    ProcessError naming it, as is a nonzero exit, with its stderr's tail. A partial tail
    frame is dropped, never padded.
    """
    with bounded_errors(argv, timeout, STREAM_MEMORY_LIMIT):
        # bounded_run gives the child an empty stdin, so it cannot swallow the operator's
        # keystrokes, and kills its tree when the generator is closed early, so the child
        # never outlives it.
        with bounded_run.stream_bounded(
            list(argv), timeout=timeout, memory_limit=STREAM_MEMORY_LIMIT
        ) as stream:
            while len(chunk := stream.read(frame_bytes)) == frame_bytes:
                yield chunk
    if stream.returncode != 0:
        tail = stream.stderr.decode(errors="replace")[-STDERR_TAIL_CHARS:]
        raise ProcessError(f"{argv[0]} exited {stream.returncode}: {tail}")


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
            # Windows reports that closed pipe as EINVAL (OSError) rather than BrokenPipeError.
            with contextlib.suppress(OSError):
                self.proc.stdin.close()

    def check(self) -> None:
        """ProcessError if the child timed out or exited nonzero, with its stderr's tail."""
        if self.expired.is_set():
            raise ProcessError(f"{self.name} timed out after {self.timeout:g} s")
        if self.proc.returncode != 0:
            tail = bytes(self._tail).decode(errors="replace")[-STDERR_TAIL_CHARS:]
            raise ProcessError(f"{self.name} exited {self.proc.returncode}: {tail}")
