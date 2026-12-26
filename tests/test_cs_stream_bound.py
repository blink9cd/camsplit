"""Tests for the memory bound on camsplit's raw stream, `cs_proc.stream_raw`.

The stream is the decode of a whole tape, its frames or its sound, so it is read as it
comes through bounded_run's streaming entry point, under STREAM_MEMORY_LIMIT and its
timeout. The seam is faked where only the wiring is in question; the breach and the
platform refusal are bounded_run's own, raised for real.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_audio  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

#: A bound a child allocating ALLOCATE bytes passes at once.
TIGHT_MIB = 64
ALLOCATE = 512 << 20
#: The seconds a live child here is given.
TIMEOUT_S = 30.0
#: The platforms bounded_run can watch a tree's memory on.
_WATCHABLE = sys.platform in ("darwin", "linux")


class _FakeStream:
    """A bounded stream that yields `chunks`, then raises `outcome` as it ends, if any."""

    def __init__(
        self, chunks: Sequence[bytes], outcome: BaseException | None = None
    ) -> None:
        self._chunks = list(chunks)
        self._outcome = outcome
        self.returncode = 0
        self.stderr = b""

    def __enter__(self) -> _FakeStream:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None and self._outcome is not None:
            raise self._outcome

    def read(self, size: int) -> bytes:
        return self._chunks.pop(0)[:size] if self._chunks else b""


def _faked(stream: _FakeStream) -> Any:
    """Patch bounded_run's streaming entry point to hand back `stream`."""
    return mock.patch.object(cs_proc.bounded_run, "stream_bounded", return_value=stream)


class StreamBoundTests(unittest.TestCase):
    def test_the_bound_and_the_timeout_reach_bounded_run(self) -> None:
        with _faked(_FakeStream([b"abc", b"def"])) as bounded:
            frames = list(cs_proc.stream_raw(("tool", "x"), 3, 7.0))
        self.assertEqual(frames, [b"abc", b"def"])
        bounded.assert_called_once_with(
            ["tool", "x"], timeout=7.0, memory_limit=cs_proc.STREAM_MEMORY_LIMIT
        )

    def test_the_bound_is_a_positive_number_of_bytes(self) -> None:
        self.assertIsInstance(cs_proc.STREAM_MEMORY_LIMIT, int)
        self.assertGreater(cs_proc.STREAM_MEMORY_LIMIT, 0)

    @unittest.skipUnless(
        _WATCHABLE, "a memory bound is watched on macOS and Linux only"
    )
    def test_a_stream_past_its_bound_is_killed_and_named(self) -> None:
        code = (
            f"import time; b = bytearray({ALLOCATE}); b[::4096] = b'x' * len(b[::4096]); "
            "time.sleep(20)"
        )
        with (
            mock.patch.object(cs_proc, "STREAM_MEMORY_LIMIT", TIGHT_MIB << 20),
            self.assertRaisesRegex(
                ProcessError, f"passed its memory bound of {TIGHT_MIB} MiB"
            ) as caught,
        ):
            list(cs_proc.stream_raw([sys.executable, "-c", code], 3, TIMEOUT_S))
        self.assertIsInstance(
            caught.exception.__cause__, cs_proc.bounded_run.MemoryLimitExceeded
        )

    def test_a_watch_that_failed_is_a_process_error_naming_the_bound(self) -> None:
        failed = cs_proc.bounded_run.MemoryWatchFailed(["tool"], 3 << 20)
        bound = cs_proc.STREAM_MEMORY_LIMIT >> 20
        with (
            _faked(_FakeStream([], failed)),
            self.assertRaisesRegex(
                ProcessError,
                f"tool's memory could not be watched against its bound of {bound} MiB",
            ) as caught,
        ):
            list(cs_proc.stream_raw(["tool"], 3, TIMEOUT_S))
        self.assertIs(caught.exception.__cause__, failed)

    def test_an_unsupported_platform_refuses_the_stream_before_it_starts(self) -> None:
        # bounded_run's own refusal, raised for real: it reads sys.platform when the
        # stream is made, before anything is spawned.
        with (
            mock.patch.object(cs_proc.bounded_run.sys, "platform", "plan9"),
            mock.patch.object(subprocess, "Popen") as popen,
            self.assertRaisesRegex(
                ProcessError,
                "tool's memory bound of .* cannot be enforced on this platform",
            ) as caught,
        ):
            list(cs_proc.stream_raw(["tool"], 3, TIMEOUT_S))
        popen.assert_not_called()
        self.assertIsInstance(caught.exception.__cause__, ValueError)


class AudioArgvTests(unittest.TestCase):
    def test_the_sound_is_streamed_with_the_argv_audio_argv_builds(self) -> None:
        seen: list[list[str]] = []

        def fake(argv: Sequence[str], _frame_bytes: int, _timeout: float) -> Any:
            seen.append(list(argv))
            return iter(())

        with (
            mock.patch.object(cs_audio.cs_proc, "require_tool", return_value="ff"),
            mock.patch.object(cs_audio.cs_proc, "stream_raw", side_effect=fake),
        ):
            cs_audio.stream_audio(Path("in.mp4"), 3.0, True)
        self.assertEqual(seen, [cs_audio.audio_argv("ff", Path("in.mp4"))])


if __name__ == "__main__":
    unittest.main()
