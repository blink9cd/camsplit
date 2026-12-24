"""Tests for cs_proc: timeouts, missing tools, raw streaming."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import MissingToolError, ProcessError  # noqa: E402 - same bootstrap

#: The real Popen, kept before any test patches the name, so a spy can call through.
_REAL_POPEN = subprocess.Popen
#: Seconds an early close may take: far under the child's 5 s sleep, far over a kill.
EARLY_CLOSE_BUDGET_S = 2.0
#: More stderr than any pipe buffers, so a child writing it blocks unless it is drained.
FLOOD = "import sys; sys.stderr.write('x' * (1 << 20) + 'END'); sys.stderr.flush(); "
#: The bound a timing test states, and the slack its measured run is allowed past it.
SHORT_TIMEOUT_S, SLACK_S = 0.5, 1.0


class _SilentTimer:
    """A watchdog that never fires, so only the waits can hold the bound."""

    def __init__(self, _interval: float, _action: object) -> None:
        self.daemon = True

    def start(self) -> None:
        """Never fire."""

    def cancel(self) -> None:
        """Nothing to cancel."""


class RunTests(unittest.TestCase):
    def test_run_returns_stdout(self) -> None:
        done = cs_proc.run([sys.executable, "-c", "print('ok')"], timeout=10)
        self.assertEqual(done.stdout.strip(), "ok")

    def test_run_raises_on_nonzero_exit_with_stderr_tail(self) -> None:
        code = "import sys; sys.stderr.write('boom'); sys.exit(3)"
        with self.assertRaisesRegex(ProcessError, "boom"):
            cs_proc.run([sys.executable, "-c", code], timeout=10)

    def test_run_raises_on_timeout(self) -> None:
        with self.assertRaisesRegex(ProcessError, "timed out"):
            cs_proc.run(
                [sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5
            )


class RequireToolTests(unittest.TestCase):
    def test_missing_tool_names_it(self) -> None:
        with self.assertRaisesRegex(MissingToolError, "no-such-tool-xyz"):
            cs_proc.require_tool("no-such-tool-xyz")

    def test_present_tool_returns_path(self) -> None:
        # PATH holds only this interpreter's folder, so the lookup cannot depend on the host.
        here = Path(sys.executable)
        with mock.patch.dict(os.environ, {"PATH": str(here.parent)}):
            self.assertTrue(cs_proc.require_tool(here.name))

    def test_a_fake_tool_is_found_and_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            fake = _fakes.write_fake_tool(bin_dir, "fake-probe", "print('probed')")
            with mock.patch.dict(os.environ, {"PATH": str(bin_dir)}):
                found = cs_proc.require_tool("fake-probe")
            self.assertEqual(Path(found), fake)
            self.assertEqual(cs_proc.run([found], timeout=10).stdout.strip(), "probed")


#: Each `"-i", <expression>` pair in an argv camsplit builds, capturing the expression.
_INPUT_ARG = re.compile(r'"-i",\s*([^,\]\n]+)')
#: The only inputs that may skip ffmpeg_file: ffmpeg's own pipe, which names no file.
_PIPE_INPUT = '"pipe:0"'


class FfmpegFileTests(unittest.TestCase):
    def test_a_path_is_given_the_file_protocol(self) -> None:
        self.assertEqual(cs_proc.ffmpeg_file(Path("tape.mp4")), "file:tape.mp4")

    def test_a_name_like_an_option_or_a_protocol_stays_a_local_file(self) -> None:
        for name in ("-x.mp4", "concat:a.mp4|b.mp4", "http:tape.mp4"):
            with self.subTest(name=name):
                self.assertEqual(cs_proc.ffmpeg_file(Path(name)), "file:" + name)

    def test_no_ffmpeg_input_in_the_source_skips_it(self) -> None:
        # A new call site handing ffmpeg a bare path would read `concat:...` as a
        # protocol and `-x.mp4` as an option; every input goes through ffmpeg_file.
        found = []
        for source in sorted((_HERE.parent / "src").glob("*.py")):
            text = source.read_text(encoding="utf-8")
            found += [(source.name, m) for m in _INPUT_ARG.findall(text)]
        self.assertTrue(found)
        bare = [
            (name, expr)
            for name, expr in found
            if expr != _PIPE_INPUT and not expr.startswith("cs_proc.ffmpeg_file(")
        ]
        self.assertEqual(bare, [])


class StreamRawTests(unittest.TestCase):
    def setUp(self) -> None:
        _fakes.patch_windows_memory_limit(self)

    def test_yields_whole_frames_and_drops_partial_tail(self) -> None:
        code = "import sys; sys.stdout.buffer.write(b'abcdefg')"
        frames = list(cs_proc.stream_raw([sys.executable, "-c", code], 3, timeout=10))
        self.assertEqual(frames, [b"abc", b"def"])

    def test_nonzero_exit_raises_after_stream(self) -> None:
        code = "import sys; sys.stdout.buffer.write(b'abc'); sys.exit(2)"
        with self.assertRaises(ProcessError):
            list(cs_proc.stream_raw([sys.executable, "-c", code], 3, timeout=10))

    def test_timeout_kills_the_process(self) -> None:
        code = "import time; time.sleep(5)"
        with self.assertRaisesRegex(ProcessError, "timed out"):
            list(cs_proc.stream_raw([sys.executable, "-c", code], 3, timeout=0.5))

    def test_a_child_flooding_stderr_is_not_misreported_as_a_timeout(self) -> None:
        # Undrained, the child blocks on a full stderr pipe and is killed at the deadline.
        code = FLOOD + "sys.stdout.buffer.write(b'abc'); sys.exit(3)"
        with self.assertRaises(ProcessError) as caught:
            list(cs_proc.stream_raw([sys.executable, "-c", code], 3, timeout=3))
        message = str(caught.exception)
        self.assertIn("exited 3", message)
        self.assertTrue(message.endswith("END"))

    def test_the_wait_after_the_stream_ends_keeps_the_stated_bound(self) -> None:
        # The child closes its stdout and lives on: the wait for its exit must still end
        # at the deadline, not a full timeout after the read.
        code = "import os, time; os.close(1); time.sleep(30)"
        started = time.monotonic()
        with self.assertRaisesRegex(ProcessError, "timed out after 0.5 s"):
            list(cs_proc.stream_raw([sys.executable, "-c", code], 3, SHORT_TIMEOUT_S))
        self.assertLess(time.monotonic() - started, SHORT_TIMEOUT_S + SLACK_S)

    def test_closing_the_stream_early_kills_the_process(self) -> None:
        # A child still writing when the reader stops must not outlive the generator.
        code = "import sys, time; sys.stdout.buffer.write(b'abc'); sys.stdout.flush(); time.sleep(5)"
        spawned: list[subprocess.Popen[bytes]] = []

        def spy(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
            spawned.append(_REAL_POPEN(*args, **kwargs))
            return spawned[-1]

        with mock.patch.object(subprocess, "Popen", spy):
            frames = cs_proc.stream_raw([sys.executable, "-c", code], 3, timeout=10)
            # Typed as an Iterator; it is a generator, which is what lets a reader close it.
            assert isinstance(frames, Generator)
            self.assertEqual(next(frames), b"abc")
            started = time.monotonic()
            frames.close()
            elapsed = time.monotonic() - started
        # Without the kill, close() would wait out the child's five-second sleep.
        self.assertLess(elapsed, EARLY_CLOSE_BUDGET_S)
        self.assertIsNotNone(spawned[0].returncode)
        self.assertNotEqual(spawned[0].returncode, 0)

    def test_the_child_reads_an_empty_stdin(self) -> None:
        # fd 0 is swapped for a pipe holding bytes, so an inherited stdin would be seen.
        code = "import sys; sys.stdout.write(str(len(sys.stdin.buffer.read())))"
        read_end, write_end = os.pipe()
        os.write(write_end, b"keys")
        os.close(write_end)
        saved = os.dup(0)
        os.dup2(read_end, 0)
        try:
            frames = list(
                cs_proc.stream_raw([sys.executable, "-c", code], 1, timeout=10)
            )
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            os.close(read_end)
        self.assertEqual(frames, [b"0"])


class WatchedTests(unittest.TestCase):
    def test_the_wait_keeps_the_stated_bound_with_the_watchdog_silent(self) -> None:
        # The child closes its stdout and lives on; with the watchdog silent, the wait
        # for its exit must still end at the deadline.
        code = "import os, time; os.close(1); time.sleep(30)"
        started = time.monotonic()
        with mock.patch.object(cs_proc.threading, "Timer", _SilentTimer):
            child = cs_proc.Watched(
                [sys.executable, "-c", code],
                SHORT_TIMEOUT_S,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
            )
            child.wait()
            child.reap()
        with self.assertRaisesRegex(ProcessError, "timed out after 0.5 s"):
            child.check()
        self.assertLess(time.monotonic() - started, SHORT_TIMEOUT_S + SLACK_S)

    def test_reap_leaves_an_exited_child_alone(self) -> None:
        child = cs_proc.Watched(
            [sys.executable, "-c", "pass"],
            10,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
        )
        child.wait()
        child.reap()
        child.check()
        self.assertEqual(child.proc.returncode, 0)
        assert child.proc.stdin is not None  # set by stdin=PIPE above
        self.assertTrue(child.proc.stdin.closed)

    def test_the_tail_keeps_only_the_last_of_a_long_stderr(self) -> None:
        code = "import sys; sys.stderr.write('a' * 5000 + 'z' * 600); sys.exit(1)"
        child = cs_proc.Watched(
            [sys.executable, "-c", code],
            10,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        child.wait()
        child.reap()
        with self.assertRaises(ProcessError) as caught:
            child.check()
        self.assertTrue(str(caught.exception).endswith(": " + "z" * 600))


class KillTreeTests(unittest.TestCase):
    def test_kill_tree_is_bounded_runs_own(self) -> None:
        with mock.patch.object(cs_proc.bounded_run, "kill_tree") as kill:
            cs_proc.kill_tree(4242)
        kill.assert_called_once_with(4242)


if __name__ == "__main__":
    unittest.main()
