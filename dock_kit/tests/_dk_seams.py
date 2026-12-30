"""Shared fixture for the drainer and CLI suites: fake seams and a loaded manifest.

Importing this module puts the kit's folder, its ``src/`` and every sibling library the
kit imports as a top-level module on ``sys.path``, all derived from this file's own
location, because the kit's modules never locate them themselves. No fake here starts a
process or posts a notification: the tool run and the notifier are recorders, and every
state folder and home is made under a temporary folder, never the real home.
"""

from __future__ import annotations

import itertools
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

_KIT = Path(__file__).resolve().parent.parent
for _sibling in (
    "atomic_write",
    "bounded_run",
    "help_formatter",
    "run_lock",
    "status_report",
    "stdio_utf8",
    "tray_kit",
    # Only the two app modes import it, lazily; its folder on the path is all they need.
    "signed_app",
):
    sys.path.insert(0, str(_KIT.parent / _sibling))
sys.path.insert(0, str(_KIT / "src"))
sys.path.insert(0, str(_KIT))

import dk_drain  # noqa: E402 - on sys.path from the lines above
import dk_manifest  # noqa: E402 - on sys.path from the lines above
import dk_stream  # noqa: E402 - on sys.path from the lines above
from _dk_fixtures import sample_document  # noqa: E402 - shared manifest document

#: The interpreter the drainer is told to name in each run's argv.
FAKE_PYTHON = "/fake/python"
#: The process group a fake run reports; written to running.json, never signaled.
FAKE_PID = 4242
#: The stdout every passing fake run prints, and the summary it renders to.
COUNTS_STDOUT = (
    "synced 2 · unsynced 0 · unchanged 0 · not found 0 · errors 0 · flagged 1\n"
)
COUNTS_SUMMARY = "2 got lyrics, 1 need a look"

#: What a fake run returns, or raises, for one argv: (exit code, stdout), the same with
#: the stderr it wrote, a whole run, or an error to raise.
Outcome = tuple[int, str] | tuple[int, str, str] | dk_stream.StreamedRun | BaseException


class FakeTool:
    """A fake ``run_item``: records each argv and timeout, then answers or raises.

    Like the real seam it calls ``on_start`` with a pid (FAKE_PID, which no test
    signals) before anything else, and ``on_line`` with each line of the stdout it
    answers with.

    *outcomes* maps an item's folder name to what its run returns or raises; any other
    item exits 0 with COUNTS_STDOUT. *during* runs inside each call, after recording,
    to stand for something that happens while a tool runs.
    """

    def __init__(
        self,
        outcomes: dict[str, Outcome] | None = None,
        during: Callable[[Sequence[str]], None] | None = None,
    ) -> None:
        self.calls: list[tuple[list[str], float]] = []
        self._outcomes = outcomes or {}
        self._during = during

    def __call__(
        self,
        argv: Sequence[str],
        timeout: float,
        on_start: dk_stream.OnStart,
        on_line: dk_stream.OnLine,
    ) -> dk_drain.ItemRun:
        self.calls.append((list(argv), timeout))
        # As the real seam does: the start first, then each stdout line as it comes.
        on_start(FAKE_PID)
        if self._during is not None:
            self._during(argv)
        outcome = self._outcomes.get(Path(argv[4]).name, (0, COUNTS_STDOUT))
        if isinstance(outcome, BaseException):
            raise outcome
        run = (
            outcome
            if isinstance(outcome, dk_stream.StreamedRun)
            else dk_drain.ItemRun(*outcome)
        )
        for line in run.stdout.splitlines():
            on_line(line)
        return run

    def items(self) -> list[str]:
        """The folder names run, in order (the sample command's item is argv[4])."""
        return [Path(argv[4]).name for argv, _timeout in self.calls]


class FakeNotifier:
    """A fake notification runner: records each (title, message) and exits *code*."""

    def __init__(self, code: int = 0) -> None:
        self.posted: list[tuple[str, str]] = []
        self._code = code

    def __call__(self, argv: Sequence[str]) -> int:
        # notification_argv ends with the title and the message.
        self.posted.append((argv[-2], argv[-1]))
        return self._code


def counting_clock(start: int = 1000) -> Callable[[], int]:
    """A fake nanosecond clock that ticks by one on every read."""
    ticks: Iterator[int] = itertools.count(start)
    return lambda: next(ticks)


def counting_iso() -> Callable[[], str]:
    """A fake ISO clock: each read is one second after the last."""
    ticks: Iterator[int] = itertools.count(0)
    return lambda: f"2026-01-01T00:00:{next(ticks):02d}Z"


def fake_seams(
    tool: FakeTool,
    notifier: FakeNotifier,
    acquire: dk_drain.Acquire | None = None,
) -> dk_drain.Seams:
    """Seams built from fakes; the lock is the real private one unless *acquire* is given."""
    seams = dk_drain.Seams(
        run_item=tool,
        notify=notifier,
        clock_ns=counting_clock(),
        now_iso=counting_iso(),
    )
    if acquire is None:
        return seams
    return dk_drain.Seams(
        run_item=seams.run_item,
        notify=seams.notify,
        clock_ns=seams.clock_ns,
        now_iso=seams.now_iso,
        acquire=acquire,
    )


def write_manifest(folder: Path, **changes: object) -> Path:
    """Write the sample manifest (with *changes*) into *folder*; return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "manifest.json"
    text = json.dumps(sample_document(**changes))
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def load_manifest(folder: Path, **changes: object) -> dk_manifest.Manifest:
    """Write and load the sample manifest in *folder*."""
    return dk_manifest.load_manifest(write_manifest(folder, **changes))
