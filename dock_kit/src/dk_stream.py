"""The streamed run: one tool run whose stdout lines reach the drainer as they arrive.

``run_streamed`` runs an argv through ``bounded_run.stream_bounded``, which starts the
tool in a session of its own (so its pid is its process group, the group a Stop
signals), kills the whole tree past the timeout, and keeps the last 64 KiB of stderr.
The caller hears the pid once, through *on_start*, and each stdout line as it comes,
through *on_line*; a callback that raises ends the run, its tree killed, and the error
propagates. Stdout is also kept whole for the summary, up to `MAX_STDOUT_BYTES`; past
that it is dropped and counted, though its lines are still handed on, so progress keeps
arriving. A line longer than `MAX_LINE_BYTES` is kept but not handed on.

Why one byte at a time: the stream's ``read`` blocks until it has as many bytes as were
asked for, so a larger read would hold a progress line back until more output came. The
pipe is buffered underneath, so each read is a copy from memory, not a system call.

`read_progress`, `progress_text` and `record_path` read a run's output for the drainer:
the progress a line renders to (its text and the named groups it was filled from), and
the run's record file named in stdout.

Entry point assumptions: imported with this folder and the sibling ``bounded_run`` and
``atomic_write`` libraries on ``sys.path``. Starts only the process it is handed.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

import bounded_run

import dk_spool
from dk_actions import ProgressReading, ProgressSpec
from dk_history import checked_record_path
from dk_manifest import fill_template
from dk_view_spec import RECORD_GROUP, RecordSpec

#: The stdout kept for the summary; the rest is dropped and counted.
MAX_STDOUT_BYTES: Final = 4 * 1024 * 1024
#: The longest stdout line handed to *on_line*; a longer one is skipped.
MAX_LINE_BYTES: Final = 64 * 1024
_NEWLINE: Final = b"\n"
_ENCODING: Final = "utf-8"
#: A byte that is not valid UTF-8 becomes U+FFFD rather than failing the run.
_ERRORS: Final = "replace"

#: Called once with the tool's pid, which is its process group.
OnStart = Callable[[int], None]
#: Called with each stdout line as it arrives, its line ending removed.
OnLine = Callable[[str], None]


@dataclass(frozen=True)
class StreamedRun:
    """What one finished run gave: its exit code, kept stdout, and stderr's tail.

    *dropped_bytes* counts the stdout past `MAX_STDOUT_BYTES` that was not kept.
    """

    exit_code: int
    stdout: str
    stderr: str = ""
    dropped_bytes: int = 0


class _Lines:
    """Collects a stream's bytes: keeps stdout up to the cap and hands on whole lines."""

    def __init__(self, on_line: OnLine) -> None:
        """Hand each finished line to *on_line*."""
        self._on_line = on_line
        self.kept = bytearray()
        self.dropped = 0
        self._line = bytearray()
        self._overlong = False

    def feed(self, byte: bytes) -> None:
        """Take one byte of stdout."""
        if len(self.kept) < MAX_STDOUT_BYTES:
            self.kept += byte
        else:
            self.dropped += 1
        if byte == _NEWLINE:
            self._emit()
        elif len(self._line) < MAX_LINE_BYTES:
            self._line += byte
        else:
            self._overlong = True

    def finish(self) -> None:
        """Hand on a last line that had no line ending."""
        if self._line or self._overlong:
            self._emit()

    def _emit(self) -> None:
        """Hand on the line collected so far, unless it ran past the cap, and reset."""
        if not self._overlong:
            text = self._line.decode(_ENCODING, _ERRORS)
            self._on_line(text.removesuffix("\r"))
        self._line.clear()
        self._overlong = False


def run_streamed(
    argv: Sequence[str], timeout: float, on_start: OnStart, on_line: OnLine
) -> StreamedRun:
    """Run *argv* under *timeout*, streaming its stdout lines; what the run gave.

    Raises ``subprocess.TimeoutExpired`` past *timeout*, its tree killed and its
    ``stderr`` the tail so far, as ``bounded_run.run_bounded`` does; and whatever a
    callback raised, the tree killed first.
    """
    lines = _Lines(on_line)
    with bounded_run.stream_bounded(
        argv, timeout=timeout, new_process_group=dk_spool.is_win32()
    ) as stream:
        on_start(stream.pid)
        while byte := stream.read(1):
            lines.feed(byte)
        lines.finish()
    # A run that leaves the stream without raising was reaped, so its code is known.
    assert stream.returncode is not None
    return StreamedRun(
        exit_code=stream.returncode,
        stdout=bytes(lines.kept).decode(_ENCODING, _ERRORS),
        stderr=stream.stderr.decode(_ENCODING, _ERRORS),
        dropped_bytes=lines.dropped,
    )


def read_progress(spec: ProgressSpec, line: str) -> ProgressReading | None:
    """*line* read by *spec*: its text and named groups, or None when it does not match."""
    match = spec.pattern.search(line)
    if match is None:
        return None
    values = {name: text or "" for name, text in match.groupdict().items()}
    return ProgressReading(fill_template(spec.template, values), values)


def progress_text(spec: ProgressSpec, line: str) -> str | None:
    """The progress text *line* renders to by *spec*, or None when it does not match."""
    reading = read_progress(spec, line)
    return None if reading is None else reading.text


def record_path(spec: RecordSpec | None, stdout: str) -> str | None:
    """The run's record file, relative to the item, from the last line *spec* matches.

    None when there is no record rule, no line matches, or the path could reach outside
    the item (``dk_history.checked_record_path``, a lexical check only).
    """
    if spec is None:
        return None
    lines = (line.removesuffix("\r") for line in stdout.split("\n"))
    matches = [m for m in map(spec.pattern.search, lines) if m]
    if not matches:
        return None
    folder = matches[-1].group(RECORD_GROUP)
    if folder is None:
        return None
    return checked_record_path(f"{folder}/{spec.file}")
