"""Where a signed app lives, and the earlier copy its install retires.

An app installs into an Applications folder (macOS keeps an app record, and so a Login
Items row, only for an app under one), while everything else it keeps stays in its data
folder. `require_app_folder` judges that folder before anything is built: made when
missing, never chmodded, refused when it is not a real folder of the user's own that no one
else can write, or not on the data folder's volume (the bundle swap needs one volume).
`register` and `unregister` tell LaunchServices about a bundle with `lsregister`; either
failing is a warning, since macOS registers a bundle again at its next launch.

An earlier copy left in the data folder is retired by `retire_legacy`, only when it is the
same app (its `CFBundleIdentifier`) and no agent plist names a program inside it: a
launcher's consumers bake its executable's path, so its old copy must outlive them until
each is reinstalled. An agent plist that cannot be read keeps the copy too, since what it
names is unknown. Retiring unregisters the copy, renames it to `.old-<pid>-<name>` in its
own folder, and deletes that, so a failure leaves either the whole copy or a work folder
`app_install.sweep_stale_work` clears, never half a bundle at the old path.

Entry point assumptions: imported by an app's modules, with this library's ``src/`` and
the shared libraries on `sys.path`.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import launchd_agent
from app_bundle import Refused
from app_host import Host
from app_install import same_entry

#: The bound on one `lsregister` call; it answers in well under a second.
LSREGISTER_TIMEOUT_S: Final = 30.0
#: How a retirement ended: the copy is gone, there was none, or it was kept (with why).
RETIRED: Final = "retired"
ABSENT: Final = "absent"
KEPT: Final = "kept"
#: What a plist read can raise for a file that is not a readable property list.
_UNREADABLE: Final = (OSError, *launchd_agent._PLIST_PARSE_ERRORS)
#: Upper bound on an agent or bundle plist read into memory (1 MiB).
_MAX_PLIST_BYTES: Final = 1024 * 1024
#: Group or other write bits.
_SHARED_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH


@dataclass(frozen=True)
class Retirement:
    """How `retire_legacy` ended, and, when it kept the copy, why."""

    outcome: str
    reason: str = ""


def _validate_ancestors(folder: Path, uid: int) -> None:  # pragma: only-on posix
    """Refuse unless every ancestor above `folder` is a safe directory."""
    if sys.platform == "win32":  # pragma: only-on win32
        return
    resolved = folder.resolve()
    for ancestor in reversed(resolved.parents):
        try:
            info = ancestor.lstat()
        except OSError as error:  # pragma: no cover - ancestor vanished mid-check
            raise Refused(
                f"could not check ancestor {ancestor} ({type(error).__name__})"
            ) from None
        if not stat.S_ISDIR(info.st_mode):  # pragma: no cover - resolved parent is dir
            raise Refused(f"{ancestor} is not a folder; refusing to install there")
        if info.st_uid not in (uid, 0):
            raise Refused(
                f"{ancestor} belongs to another user; refusing to install there"
            )
        mode = stat.S_IMODE(info.st_mode)
        if mode & _SHARED_WRITE and not (mode & stat.S_ISVTX):
            raise Refused(
                f"others can write ancestor {ancestor}; refusing to install there"
            )


def require_app_folder(
    folder: Path,
    data_dir: Path,
    uid: int,
    *,
    stat_fn: Callable[[Path], os.stat_result] = os.stat,
) -> Path:
    """`folder`, made when missing, once it and its ancestors are safe to swap into.

    `data_dir` must already exist (the caller makes it private first). `stat_fn` is the
    seam a test replaces to put the data folder on another volume.
    """
    try:
        try:
            folder.mkdir(mode=0o755)
        except FileExistsError:
            # An existing file or link is judged below by lstat, not refused as an OSError.
            pass
        found = folder.lstat()
        data = stat_fn(data_dir)
    except OSError as error:
        raise Refused(
            f"could not use the app folder {folder} ({type(error).__name__})"
        ) from None
    if not stat.S_ISDIR(found.st_mode):
        raise Refused(f"{folder} is not a folder; refusing to install an app there")
    _refuse_shared_or_far(folder, found, data_dir, data, uid)  # pragma: only-on posix
    _validate_ancestors(folder, uid)  # pragma: only-on posix
    return folder  # pragma: only-on posix


def _refuse_shared_or_far(  # pragma: only-on posix
    folder: Path,
    found: os.stat_result,
    data_dir: Path,
    data: os.stat_result,
    uid: int,
) -> None:
    """Refused unless `folder` is this user's alone and on `data_dir`'s volume.

    Judged by user UID and mode, so on Windows, which reports every folder as writable by
    all, it always refuses, as it should: an app is installed on macOS.
    """
    if found.st_uid != uid:
        raise Refused(f"{folder} belongs to another user; refusing to install there")
    if found.st_mode & _SHARED_WRITE:
        raise Refused(f"others can write {folder}; refusing to install an app there")
    if found.st_dev != data.st_dev:
        raise Refused(
            f"{folder} is on another volume than {data_dir}; the app swap needs one"
        )


def _lsregister(host: Host, flag: str, bundle: Path, verb: str, after: str) -> None:
    """Run `lsregister <flag> <bundle>`; a failure is a warning ending with `after`."""
    try:
        done = host.run(
            ["lsregister", flag, str(bundle)],
            cwd=bundle.parent,
            timeout=LSREGISTER_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = type(error).__name__
    else:
        if done.returncode == 0:
            return
        failure = f"exit {done.returncode}"
    print(
        f"WARNING: could not {verb} {bundle} with LaunchServices ({failure}); {after}",
        file=host.err,
    )


def register(host: Host, bundle: Path) -> None:
    """Register `bundle` with LaunchServices, so its app record exists at once."""
    _lsregister(host, "-f", bundle, "register", "macOS registers it at its next launch")


def unregister(host: Host, bundle: Path) -> None:
    """Drop `bundle`'s LaunchServices record, before the bundle itself goes."""
    _lsregister(
        host, "-u", bundle, "unregister", "its record stays until macOS prunes it"
    )


def _norm_key(path: Path) -> str:
    """Normalized realpath key for case-insensitive and symlink-aware comparison."""
    return os.path.normcase(os.path.realpath(path))


def agent_plists(launch_agents_dir: Path, own: Sequence[Path] = ()) -> list[Path]:
    """Every plist in `launch_agents_dir`, sorted, then each unique existing `own` plist."""
    found: list[Path] = []
    try:
        with os.scandir(launch_agents_dir) as entries:
            found = sorted(
                Path(entry.path) for entry in entries if entry.name.endswith(".plist")
            )
    except (FileNotFoundError, NotADirectoryError):
        found = []
    seen = {_norm_key(path) for path in found}
    result = list(found)
    for plist in own:
        if not plist.exists():
            continue
        key = _norm_key(plist)
        if key not in seen and not any(
            same_entry(plist, existing) for existing in result
        ):
            seen.add(key)
            result.append(plist)
    return result


def _program(document: dict[str, object]) -> str | None:
    """The program an agent's plist starts: `Program`, else `ProgramArguments[0]`."""
    program = document.get("Program")
    if isinstance(program, str):
        return program
    arguments = document.get("ProgramArguments")
    if isinstance(arguments, list) and arguments and isinstance(arguments[0], str):
        return str(arguments[0])
    return None


def _path_is_inside_bundle(program: str, bundle: Path, bundle_key: str) -> bool:
    """Whether `program` lies at or under `bundle`, by inode or normalized realpath."""
    candidate = Path(program)
    for part in (candidate, *candidate.parents):
        if same_entry(part, bundle) or _norm_key(part) == bundle_key:
            return True
    return False


def agents_naming(bundle: Path, plists: Sequence[Path]) -> tuple[list[str], list[str]]:
    """The labels of the agents among `plists` that run a program inside `bundle`.

    The second list names each plist that could not be read, which a caller must treat
    as possibly naming it. Paths are compared by inode and normalized realpath, so
    case-insensitive volumes and symlinks match while `Foo.app2` does not match `Foo.app`.
    """
    naming: list[str] = []
    unreadable: list[str] = []
    bundle_key = _norm_key(bundle)
    for plist in plists:
        try:
            raw = atomic_write.read_bytes_nofollow(
                plist, max_bytes=_MAX_PLIST_BYTES
            ).data
            document = plistlib.loads(raw)
        except _UNREADABLE:
            unreadable.append(plist.name)
            continue
        if not isinstance(document, dict):
            unreadable.append(plist.name)
            continue
        program = _program(document)
        if program is not None and _path_is_inside_bundle(program, bundle, bundle_key):
            naming.append(str(document.get("Label", plist.stem)))
    return naming, unreadable


def _bundle_id_of(bundle: Path) -> str | None:
    """`bundle`'s `CFBundleIdentifier`, or None when it cannot be read."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            bundle / "Contents" / "Info.plist", max_bytes=_MAX_PLIST_BYTES
        ).data
        info = plistlib.loads(raw)
    except _UNREADABLE:
        return None
    found = info.get("CFBundleIdentifier") if isinstance(info, dict) else None
    return found if isinstance(found, str) else None


def _keep_reason(legacy: Path, bundle_id: str, plists: Sequence[Path]) -> str | None:
    """Why `legacy` must stay, or None when it is free to retire."""
    if legacy.is_symlink():
        return f"{legacy} is a link; left in place"
    found = _bundle_id_of(legacy)
    if found != bundle_id:
        return (
            f"{legacy} is not {bundle_id} (it is {found or 'unreadable'});"
            " left in place"
        )
    naming, unreadable = agents_naming(legacy, plists)
    if unreadable:
        return (
            f"the agent plist(s) {', '.join(unreadable)} could not be read, so they may "
            f"still name {legacy}; left in place"
        )
    if naming:
        return (
            f"{', '.join(naming)} still run(s) {legacy}; it retires once each is "
            "reinstalled"
        )
    return None


def retire_legacy(
    host: Host,
    legacy: Path,
    bundle_id: str,
    plists: Sequence[Path],
    *,
    rename: Callable[[Path, Path], object] = Path.rename,
    remove: Callable[[Path], None] = shutil.rmtree,
) -> Retirement:
    """Unregister and delete `legacy` when it is this app's and nothing names it.

    `rename` and `remove` are the seams a test replaces.
    """
    if not os.path.lexists(legacy):
        return Retirement(ABSENT)
    reason = _keep_reason(legacy, bundle_id, plists)
    if reason is not None:
        return Retirement(KEPT, reason)
    unregister(host, legacy)
    doomed = legacy.parent / f".old-{host.pid}-{legacy.name}"
    try:
        rename(legacy, doomed)
    except OSError as error:
        return Retirement(
            KEPT, f"could not move {legacy} aside ({type(error).__name__})"
        )
    try:
        remove(doomed)
    except OSError as error:
        print(
            f"WARNING: retired {legacy}, but could not delete {doomed} "
            f"({type(error).__name__}); the next install's sweep removes it",
            file=host.err,
        )
    return Retirement(RETIRED)


def report_retirement(host: Host, legacy: Path, result: Retirement) -> None:
    """One line on `host.out` for a retired or kept copy; nothing when there was none."""
    if result.outcome == RETIRED:
        print(f"retired the earlier copy at {legacy}", file=host.out)
    elif result.outcome == KEPT:
        print(f"NOTE: kept the earlier copy: {result.reason}", file=host.out)


def legacy_reason(legacy: Path, bundle_id: str, plists: Sequence[Path]) -> str | None:
    """A status attention reason for a copy left at `legacy`, or None when there is none."""
    if not os.path.lexists(legacy):
        return None
    why = _keep_reason(legacy, bundle_id, plists)
    return f"an earlier copy remains at {legacy}; " + (
        why or "nothing names it: run install again to retire it"
    )
