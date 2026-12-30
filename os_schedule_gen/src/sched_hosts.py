"""Host backend detection, scheduler paths, binary pinning, and subprocess helpers.

Private to os_schedule_gen: consumers reach it through the re-export in
``os_schedule_gen.py``. These are the facts an installer needs about a host; the builders
that render each artifact stay in the parent.

This file runs on Python 3.12 or newer, this repository's floor.
"""

from __future__ import annotations

import ntpath
import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sched_escape import _XML_CONTROL

# Which scheduler a platform installs into. Values are stable strings rather than an
# enum because they are printed in operator-facing messages and asserted in tests.
BACKEND_TASK_SCHEDULER = "task-scheduler"
BACKEND_SYSTEMD = "systemd-user-timer"
BACKEND_LAUNCHD = "launchd-agent"
# Not an install backend: cron is emit-only. A .timer or .plist is a per-job file this
# tool wholly authors, so install and remove touch only what we wrote. `crontab -` is a
# read-modify-write of one shared file that also holds the operator's unrelated jobs, so
# a bug there destroys entries we never wrote. That asymmetry, not any difference in
# expressiveness, is why cron gets a line to paste rather than a fourth installer.
BACKEND_CRON_EMIT = "cron-emit"


def systemd_unit_dir(home: Path, environ: "dict[str, str] | None" = None) -> Path:
    """Where a systemd user unit lives, honoring ``XDG_CONFIG_HOME``.

    Resolved from the injectable *home* rather than the real ``~`` so tests never write
    into the operator's own unit directory, and from ``XDG_CONFIG_HOME`` when set because
    that is where systemd itself looks. Writing to ``~/.config`` on a box that
    relocated it would install a unit systemd never reads, the quietest possible failure.
    """
    env = os.environ if environ is None else environ
    base = env.get("XDG_CONFIG_HOME")
    root = Path(base) if base and Path(base).is_absolute() else home / ".config"
    return root / "systemd" / "user"


def logs_dir(state_dir: Path) -> Path:
    """Where sweep logs live under *state_dir*.

    One definition because three callers need the same directory, and one of them (the
    launchd registrar) must create it long before the sweep that writes into it ever
    runs. A repeated ``"logs"`` literal is how those two locations silently stop
    being the same place.
    """
    return state_dir / "logs"


def select_backend(platform: str, *, has_systemd: bool) -> str:
    """Which scheduling backend *platform* installs into.

    A pure predicate taking the platform and the systemd answer, rather than reading
    ``sys.platform`` and probing inside the installer, so every branch is reachable from
    a test on a single machine. It is also why the POSIX paths are fully covered from a
    Windows box.

    *has_systemd* is consulted only where the platform does not already decide, i.e. on
    the Linux branch; the caller's ``resolve_backend`` is what avoids paying for the
    probe elsewhere.
    """
    if platform == "win32":
        return BACKEND_TASK_SCHEDULER
    if platform == "darwin":
        return BACKEND_LAUNCHD
    return BACKEND_SYSTEMD if has_systemd else BACKEND_CRON_EMIT


def requires_elevation(backend: str) -> bool:
    """True when installing this backend's schedule needs an elevated prompt.

    Only Task Scheduler does. Both POSIX backends install into the invoking user's own
    scope (``systemctl --user``, ``~/Library/LaunchAgents``), so there is no privilege to
    acquire: the Windows elevation gate is genuinely inapplicable off Windows rather
    than being skipped by an exception.
    """
    return backend == BACKEND_TASK_SCHEDULER


def has_systemd_user_manager(
    environ: Mapping[str, str],
    *,
    systemd_run_dir: Path = Path("/run/systemd/system"),
    is_file: Callable[[str], bool] = os.path.isfile,
) -> bool:
    """Return True when pinned systemctl, PID 1 systemd, and the user manager are present."""
    if not any(is_file(path) for path in _SYSTEMCTL_PATHS):
        return False
    if not systemd_run_dir.is_dir():
        return False
    runtime_dir = environ.get("XDG_RUNTIME_DIR", "")
    if not runtime_dir:
        return False
    runtime_path = Path(runtime_dir)
    return runtime_path.is_absolute() and (runtime_path / "systemd").is_dir()


_BACKEND_TO_TARGET: Dict[str, str] = {
    BACKEND_LAUNCHD: "launchd",
    BACKEND_SYSTEMD: "systemd",
    BACKEND_TASK_SCHEDULER: "task-xml",
    BACKEND_CRON_EMIT: "cron",
}


def resolve_install_target(
    requested: Optional[Sequence[str]], platform: str, *, has_systemd: bool
) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(target, None)`` or ``(None, error_message)`` for install/uninstall."""
    if requested:
        unique = list(dict.fromkeys(requested))
        if len(unique) > 1:
            return None, "--install/--uninstall supports one --target at a time"
        target = unique[0]
    else:
        target = _BACKEND_TO_TARGET[select_backend(platform, has_systemd=has_systemd)]
    if target == "cron":
        return (
            None,
            "cron is emit-only; use --stdout or --output-dir and paste the line "
            "into crontab -e",
        )
    return target, None


#: Substrings in stderr that indicate a job is already absent during --uninstall.
_NOT_FOUND_PHRASES: Dict[str, Tuple[str, ...]] = {
    "launchd": ("could not find service", "no such process", "not loaded"),
    "systemd": ("does not exist", "not found", "not loaded"),
    "task-xml": ("cannot find", "not found", "does not exist"),
}
#: Escalating poll intervals (seconds) while waiting for launchd service teardown.
_TEARDOWN_WAITS_S: Tuple[float, ...] = (0.05, 0.1, 0.25, 0.5)
#: Maximum seconds to wait for a booted-out launchd service to disappear.
_TEARDOWN_DEADLINE_S = 5.0
#: Per-command subprocess timeout in seconds for OS scheduler registration commands.
_CMD_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class CommandResult:
    """Captured outcome of one OS scheduler command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def run_subprocess(
    argv: List[str],
) -> CommandResult:  # pragma: no cover - live host seam
    """Execute *argv* directly with a bounded timeout and file sinks."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        completed = subprocess.run(  # reliability: ignore[RL005] file sinks, no pipe
            argv,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            check=False,
            timeout=_CMD_TIMEOUT_SECONDS,
        )
        out.seek(0)
        err.seek(0)
        return CommandResult(
            completed.returncode,
            out.read().decode("utf-8", errors="replace"),
            err.read().decode("utf-8", errors="replace"),
        )


def format_command_argv(argv: Sequence[str], target: str) -> str:
    """Format *argv* for human output using Windows quoting for task-xml."""
    return subprocess.list2cmdline(argv) if target == "task-xml" else shlex.join(argv)


def is_not_found_exit(target: str, returncode: int, stderr: str) -> bool:
    """True when an uninstall command exit indicates the job is already absent."""
    if target == "launchd" and returncode in (3, 113):
        return True
    lowered = stderr.lower()
    return any(phrase in lowered for phrase in _NOT_FOUND_PHRASES.get(target, ()))


def wait_until_absent(
    probe_argv: Sequence[str],
    run_cmd: Callable[[List[str]], CommandResult],
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    target: str,
) -> Optional[str]:
    """Poll *probe_argv* with an escalating wait until absent; return error or None."""
    joined = format_command_argv(probe_argv, target)
    deadline = clock() + _TEARDOWN_DEADLINE_S
    attempt = 0
    while True:
        try:
            result = run_cmd(list(probe_argv))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"could not run {joined}: {exc}"
        if result.returncode != 0 and is_not_found_exit(
            target, result.returncode, result.stderr
        ):
            return None
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit code {result.returncode}"
            return f"command failed ({joined}): {detail}"
        remaining = deadline - clock()
        if remaining <= 0:
            return (
                f"timed out waiting for service teardown ({joined}) after "
                f"{_TEARDOWN_DEADLINE_S:g} s"
            )
        wait = _TEARDOWN_WAITS_S[min(attempt, len(_TEARDOWN_WAITS_S) - 1)]
        sleep(min(wait, remaining))
        attempt += 1


def rollback_created_files(
    paths: Sequence[Path], open_dir: Callable[[Path], Optional[int]]
) -> List[Path]:
    """Best-effort unlink newly created *paths* via ``O_NOFOLLOW``; return any left behind."""
    left_behind: List[Path] = []
    for path in reversed(paths):
        dir_fd: Optional[int] = None
        try:
            dir_fd = open_dir(path.parent)
            if dir_fd is not None:  # pragma: no branch - POSIX always opens an int fd
                os.unlink(path.name, dir_fd=dir_fd)
            else:  # pragma: no cover - Windows lacks dir_fd
                os.unlink(path)
        except FileNotFoundError:
            continue
        except OSError:
            left_behind.append(path)
        finally:
            if dir_fd is not None:  # pragma: no branch - POSIX always opens an int fd
                os.close(dir_fd)
    return left_behind


#: Pinned system paths for ``systemctl`` and default Windows root for ``schtasks.exe``.
_SYSTEMCTL_PATHS = ("/usr/bin/systemctl", "/bin/systemctl")
_DEFAULT_SYSTEM_ROOT = r"C:\Windows"


def resolve_systemctl(is_file: Callable[[str], bool] = os.path.isfile) -> str:
    """Resolve ``systemctl`` to a pinned system path or raise ValueError."""
    for candidate in _SYSTEMCTL_PATHS:
        if is_file(candidate):
            return candidate
    raise ValueError("systemctl was not found at /usr/bin/systemctl or /bin/systemctl")


def resolve_schtasks(environ: Mapping[str, str]) -> str:
    r"""Resolve ``schtasks.exe`` under ``%SystemRoot%\System32``."""
    raw = environ.get("SystemRoot") or environ.get("SYSTEMROOT") or _DEFAULT_SYSTEM_ROOT
    drive, tail = ntpath.splitdrive(raw)
    valid_drive = (
        len(drive) == 2
        and drive[0].isascii()
        and drive[0].isalpha()
        and drive[1] == ":"
    )
    has_control = "\t" in raw or _XML_CONTROL.search(raw) is not None
    normalized_tail = tail.replace("/", "\\")
    parts = normalized_tail.split("\\")
    if (
        not valid_drive
        or tail[:1] not in ("\\", "/")
        or ":" in tail
        or has_control
        or ".." in parts
    ):
        raise ValueError(f"SystemRoot must be a local drive Windows path: {raw!r}")
    return ntpath.join(drive + normalized_tail, "System32", "schtasks.exe")
