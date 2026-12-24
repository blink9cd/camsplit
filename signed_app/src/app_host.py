"""The process-level facts a signed app's commands read, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the pid, the
checkout's entry script, wall and monotonic time, sleeping, launchctl, the bounded
subprocess runner for swift, codesign and git, the two output streams, and the fstab an
installer may hand its agent's environment seam) arrives through a `Host`, so a test
replaces each with a fake and nothing under test reaches the machine. `real_host` builds
this process's.

Entry point assumptions: imported by an app's modules, with this library's ``src/`` and
the shared libraries on `sys.path`, as the app's entry script arranges.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, TextIO

import launchd_agent
from bounded_run import run_bounded
from swgate_model import RunFn
from swgate_signing import git_environment

#: The environment swift, codesign, and git run in: untranslated, with no git location
#: variable, so git answers about the folder named with ``-C`` in words matched as text.
#: It is swift_gate's one `git_environment`, under the name this library's callers import.
tool_environment: Final[Callable[[Mapping[str, str]], dict[str, str]]] = git_environment


def system_tool_environment(env: Mapping[str, str]) -> dict[str, str]:
    """`tool_environment(env)` without `CODESIGN_ALLOCATE` or `DYLD_*` overrides."""
    return {
        key: value
        for key, value in tool_environment(env).items()
        if key != "CODESIGN_ALLOCATE" and not key.upper().startswith("DYLD_")
    }


#: The macOS tools a signed app runs, by absolute path: the system's own copies, never
#: whichever one comes first on PATH. swift and git stay PATH lookups, since which
#: toolchain and git to use is the user's choice. Callers keep naming them bare in an
#: argv (so a fake host sees the tool's name); the real host pins them at the run.
SYSTEM_TOOLS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "codesign": "/usr/bin/codesign",
        "sips": "/usr/bin/sips",
        "iconutil": "/usr/bin/iconutil",
        "ditto": "/usr/bin/ditto",
        "xcrun": "/usr/bin/xcrun",
        "spctl": "/usr/sbin/spctl",
        # Not on PATH at all: LaunchServices' own registration tool.
        "lsregister": (
            "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
            "LaunchServices.framework/Support/lsregister"
        ),
    }
)


def system_tool_argv(argv: Sequence[str]) -> list[str]:
    """`argv` with a bare system tool's name replaced by its `SYSTEM_TOOLS` path.

    Any other first word (swift, git, or a path given in full) is left as given.
    """
    return [SYSTEM_TOOLS.get(argv[0], argv[0]), *argv[1:]]


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `script` is the checkout's entry script, resolved, so the app package beside it and
    the checkout holding it are derived rather than named; `now` is wall time in Unix
    seconds, the clock an app's status file is written in; `clock` is monotonic, for
    deadlines; `run` runs one argv in a folder under a timeout, as swift_gate's runner does;
    `fstab` is the file system table an app's installer may hand the seam deciding what
    its agent's plist sets beside PATH; None names none.
    """

    home: Path
    uid: int
    pid: int
    script: Path
    now: Callable[[], float]
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    launchctl: launchd_agent.Launchctl
    run: RunFn
    out: TextIO
    err: TextIO
    fstab: Path | None


def _run_real(
    argv: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - the real host seam
    """Run `argv` in `cwd` on this machine, bounded, with an untranslated locale.

    A system tool named bare runs from its `SYSTEM_TOOLS` path.
    """
    env = (
        system_tool_environment(os.environ)
        if argv and argv[0] in SYSTEM_TOOLS
        else tool_environment(os.environ)
    )
    return run_bounded(
        system_tool_argv(argv),
        timeout=timeout,
        cwd=cwd,
        env=env,
    )


def real_host(
    script: Path, *, fstab: Path | None
) -> Host:  # pragma: no cover - the real host seam
    """The Host of this process, whose entry script is `script`.

    `fstab` is the app's own choice, named by every caller: signed_app routes nothing.
    """
    if sys.platform != "darwin":
        raise OSError(errno.ENOSYS, "a signed app needs macOS")
    return Host(
        home=Path.home(),
        uid=os.getuid(),
        pid=os.getpid(),
        script=script,
        now=time.time,
        clock=time.monotonic,
        sleep=time.sleep,
        launchctl=launchd_agent.real_launchctl(),
        run=_run_real,
        out=sys.stdout,
        err=sys.stderr,
        fstab=fstab,
    )
