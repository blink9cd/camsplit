"""Opt-in host install and uninstall plans for os_schedule_gen.

Private to os_schedule_gen: loaded by ``sched_cli`` only when ``--install`` or
``--uninstall`` is requested. Every host effect (platform, home directory, UID,
environment, systemd presence, and subprocess execution) flows through
:class:`InstallHost` so tests are 100% host-isolated and exercise every OS branch
from a single machine.

Entry point assumptions: called by ``sched_cli.run`` after input validation; stays at
the Python 3.9 floor like the rest of the package.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

import os_schedule_gen as sa
from sched_render import Files

#: Per-command subprocess timeout in seconds for OS scheduler registration commands.
_CMD_TIMEOUT_SECONDS = 30
#: Mode used when creating missing destination or log directories.
_DIR_MODE = 0o700
#: Flags for opening destination directories on POSIX without following symlinks.
_DIR_OPEN_FLAGS = (
    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
)
#: Staging folder under home for Task Scheduler XML files during --install/--uninstall.
_TASK_STAGE_DIR = ".os_schedule_gen"
#: Exit codes matching sched_cli.
_EXIT_OK, _EXIT_EXISTS, _EXIT_BAD_INPUT = 0, 1, 2

_BACKEND_TO_TARGET: Dict[str, str] = {
    sa.BACKEND_LAUNCHD: "launchd",
    sa.BACKEND_SYSTEMD: "systemd",
    sa.BACKEND_TASK_SCHEDULER: "task-xml",
    sa.BACKEND_CRON_EMIT: "cron",
}


@dataclass(frozen=True)
class CommandResult:
    """Captured outcome of one OS scheduler command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class PlanCommand:
    """One OS scheduler command in an install or uninstall plan."""

    argv: Tuple[str, ...]
    ignore_failure: bool = False


@dataclass(frozen=True)
class InstallHost:
    """Injectable host seam for platform detection, paths, and command execution."""

    platform: str
    home: Path
    uid: int
    environ: Dict[str, str]
    has_systemd: bool
    run_cmd: Callable[[List[str]], CommandResult]


@dataclass(frozen=True)
class InstallPlan:
    """Everything ``--install`` needs to preview or apply."""

    target: str
    directories: Tuple[Path, ...]
    files: Tuple[Tuple[Path, bytes], ...]
    commands: Tuple[PlanCommand, ...]


@dataclass(frozen=True)
class UninstallPlan:
    """Everything ``--uninstall`` needs to preview or apply."""

    target: str
    pre_commands: Tuple[PlanCommand, ...]
    files: Tuple[Path, ...]
    post_commands: Tuple[PlanCommand, ...]


def _run_subprocess(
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


def default_host() -> InstallHost:  # pragma: no cover - live host seam
    """Build an :class:`InstallHost` bound to the current machine."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return InstallHost(
        platform=sys.platform,
        home=Path.home(),
        uid=uid,
        environ=dict(os.environ),
        has_systemd=shutil.which("systemctl") is not None,
        run_cmd=_run_subprocess,
    )


def resolve_install_target(
    requested: Optional[Sequence[str]], host: InstallHost
) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(target, None)`` or ``(None, error_message)`` for install/uninstall."""
    if requested:
        unique = list(dict.fromkeys(requested))
        if len(unique) > 1:
            return None, "--install/--uninstall supports one --target at a time"
        target = unique[0]
    else:
        backend = sa.select_backend(host.platform, has_systemd=host.has_systemd)
        target = _BACKEND_TO_TARGET[backend]
    if target == "cron":
        return (
            None,
            "cron is emit-only; use --stdout or --output-dir and paste the line "
            "into crontab -e",
        )
    return target, None


def build_install_plan(
    target: str,
    name: str,
    rendered: Files,
    host: InstallHost,
    *,
    log_dir: Optional[str],
    force: bool,
) -> InstallPlan:
    """Build the install plan (directories, files, registration commands) for *target*."""
    if target == "launchd":
        plist_path = sa.launchd_plist_path(host.home, name)
        dirs: List[Path] = [plist_path.parent]
        if log_dir is not None:
            dirs.append(Path(log_dir))
        cmds: List[PlanCommand] = []
        if force:
            cmds.append(
                PlanCommand(
                    ("launchctl", "bootout", f"gui/{host.uid}/{name}"),
                    ignore_failure=True,
                )
            )
        cmds.append(
            PlanCommand(("launchctl", "bootstrap", f"gui/{host.uid}", str(plist_path)))
        )
        return InstallPlan(
            target=target,
            directories=tuple(dirs),
            files=((plist_path, rendered[0][1]),),
            commands=tuple(cmds),
        )
    if target == "systemd":
        unit_dir = sa.systemd_unit_dir(host.home, host.environ)
        return InstallPlan(
            target=target,
            directories=(unit_dir,),
            files=tuple((unit_dir / fname, data) for fname, data in rendered),
            commands=(
                PlanCommand(("systemctl", "--user", "daemon-reload")),
                PlanCommand(
                    ("systemctl", "--user", "enable", "--now", f"{name}.timer")
                ),
            ),
        )
    stage_dir = host.home / _TASK_STAGE_DIR
    xml_path = stage_dir / rendered[0][0]
    create_argv: Tuple[str, ...] = (
        "schtasks",
        "/Create",
        "/TN",
        f"\\{name}",
        "/XML",
        str(xml_path),
    )
    if force:
        create_argv = (*create_argv, "/F")
    return InstallPlan(
        target=target,
        directories=(stage_dir,),
        files=((xml_path, rendered[0][1]),),
        commands=(PlanCommand(create_argv),),
    )


def build_uninstall_plan(target: str, name: str, host: InstallHost) -> UninstallPlan:
    """Build the symmetric uninstall plan for *target* and *name*."""
    if target == "launchd":
        plist_path = sa.launchd_plist_path(host.home, name)
        return UninstallPlan(
            target=target,
            pre_commands=(
                PlanCommand(("launchctl", "bootout", f"gui/{host.uid}/{name}")),
            ),
            files=(plist_path,),
            post_commands=(),
        )
    if target == "systemd":
        unit_dir = sa.systemd_unit_dir(host.home, host.environ)
        return UninstallPlan(
            target=target,
            pre_commands=(
                PlanCommand(
                    ("systemctl", "--user", "disable", "--now", f"{name}.timer")
                ),
            ),
            files=(unit_dir / f"{name}.service", unit_dir / f"{name}.timer"),
            post_commands=(PlanCommand(("systemctl", "--user", "daemon-reload")),),
        )
    xml_path = host.home / _TASK_STAGE_DIR / f"{name}.xml"
    return UninstallPlan(
        target=target,
        pre_commands=(PlanCommand(("schtasks", "/Delete", "/TN", f"\\{name}", "/F")),),
        files=(xml_path,),
        post_commands=(),
    )


def format_install_plan(plan: InstallPlan) -> str:
    """Render *plan* as a human-readable dry-run summary."""
    lines = [
        f"Dry run (--install, target: {plan.target}). Pass --apply to execute.",
        "Directories to create:",
        *[f"  {directory}" for directory in plan.directories],
        "Files to write:",
        *[f"  {path}" for path, _data in plan.files],
        "Commands to run:",
        *[f"  {shlex.join(cmd.argv)}" for cmd in plan.commands],
    ]
    return "\n".join(lines) + "\n"


def format_uninstall_plan(plan: UninstallPlan) -> str:
    """Render *plan* as a human-readable dry-run summary."""
    all_cmds = (*plan.pre_commands, *plan.post_commands)
    lines = [
        f"Dry run (--uninstall, target: {plan.target}). Pass --apply to execute.",
        "Files to remove:",
        *[f"  {path}" for path in plan.files],
        "Commands to run:",
        *[f"  {shlex.join(cmd.argv)}" for cmd in all_cmds],
    ]
    return "\n".join(lines) + "\n"


def _open_dir_nofollow(path: Path) -> Optional[int]:
    """Open *path* as a POSIX directory fd without following symlinks (None on Windows)."""
    if os.name != "posix":  # pragma: no cover - Windows lacks dir_fd
        return None
    return os.open(path, _DIR_OPEN_FLAGS)


def _exists_in_dir(path: Path, dir_fd: Optional[int]) -> bool:
    """True when *path* exists (including as a dangling symlink) inside *dir_fd*."""
    if dir_fd is None:  # pragma: no cover - Windows lacks dir_fd
        return os.path.lexists(path)
    try:
        os.lstat(path.name, dir_fd=dir_fd)
    except FileNotFoundError:
        return False
    return True


def _run_commands(
    commands: Sequence[PlanCommand],
    host: InstallHost,
    refuse_fn: Callable[[str], int],
) -> Optional[int]:
    """Run each command in *commands*; return exit code on failure or None on success."""
    for cmd in commands:
        joined = shlex.join(cmd.argv)
        try:
            result = host.run_cmd(list(cmd.argv))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return refuse_fn(f"could not run {joined}: {exc}")
        if result.returncode != 0 and not cmd.ignore_failure:
            detail = result.stderr.strip() or f"exit code {result.returncode}"
            return refuse_fn(f"command failed ({joined}): {detail}")
        print(joined, file=sys.stdout)
    return None


def _report_exists(paths: Sequence[Path], prog: str) -> int:
    """Print collision errors matching ``sched_cli`` and return ``_EXIT_EXISTS``."""
    for path in paths:
        print(f"{prog}: {path} already exists", file=sys.stderr)
    print(f"{prog}: nothing was written; pass --force to overwrite", file=sys.stderr)
    return _EXIT_EXISTS


def execute_install(
    plan: InstallPlan,
    host: InstallHost,
    *,
    force: bool,
    write_fn: Callable[..., None],
    refuse_fn: Callable[[str], int],
    prog: str,
) -> int:
    """Execute *plan* on *host*: verify dirs, check collisions, write atomically, register."""
    for directory in plan.directories:
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            return refuse_fn(f"destination exists and is not a directory: {directory}")
    for directory in plan.directories:
        try:
            directory.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
        except OSError as exc:
            return refuse_fn(f"could not create {directory}: {exc}")
    dir_fds: Dict[Path, Optional[int]] = {}
    try:
        for path, _data in plan.files:
            if path.parent not in dir_fds:
                try:
                    dir_fds[path.parent] = _open_dir_nofollow(path.parent)
                except OSError as exc:
                    return refuse_fn(f"could not open {path.parent}: {exc}")
        existing = [
            path
            for path, _data in plan.files
            if _exists_in_dir(path, dir_fds[path.parent])
        ]
        if existing and not force:
            return _report_exists(existing, prog)
        for path, data in plan.files:
            try:
                write_fn(path, data, force=force, dir_fd=dir_fds[path.parent])
            except FileExistsError:
                return _report_exists([path], prog)
            except OSError as exc:
                return refuse_fn(f"could not write {path}: {exc}")
            print(path, file=sys.stdout)
    finally:
        for fd in dir_fds.values():
            if fd is not None:  # pragma: no branch - POSIX always opens an int fd
                os.close(fd)
    failed = _run_commands(plan.commands, host, refuse_fn)
    return failed if failed is not None else _EXIT_OK


def execute_uninstall(
    plan: UninstallPlan,
    host: InstallHost,
    *,
    refuse_fn: Callable[[str], int],
) -> int:
    """Execute *plan* on *host*: deregister, unlink safely via dir_fd, run post-commands."""
    for path in plan.files:
        if path.parent.is_symlink():
            return refuse_fn(f"refusing symlinked directory: {path.parent}")
    failed = _run_commands(plan.pre_commands, host, refuse_fn)
    if failed is not None:
        return failed
    for path in plan.files:
        try:
            dir_fd = _open_dir_nofollow(path.parent)
        except FileNotFoundError:
            continue
        except OSError as exc:
            return refuse_fn(f"could not open {path.parent}: {exc}")
        try:
            if dir_fd is not None:  # pragma: no branch - POSIX always opens an int fd
                os.unlink(path.name, dir_fd=dir_fd)
            else:  # pragma: no cover - Windows lacks dir_fd
                os.unlink(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            return refuse_fn(f"could not remove {path}: {exc}")
        finally:
            if dir_fd is not None:  # pragma: no branch - POSIX always opens an int fd
                os.close(dir_fd)
        print(path, file=sys.stdout)
    failed_post = _run_commands(plan.post_commands, host, refuse_fn)
    return failed_post if failed_post is not None else _EXIT_OK


def run_install_or_uninstall(
    args: argparse.Namespace,
    *,
    host: Optional[InstallHost],
    render_fn: Callable[[], Union[Files, int]],
    write_fn: Callable[..., None],
    refuse_fn: Callable[[str], int],
    prog: str,
) -> int:
    """Orchestrate ``--install`` or ``--uninstall`` (dry-run or ``--apply``)."""
    machine = host if host is not None else default_host()
    target, err = resolve_install_target(args.target, machine)
    if err is not None or target is None:
        return refuse_fn(err or "cannot resolve install target")
    name: str = args.name
    apply_flag = bool(args.apply)
    if args.uninstall:
        uplan = build_uninstall_plan(target, name, machine)
        if not apply_flag:
            sys.stdout.write(format_uninstall_plan(uplan))
            return _EXIT_OK
        return execute_uninstall(uplan, machine, refuse_fn=refuse_fn)
    args.target = [target]
    rendered = render_fn()
    if isinstance(rendered, int):
        return rendered
    force = bool(args.force)
    iplan = build_install_plan(
        target,
        name,
        rendered,
        machine,
        log_dir=args.log_dir,
        force=force,
    )
    if not apply_flag:
        sys.stdout.write(format_install_plan(iplan))
        return _EXIT_OK
    return execute_install(
        iplan,
        machine,
        force=force,
        write_fn=write_fn,
        refuse_fn=refuse_fn,
        prog=prog,
    )
