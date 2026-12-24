"""Secure-path and bundle/entitlements validation before codesign runs.

Split out of ``app_bundle.py`` to keep both modules under the 500-line file cap.
``app_bundle`` re-exports ``require_signable_folder``, so callers keep importing from
``app_bundle`` unchanged.

Entry point assumptions: imported by ``app_bundle`` with ``src/`` and the shared
libraries on ``sys.path``.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

import atomic_write
import swgate_signing

#: The group and other write bits: either lets someone else swap a bundle in the folder.
_SHARED_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH
#: root's user id: a folder of root's is as safe to sign under as one of the user's.
_ROOT_UID: Final = 0
#: Upper bound on an entitlements plist read for validation before signing (1 MiB).
_MAX_ENTITLEMENTS_BYTES: Final = 1024 * 1024


class Refused(Exception):
    """The command will not run as asked; its message says why and is safe to print."""


def _running_uid() -> int | None:  # pragma: only-on posix
    """The running user's id, or None on Windows, which has no POSIX uid."""
    if sys.platform == "win32":  # pragma: only-on win32
        return None
    return os.getuid()


def _canonical_folder(folder: Path, shown: str) -> Path:
    """`folder` made absolute against this process's working folder, every link resolved."""
    try:
        return Path(os.path.abspath(folder)).resolve(strict=True)
    # A link loop is RuntimeError before Python 3.13 and OSError from it.
    except (OSError, RuntimeError) as error:
        raise Refused(
            f"could not check the output folder {shown} ({type(error).__name__}); "
            "refusing to sign there"
        ) from None


def _secure_levels(canonical: Path) -> list[Path]:
    """Every folder from the root down to `canonical`, root first."""
    return [*reversed(canonical.parents), canonical]


def _judge_posix_owner_and_mode(
    where: str, status: os.stat_result, *, final: bool
) -> None:  # pragma: only-on posix
    """Refused unless `status` is owned and moded safely under POSIX rules."""
    uid = _running_uid()
    owners = (uid,) if final else (uid, _ROOT_UID)
    if status.st_uid not in owners:
        raise Refused(f"{where} belongs to another user; refusing to sign there")
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE and (final or not mode & stat.S_ISVTX):
        raise Refused(
            f"{where} has mode {mode:04o}, which lets group or others write it: run "
            "chmod go-w on it, or choose another output folder"
        )


def _judge_level(
    level: Path, status: os.stat_result, *, final: bool, home: Path, shown: str
) -> None:
    """Refused unless `level` is a real folder, owned and moded so that it is safe here."""
    where = (
        f"the output folder {shown}"
        if final
        else f"the folder {swgate_signing.render_path(level, home)} above the output "
        f"folder {shown}"
    )
    if not stat.S_ISDIR(status.st_mode):
        raise Refused(f"{where} is not a folder (a link?); refusing to sign there")
    if sys.platform == "win32":  # pragma: only-on win32
        return
    _judge_posix_owner_and_mode(where, status, final=final)  # pragma: only-on posix


def require_signable_folder(
    folder: Path, home: Path, *, lstat: Callable[[Path], os.stat_result] = os.lstat
) -> Path:
    """The resolved `folder`, once it and every folder above it are safe to sign in."""
    shown = swgate_signing.render_path(folder, home)
    canonical = _canonical_folder(folder, shown)
    for level in _secure_levels(canonical):
        try:
            status = lstat(level)
        except OSError as error:
            raise Refused(
                f"could not check the output folder {shown} ({type(error).__name__}); "
                "refusing to sign there"
            ) from None
        _judge_level(level, status, final=level == canonical, home=home, shown=shown)
    return canonical


def validate_bundle_target(signed: Path) -> None:
    """Refuse unless `signed` is a real directory owned by this user (not a symlink)."""
    try:
        info = signed.lstat()
    except OSError as error:
        raise Refused(
            f"could not check bundle {signed} ({type(error).__name__})"
        ) from None
    if not stat.S_ISDIR(info.st_mode):
        raise Refused(f"{signed} is not a real bundle folder; refusing to sign it")
    uid = _running_uid()
    if uid is not None and info.st_uid != uid:  # pragma: only-on posix
        raise Refused(f"{signed} belongs to another user; refusing to sign it")


def validate_entitlements(entitlements: Path, home: Path) -> Path:
    """Validate `entitlements`'s parent folder and read it nofollow before signing."""
    ent_dir = require_signable_folder(entitlements.parent, home)
    granted = ent_dir / entitlements.name
    try:
        atomic_write.read_bytes_nofollow(granted, max_bytes=_MAX_ENTITLEMENTS_BYTES)
    except OSError as error:
        raise Refused(
            f"entitlements file {granted} is not a readable regular file "
            f"({type(error).__name__})"
        ) from None
    return granted
