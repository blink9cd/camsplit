"""Stand-in programs for the suites: a fake tool written into a test's own bin folder.

A suite points PATH at the folder it writes fakes into, so no test runs a real ffmpeg or
ffprobe from the host. Each fake is a shebang script run by this same interpreter.
`FakeToolsCase` is the shared base for suites that run fake tools; it holds no tests.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
import cs_scratch  # noqa: E402 - import follows the sys.path bootstrap above

#: rwxr-xr-x: the user who wrote a fake may rewrite it, and anyone may run it.
EXECUTABLE_MODE = 0o755


def fake_tool_path(bin_dir: Path, name: str) -> Path:
    """The executable path `write_fake_tool` creates for *name* in *bin_dir*."""
    return bin_dir / f"{name}.cmd" if sys.platform == "win32" else bin_dir / name


def write_fake_tool(bin_dir: Path, name: str, body: str) -> Path:
    """Write an executable Python script called `name` into bin_dir and return its path.

    `body` is the script's Python source; it runs under this interpreter, whatever
    python the host's PATH would otherwise find. On Windows a `.cmd` wrapper invokes
    a sibling `.py` file so `shutil.which` finds it and `CreateProcess` can run it.
    """
    if sys.platform == "win32":
        script = bin_dir / f"{name}.py"
        script.write_text(body, encoding="utf-8", newline="\n")
        cmd = bin_dir / f"{name}.cmd"
        cmd.write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0{name}.py" %*\r\n',
            encoding="utf-8",
            newline="",
        )
        return cmd
    path = bin_dir / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8", newline="\n")
    path.chmod(EXECUTABLE_MODE)
    return path


def patch_windows_memory_limit(case: unittest.TestCase) -> None:
    """Drop `memory_limit` on bounded_run calls on Windows, where it is not enforced.

    Platform refusal itself is tested directly in test_cs_native_bounds and
    test_cs_stream_bound; other suites patch it away on Windows so they can exercise
    their own subprocess logic.
    """
    if sys.platform != "win32":
        return
    import bounded_run

    real_run = bounded_run.run_bounded
    real_stream = bounded_run.stream_bounded

    def _win_run(
        argv: list[str],
        *,
        timeout: float,
        memory_limit: int | None = None,
        **kwargs: object,
    ) -> object:
        del memory_limit
        return real_run(argv, timeout=timeout, **kwargs)  # type: ignore[arg-type]

    def _win_stream(
        argv: list[str],
        *,
        timeout: float,
        memory_limit: int | None = None,
        **kwargs: object,
    ) -> object:
        del memory_limit
        return real_stream(argv, timeout=timeout, **kwargs)  # type: ignore[arg-type]

    case.enterContext(
        mock.patch.object(bounded_run, "run_bounded", side_effect=_win_run)
    )
    case.enterContext(
        mock.patch.object(bounded_run, "stream_bounded", side_effect=_win_stream)
    )


class FakeToolsCase(unittest.TestCase):
    """A temporary folder whose bin/ is the whole PATH, so no host tool can run.

    `scratch` names a run folder's clock scratch inside it, not yet created.
    """

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.scratch = self.tmp / "run-01" / ".scratch" / "clock"
        self.enterContext(mock.patch.dict(os.environ, {"PATH": str(self.bin)}))
        # Isolate from the host's /etc/fstab and standard install folders.
        self.enterContext(mock.patch.object(cs_scratch, "LIVE_FSTAB", None))
        self.enterContext(mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()))
        self.enterContext(mock.patch.object(cs_proc, "OLLAMA_APP_DIRS", ()))
        patch_windows_memory_limit(self)

    def _fake(self, name: str, body: str) -> Path:
        """Write the fake tool `name` with Python source `body` into this case's bin/."""
        return write_fake_tool(self.bin, name, body)

    def _remove_fake(self, name: str) -> None:
        """Remove the fake tool `name` from this case's bin/."""
        fake_tool_path(self.bin, name).unlink()
