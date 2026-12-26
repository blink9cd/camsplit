"""dk_stream: the streamed run seam, and the helpers that read a run's stdout.

``run_streamed`` is the one real process seam, so these tests start real, short-lived
children: this interpreter running a few lines given with ``-c``, each bounded by a
timeout of seconds. Nothing touches the host beyond those children.
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stream  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_seams is imported

#: Long enough for a child interpreter to start on a loaded machine, short for a test.
_TIMEOUT = 30.0


def _python(code: str) -> list[str]:
    """An argv running *code* in this interpreter, isolated from the caller's paths."""
    return [sys.executable, "-I", "-c", code]


class Recorder:
    """Records the pid on_start gives and every line on_line gives."""

    def __init__(self) -> None:
        self.pids: list[int] = []
        self.lines: list[str] = []

    def run(self, code: str, timeout: float = _TIMEOUT) -> dk_stream.StreamedRun:
        """Run *code* through run_streamed, recording what it hands back."""
        return dk_stream.run_streamed(
            _python(code), timeout, self.pids.append, self.lines.append
        )


class RunStreamedTests(unittest.TestCase):
    """Lines arrive one by one; stdout is kept whole; stderr is the tail."""

    def test_lines_stdout_stderr_and_exit_code(self) -> None:
        recorder = Recorder()
        code = (
            "import sys\n"
            "sys.stdout.buffer.write(b'step 1 of 2\\n')\n"
            "sys.stdout.buffer.flush()\n"
            "sys.stdout.buffer.write('caf\\u00e9\\r\\n'.encode('utf-8'))\n"
            "sys.stdout.buffer.write(b'no newline')\n"
            "sys.stderr.buffer.write(b'oops\\n')\n"
            "sys.exit(3)\n"
        )
        run = recorder.run(code)
        self.assertEqual(run.exit_code, 3)
        self.assertEqual(run.stdout, "step 1 of 2\ncafé\r\nno newline")
        self.assertEqual(run.stderr, "oops\n")
        self.assertEqual(run.dropped_bytes, 0)
        self.assertEqual(recorder.lines, ["step 1 of 2", "café", "no newline"])
        self.assertEqual(len(recorder.pids), 1)

    @unittest.skipIf(
        sys.platform == "win32", "process groups (os.getpgid) are POSIX-only"
    )
    def test_the_child_leads_its_own_process_group(self) -> None:
        recorder = Recorder()
        run = recorder.run("import os; print(os.getpgid(0), os.getpid())")
        pgid, pid = run.stdout.split()
        self.assertEqual(int(pgid), int(pid))
        self.assertEqual(recorder.pids, [int(pid)])

    def test_a_line_is_handed_on_before_the_run_ends(self) -> None:
        # The child waits for a file the first line's callback writes: it ends only if
        # that line arrived while it was still running.
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        flag = folder / "seen"
        code = (
            "import pathlib, sys, time\n"
            "print('first', flush=True)\n"
            f"flag = pathlib.Path({str(flag)!r})\n"
            "deadline = time.monotonic() + 20\n"
            "while not flag.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            "print('seen' if flag.exists() else 'late')\n"
        )

        def touch(line: str) -> None:
            if line == "first":
                flag.write_text("", encoding="utf-8", newline="\n")

        run = dk_stream.run_streamed(_python(code), _TIMEOUT, lambda pid: None, touch)
        self.assertEqual(run.stdout.splitlines(), ["first", "seen"])

    def test_stdout_past_the_cap_is_dropped_and_counted(self) -> None:
        recorder = Recorder()
        with mock.patch.object(dk_stream, "MAX_STDOUT_BYTES", 10):
            run = recorder.run(
                "import sys; sys.stdout.buffer.write(b'0123456789abcdef\\nnext\\n')"
            )
        self.assertEqual(run.stdout, "0123456789")
        self.assertEqual(run.dropped_bytes, len("abcdef\nnext\n"))
        # Lines are still handed on whole past the cap: progress keeps arriving.
        self.assertEqual(recorder.lines, ["0123456789abcdef", "next"])

    def test_an_overlong_line_is_not_handed_on(self) -> None:
        recorder = Recorder()
        with mock.patch.object(dk_stream, "MAX_LINE_BYTES", 4):
            recorder.run("print('short'); print('ok'); print('toolong', end='')")
        self.assertEqual(recorder.lines, ["ok"])

    def test_a_timeout_raises_with_the_stderr_tail(self) -> None:
        recorder = Recorder()
        code = (
            "import sys, time\n"
            "sys.stderr.write('started\\n'); sys.stderr.flush()\n"
            "time.sleep(30)\n"
        )
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            recorder.run(code, timeout=1.0)
        self.assertIn(b"started", caught.exception.stderr or b"")

    def test_a_raising_callback_kills_the_run_and_propagates(self) -> None:
        def explode(line: str) -> None:
            raise OSError("cannot record")

        code = "import time; print('x', flush=True); time.sleep(30)"
        with self.assertRaises(OSError):
            dk_stream.run_streamed(_python(code), _TIMEOUT, lambda pid: None, explode)


class ProgressTextTests(unittest.TestCase):
    """A matching line fills the template; any other line gives None."""

    spec = dk_actions.ProgressSpec(
        re.compile(r"^track (?P<done>\d+) of (?P<total>\d+)(?P<odd>!)?$"),
        "track {done} of {total}{odd}",
    )

    def test_a_match_fills_the_template(self) -> None:
        self.assertEqual(
            dk_stream.progress_text(self.spec, "track 4 of 11"), "track 4 of 11"
        )

    def test_an_unmatched_group_is_empty_and_another_line_is_none(self) -> None:
        self.assertEqual(
            dk_stream.progress_text(self.spec, "track 4 of 11!"), "track 4 of 11!"
        )
        self.assertIsNone(dk_stream.progress_text(self.spec, "synced 2"))

    def test_a_reading_keeps_the_named_groups_beside_the_text(self) -> None:
        reading = dk_stream.read_progress(self.spec, "track 4 of 11")
        self.assertEqual(
            reading,
            dk_actions.ProgressReading(
                "track 4 of 11", {"done": "4", "total": "11", "odd": ""}
            ),
        )
        self.assertIsNone(dk_stream.read_progress(self.spec, "synced 2"))


class RecordPathTests(unittest.TestCase):
    """The record is the last line's folder joined with the file, if it stays inside."""

    spec = dk_view_spec.RecordSpec(
        re.compile(r"^backup: (?P<dir>\S+)/"), "manifest.json"
    )

    def test_the_last_match_wins(self) -> None:
        stdout = "backup: .tool/one/\nother\nbackup: .tool/two/\n"
        self.assertEqual(
            dk_stream.record_path(self.spec, stdout), ".tool/two/manifest.json"
        )

    def test_no_spec_or_no_match_is_none(self) -> None:
        self.assertIsNone(dk_stream.record_path(None, "backup: .tool/one/\n"))
        self.assertIsNone(dk_stream.record_path(self.spec, "nothing here\n"))

    def test_a_hostile_path_is_dropped(self) -> None:
        for stdout in ("backup: ../../x/\n", "backup: /etc/\n"):
            with self.subTest(stdout=stdout):
                self.assertIsNone(dk_stream.record_path(self.spec, stdout))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
