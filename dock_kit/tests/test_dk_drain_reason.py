"""dk_drain: a failed run's summary carries the tool's own reason, from its stderr.

The reason is the last non-blank line the tool wrote to stderr, with the item's full
path cut to the item's name, since a full path names the home folder. Every run's stderr
is also written through to the kit's own stderr, for a person running it by hand. No
test here starts a tool or posts a notification (see ``_dk_seams``).
"""

from __future__ import annotations

import contextlib
import io
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import (  # noqa: E402 - puts the kit and its siblings on sys.path
    COUNTS_STDOUT,
    COUNTS_SUMMARY,
    FakeTool,
)
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported

#: The drainer's own line after each announce, which these tests leave out.
_ANNOUNCED = re.compile(r"announced [0-9]+-[0-9a-f]+: (?:app|runner|none)\n")


class StderrReasonTest(unittest.TestCase):
    """``stderr_reason``: the last non-blank stderr line, the item's path cut to its name."""

    item = Path("/home-for-test/Music/An Album")

    def test_the_last_non_blank_line_with_the_path_cut(self) -> None:
        stderr = f"reading {self.item}\nno MP3 under {self.item}\n\n  \n"
        self.assertEqual(
            dk_drain.stderr_reason(stderr, self.item), "no MP3 under An Album"
        )

    def test_every_occurrence_of_the_path_is_cut(self) -> None:
        stderr = f"{self.item}/01.mp3 and {self.item}/02.mp3 failed\n"
        self.assertEqual(
            dk_drain.stderr_reason(stderr, self.item),
            "An Album/01.mp3 and An Album/02.mp3 failed",
        )

    def test_surrounding_whitespace_is_trimmed(self) -> None:
        self.assertEqual(
            dk_drain.stderr_reason("  error: bad  \r\n", self.item), "error: bad"
        )

    def test_no_line_gives_none(self) -> None:
        for stderr in ("", "\n", "  \n\t\n"):
            with self.subTest(stderr=stderr):
                self.assertIsNone(dk_drain.stderr_reason(stderr, self.item))


class FailedSummaryTest(DrainCase):
    """A failed run's record and notification say why, in the tool's own words."""

    def drain_quietly(self) -> list[dk_history.Record]:
        """Drain with the kit's stderr captured, kept in self.err."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            records = self.drain()
        self.err = err.getvalue()
        return records

    def test_a_failure_with_a_stderr_line_names_its_reason(self) -> None:
        album = self.items / "Album"
        self.tool = FakeTool({"Album": (2, "", f"no MP3 under {album}\n")})
        self.queue("Album")
        (record,) = self.drain_quietly()
        self.assertEqual(record.summary, "failed: no MP3 under Album")
        self.assertEqual(
            self.notifier.posted, [("Album", "failed: no MP3 under Album")]
        )
        self.assertEqual(self.history()[0].summary, "failed: no MP3 under Album")

    def test_a_failure_with_no_stderr_keeps_its_exit_code(self) -> None:
        self.tool = FakeTool({"Album": (2, "", "\n")})
        self.queue("Album")
        (record,) = self.drain_quietly()
        self.assertEqual(record.summary, "failed (exit 2)")

    def test_a_failure_with_a_counts_line_keeps_its_counts(self) -> None:
        self.tool = FakeTool({"Album": (1, COUNTS_STDOUT, "warning: one track\n")})
        self.queue("Album")
        (record,) = self.drain_quietly()
        self.assertEqual(record.summary, f"{COUNTS_SUMMARY}, exit 1")

    def test_a_passing_run_ignores_its_stderr(self) -> None:
        self.tool = FakeTool({"Album": (0, "", "progress\n")})
        self.queue("Album")
        (record,) = self.drain_quietly()
        self.assertEqual(record.summary, "finished (exit 0)")


class StderrPassThroughTest(DrainCase):
    """The tool's stderr reaches the kit's own stderr, whole, after the run."""

    def captured(self) -> str:
        """The kit's stderr over one drain, without the drainer's own announce line."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.drain()
        return _ANNOUNCED.sub("", err.getvalue())

    def test_a_run_s_stderr_is_written_through(self) -> None:
        self.tool = FakeTool({"Album": (2, "", "line one\nline two\n")})
        self.queue("Album")
        self.assertEqual(self.captured(), "line one\nline two\n")

    def test_a_timed_out_run_s_partial_stderr_is_written_through(self) -> None:
        # A partial line is ended, so the announce line after it starts on its own.
        for partial, shown in (
            ("half a line", "half a line\n"),
            (b"in bytes", "in bytes\n"),
        ):
            with self.subTest(partial=partial):
                timeout = subprocess.TimeoutExpired(["tool"], 1, stderr=partial)
                self.tool = FakeTool({"Slow": timeout})
                self.queue("Slow")
                self.assertEqual(self.captured(), shown)
                (self.items / "Slow").rmdir()

    def test_a_timeout_with_no_stderr_writes_nothing(self) -> None:
        self.tool = FakeTool({"Slow": subprocess.TimeoutExpired(["tool"], 1)})
        self.queue("Slow")
        self.assertEqual(self.captured(), "")


class _BrokenStream(io.StringIO):
    """A stderr whose reader has gone: every write raises BrokenPipeError."""

    def write(self, _text: str) -> int:
        raise BrokenPipeError(32, "Broken pipe")


class UnwritableStderrTest(DrainCase):
    """A kit stderr that cannot be written never turns a finished run into a failure."""

    def test_a_run_is_recorded_as_it_ended_whatever_stderr_does(self) -> None:
        closed = io.StringIO()
        closed.close()
        streams: list[object] = [None, _BrokenStream(), closed]
        for index, stream in enumerate(streams):
            name = f"Album {index}"
            with self.subTest(stream=type(stream).__name__):
                self.tool = FakeTool({name: (0, COUNTS_STDOUT, "progress\n")})
                self.queue(name)
                with mock.patch.object(sys, "stderr", stream):
                    (record,) = self.drain()
                self.assertEqual(
                    (record.exit_code, record.summary), (0, COUNTS_SUMMARY)
                )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
