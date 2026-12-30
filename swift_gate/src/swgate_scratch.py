"""Where each package builds: the scratch base, its per-package dir, and making it private.

Private to ``swift_gate``; :mod:`swgate_stages` re-exports every name here, so the
pipeline and its callers keep one import.

Entry point assumptions
-----------------------
Touches only the scratch base and the dirs under it, never the package being gated.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from swgate_prune import scratch_name, write_marker

_SCRATCH_DIRNAME = "swift_gate"
# The scratch base's mode: its user's alone, since --sign signs what is built there.
PRIVATE_MODE = 0o700
# The group and other write bits: either lets someone else change the folder's entries.
_SHARED_WRITE = stat.S_IWGRP | stat.S_IWOTH
# root may own the base's parent: it owns the shared /tmp, and could replace anything.
_ROOT_UID = 0


def default_scratch_base() -> Path:
    """``<tempdir>/swift_gate``: the base every package's scratch dir sits under."""
    return Path(tempfile.gettempdir()) / _SCRATCH_DIRNAME


def scratch_for(package: Path, base: Path) -> Path:
    """The package's own scratch dir: *base* / the first 16 hex of its path's sha256.

    Keyed on the resolved path so two packages never share build state, and rooted
    outside the checkout so a gate run never writes into the tree it gates. A path that
    cannot be resolved (a link loop, which Python before 3.13 raises as
    ``RuntimeError``) is :class:`ScratchError` ``create``, never a traceback.
    """
    return scratch_and_key(package, base)[0]


def scratch_and_key(package: Path, base: Path) -> tuple[Path, str]:
    """:func:`scratch_for`'s dir and the resolved path it is named for, from one resolve.

    A run passes the key on to :func:`prepare_scratch` as the marker, so the dir name and
    the marker can never come from two resolves that disagree.
    """
    key = _package_key(package)
    return base / scratch_name(key), key


def _package_key(package: Path) -> str:
    """*package*'s resolved path as text: what its dir is named for and its marker holds."""
    try:
        return str(package.resolve())
    except (OSError, RuntimeError) as exc:
        raise ScratchError("create", _as_os_error(exc)) from exc


class ScratchError(Exception):
    """The scratch dir could not be created, secured or cleared; carries the OS error.

    Its own type, not an ``OSError``, so the caller's ``OSError`` handler can never catch
    it: *action* names what failed (``create``, ``secure``, ``clear``) and *error* is the
    original, whose text carries the absolute scratch path and is never shown.
    """

    def __init__(self, action: str, error: OSError) -> None:
        """Record the failed action and the OS error behind it."""
        super().__init__(action)
        self.action = action
        self.error = error


def prepare_scratch(
    scratch: Path, base: Path, *, given: bool = False, package_key: str | None = None
) -> None:
    """Secure *base*, then create *scratch*, its child, in it, before any ``swift`` call.

    SwiftPM would create it itself, but a failure there would surface as a failed or
    unlaunchable ``swift`` command; made here, it is reported as what it is. The base is
    secured first, so ``--sign`` never signs a product another user could have planted
    or swapped: the default base by :func:`make_base_private`, and one the user *given*
    as ``--scratch-path`` by :func:`secure_given_base`, which never changes its mode.
    *scratch* is then made and judged through the judged base's held descriptor, so the
    folder judged is the folder the package folder is made in. The build later names
    the base by path; that path stays the judged base because the parent check, and the
    walk over every folder above the parent (:func:`_require_trusted_ancestors`), leave
    only the running user or root able to rename the base or any folder on its way. A
    *scratch* that is not a child of *base* is a ``ValueError``: :func:`scratch_for`
    makes the pair. With *package_key*, the resolved package path from
    :func:`scratch_and_key`, it is recorded in *scratch* as the marker
    :func:`swgate_prune.prune_dead_scratch` reads (best effort, never raised); a key
    that does not name *scratch* is a ``ValueError``, since pruning would ignore it.
    """
    if scratch.parent != base:
        raise ValueError("the scratch dir must be a child of the scratch base")
    if package_key is not None and scratch_name(package_key) != scratch.name:
        raise ValueError("the package key must name the scratch dir")
    if sys.platform == "win32":  # pragma: only-on win32
        # swift_gate runs on macOS only; this lets a win32 type-check pass.
        if base.is_symlink():
            raise ScratchError("secure", OSError(errno.ELOOP, "symbolic link"))
        try:
            scratch.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ScratchError("create", exc) from exc
        return
    else:  # pragma: only-on posix
        descriptor = secure_given_base(base) if given else make_base_private(base)
        try:
            _secure_package_dir(descriptor, scratch.name, package_key)
        finally:
            os.close(descriptor)


def cleanup_unused_scratch(scratch: Path, base: Path, *, remove_base: bool) -> None:
    """Remove a newly created *scratch* dir after an early failure, and *base* if empty.

    Called only when *scratch* did not exist before this run and the manifest stage
    failed before any build ran (for example, inside a sandbox where ``swiftc`` cannot
    open its module cache and ``TMPDIR`` fell back to the system temp folder). Best
    effort: ignores OS errors so the original failure is never masked.
    """
    shutil.rmtree(scratch, ignore_errors=True)
    if remove_base:
        with contextlib.suppress(OSError):
            base.rmdir()


def canonical_base(base: Path) -> Path:
    """*base* made absolute with its parent's links resolved, its final component kept.

    Resolving the final component too would follow a link planted at the base, and the
    base checks would then judge, chmod and build in that link's target. Kept as given,
    a link there is refused by the no-follow open in :func:`make_base_private` and
    :func:`secure_given_base`. A parent that cannot be resolved (a link loop, which
    Python before 3.13 raises as ``RuntimeError``) is kept as given, as 3.13's non-strict
    resolve keeps it: :func:`prepare_scratch` then refuses it as a scratch error.
    """
    absolute = Path(os.path.abspath(base))
    try:
        return absolute.parent.resolve() / absolute.name
    except (OSError, RuntimeError):
        return absolute


def make_base_private(base: Path) -> int:  # pragma: only-on posix
    """Create *base*, or take the existing one, as the user's alone: mode 0700.

    The default base sits in the system temp dir, which falls back to the shared
    ``/tmp`` when ``TMPDIR`` is unset, where another user can make it first. So its
    parent must be trusted (:func:`_open_trusted_parent`), and the base is opened
    without following a link and judged through that descriptor: a link at the path, or
    a folder of another user, is :class:`ScratchError` ``secure``, and the chmod goes
    through the same descriptor, never to a link's target. Returns that descriptor,
    which the caller closes.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        raise _no_posix_folders()
    descriptor = _open_judged_base(base)
    try:
        # The mode mkdir was given is masked by the umask; this sets it exactly.
        os.fchmod(descriptor, PRIVATE_MODE)
    except OSError as exc:  # pragma: no cover - fchmod on one's own open folder
        os.close(descriptor)
        raise ScratchError("secure", exc) from exc
    return descriptor


def secure_given_base(base: Path) -> int:  # pragma: only-on posix
    """Take a ``--scratch-path`` base as found, or create it mode 0700; never chmod it.

    The folder is the user's own choice, so its mode is the user's to set: an existing
    base is accepted only when its descriptor shows it the user's, with no group or
    other write, and is otherwise :class:`ScratchError` ``secure`` naming its mode and
    the chmod to run. Its parent must be trusted first (:func:`_open_trusted_parent`),
    since whoever can rename entries there could put their own base in its place.
    Returns the base's descriptor, which the caller closes.
    """
    descriptor = _open_judged_base(base)
    try:
        _require_no_shared_write(os.fstat(descriptor))
    except ScratchError:
        os.close(descriptor)
        raise
    return descriptor


def _open_judged_base(base: Path) -> int:  # pragma: only-on posix
    """*base*, made in a trusted parent if absent, opened no-follow and the user's own.

    Every step goes through the parent's descriptor, so the base judged is the base
    opened. A failure closes what was opened and raises :class:`ScratchError`.
    """
    parent = _open_trusted_parent(base)
    try:
        descriptor = _open_child_dir(parent, base.name)
    finally:
        os.close(parent)
    try:
        _require_own(os.fstat(descriptor))
    except ScratchError:
        os.close(descriptor)
        raise
    return descriptor


def _open_trusted_parent(base: Path) -> int:  # pragma: only-on posix
    """*base*'s parent, created if absent, opened no-follow and judged trusted.

    :func:`canonical_base` already resolved parent links, so opening with ``O_NOFOLLOW``
    closes any swap of *base*'s parent to a symlink. A failure to make or open it is
    ``create``.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        raise _no_posix_folders()
    try:
        base.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            base.parent,
            os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError as exc:
        raise ScratchError("create", exc) from exc
    try:
        _require_trusted_parent(os.fstat(descriptor))
        _require_trusted_ancestors(base)
    except ScratchError:
        os.close(descriptor)
        raise
    return descriptor


def _levels_above_parent(base: Path) -> list[Path]:  # pragma: only-on posix
    """Every folder above *base*'s parent, the root first and the grandparent last."""
    return list(reversed(base.parent.parents))


def _require_trusted_ancestors(base: Path) -> None:  # pragma: only-on posix
    """``secure`` unless every folder above *base*'s parent is safe on the way to it.

    The build names the base by path, so whoever could rename any folder on that path
    could move the user's folders aside and put their own tree there. Each level is read
    by ``lstat``, never following a link, and judged by :func:`_require_trusted_ancestor`;
    one that cannot be read is ``secure`` too.
    """
    for level in _levels_above_parent(base):
        try:
            status = os.lstat(level)
        except OSError as exc:
            raise ScratchError("secure", exc) from exc
        _require_trusted_ancestor(status)


def _require_trusted_ancestor(
    status: os.stat_result,
) -> None:  # pragma: only-on posix
    """``secure`` unless a folder above the parent is a real folder, safe as a parent is.

    A link there is not a folder: :func:`canonical_base` resolved them all, so one now
    was put there since. File uid and mode follow :func:`_require_trusted_parent`'s rule.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        return  # no POSIX uid to compare; swift_gate runs on macOS only
    if not stat.S_ISDIR(status.st_mode):
        raise _refusal(
            "a folder above its parent is not a folder (a link?): choose another "
            "--scratch-path, or set TMPDIR to a folder of your own"
        )
    if status.st_uid not in (os.getuid(), _ROOT_UID):
        raise _refusal(
            "a folder above its parent belongs to another user: choose another "
            "--scratch-path, or set TMPDIR to a folder of your own"
        )
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE and not mode & stat.S_ISVTX:
        raise _refusal(
            f"a folder above its parent has mode {mode:04o}, which lets group or "
            "others write it without the sticky bit: choose another --scratch-path, "
            "or run chmod go-w on that folder"
        )


def _open_child_dir(parent: int, name: str) -> int:  # pragma: only-on posix
    """Folder *name* in *parent*, made mode 0700 if absent, opened without following a link.

    A link there is ``secure``; anything else that stops the make or the open (a file
    where the folder should be) means the folder could not be created, so ``create``.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        raise _no_posix_folders()
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, PRIVATE_MODE, dir_fd=parent)
        return os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent
        )
    except OSError as exc:
        raise ScratchError(
            "secure" if _is_link_at(parent, name) else "create", exc
        ) from exc


def _is_link_at(parent: int, name: str) -> bool:  # pragma: only-on posix
    """True when *name* in *parent* is a link; False when it cannot be read at all.

    Used only to name a failure already raised, so an unreadable entry is not a link.
    """
    try:
        return stat.S_ISLNK(os.lstat(name, dir_fd=parent).st_mode)
    except OSError:
        return False


def _secure_package_dir(
    base: int, name: str, marker: str | None
) -> None:  # pragma: only-on posix
    """Make or take the package's folder *name* in the judged *base*, judge it, mark it.

    Its name is predictable (a hash of the package path), so while the base was open to
    others a link or another user's folder could have been planted there: a link, a
    folder of another user, or one group or others may write is ``secure``. Only a
    folder that passes gets *marker*, written through the same descriptor.
    """
    descriptor = _open_child_dir(base, name)
    try:
        status = os.fstat(descriptor)
        _require_own(status)
        if stat.S_IMODE(status.st_mode) & _SHARED_WRITE:
            raise _refusal(
                "the package's scratch folder lets group or others write it, so its "
                "contents cannot be trusted: delete it, then run again"
            )
        if marker is not None:
            write_marker(descriptor, marker)
    finally:
        os.close(descriptor)


def _no_posix_folders() -> (
    ScratchError
):  # pragma: no cover - mypy win32 helper; prepare_scratch returns first
    """Unreached: :func:`prepare_scratch` returns first on win32.

    Named so a win32 type-check does not read the POSIX calls after it as missing.
    """
    return ScratchError("secure", OSError(errno.ENOSYS, "no POSIX folder open"))


def _as_os_error(error: OSError | RuntimeError) -> OSError:
    """*error* as the ``OSError`` a :class:`ScratchError` carries: a loop is ``ELOOP``."""
    if isinstance(error, OSError):
        return error
    return OSError(errno.ELOOP, "a link loop in the package path")


def _refusal(reason: str) -> ScratchError:  # pragma: only-on posix
    """A ``secure`` failure whose OS reason is *reason*, which names no path."""
    return ScratchError("secure", PermissionError(errno.EPERM, reason))


def _require_own(status: os.stat_result) -> None:  # pragma: only-on posix
    """``secure`` unless the folder *status* describes is the running user's."""
    if sys.platform == "win32":  # pragma: only-on win32
        return  # no POSIX uid to compare; swift_gate runs on macOS only
    if status.st_uid != os.getuid():
        raise _refusal("it belongs to another user")


def _require_no_shared_write(
    status: os.stat_result,
) -> None:  # pragma: only-on posix
    """``secure`` when group or others may write the base, naming its mode and the fix."""
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE:
        raise _refusal(
            f"its mode {mode:04o} lets group or others write it: "
            "run chmod go-w on the --scratch-path folder, then run again"
        )


def _require_trusted_parent(
    status: os.stat_result,
) -> None:  # pragma: only-on posix
    """``secure`` unless the base's parent is the user's or root's, and closed or sticky.

    Whoever owns the parent can rename its entries even under the sticky bit, and
    without that bit so can anyone with group or other write; either could swap the base
    for a folder of their own after it is judged, while the build still names its path.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        return  # no POSIX uid to compare; swift_gate runs on macOS only
    if status.st_uid not in (os.getuid(), _ROOT_UID):
        raise _refusal(
            "its parent folder belongs to another user: choose another "
            "--scratch-path, or set TMPDIR to a folder of your own"
        )
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE and not mode & stat.S_ISVTX:
        raise _refusal(
            f"its parent folder's mode {mode:04o} lets group or others write it "
            "without the sticky bit: choose another --scratch-path, or run chmod go-w "
            "on that folder"
        )


_CODECOV_GLOB = "codecov/*.json"
# Where SwiftPM puts dependencies under the scratch dir: their files are theirs.
_DEPENDENCY_DIRS = frozenset({"checkouts", "repositories", "artifacts"})


def _stale_reports(scratch: Path) -> list[Path]:
    """The coverage reports under *scratch*, outside SwiftPM's dependency folders."""
    found = list(scratch.glob(_CODECOV_GLOB))
    for child in sorted(scratch.iterdir()):
        # A link is skipped as rglob skips one below: SwiftPM links `debug` to its
        # triple's folder, and following it would find each report twice.
        if child.is_dir() and not child.is_symlink():
            if child.name not in _DEPENDENCY_DIRS:
                found.extend(child.rglob(_CODECOV_GLOB))
    return found


def clear_stale_reports(scratch: Path) -> None:
    """Delete every earlier coverage report under *scratch*; a failure is a ScratchError.

    SwiftPM's dependency folders are skipped, and symlinked ``codecov/`` folders or paths
    resolving outside *scratch* are refused before unlinking.
    """
    try:
        scratch_root = scratch.resolve(strict=True)
        for stale in _stale_reports(scratch):
            parent = stale.parent
            if parent.is_symlink() or not parent.resolve(strict=True).is_relative_to(
                scratch_root
            ):
                raise OSError(errno.ELOOP, "refusing symlinked codecov directory")
            stale.unlink()
    except OSError as exc:
        raise ScratchError("clear", exc) from exc


def copy_regular_nofollow(src: Path, dest: Path) -> Path:
    """Copy regular file *src* to new *dest* without following symlinks on either."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    binary = getattr(os, "O_BINARY", 0)
    nonblock = getattr(os, "O_NONBLOCK", 0)
    src_fd = os.open(src, os.O_RDONLY | nofollow | binary | nonblock)
    try:
        info = os.fstat(src_fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        mode = stat.S_IMODE(info.st_mode) & 0o777
        dst_fd = os.open(
            dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | binary, mode
        )
    except BaseException:
        os.close(src_fd)
        raise
    with os.fdopen(src_fd, "rb") as reader, os.fdopen(dst_fd, "wb") as writer:
        if sys.platform != "win32":  # pragma: no branch - win32 has no fchmod on 3.11
            os.fchmod(dst_fd, mode)  # pragma: only-on posix
        shutil.copyfileobj(reader, writer)
    return dest
