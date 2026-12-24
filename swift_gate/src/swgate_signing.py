"""The ``--sign`` stage's inputs: the signing setting, where it may live, and its rendering.

Shared with ``signed_app``, which reaches it through that library's front module, so this
module is not private to ``swift_gate``.

The signing identity is a local setting read from a file outside
every checkout and never committed; an absent file is "not configured" and the stage
passes. The file holds one key::

    identity = "<the codesign identity>"

Three rules live here:

* **Where the file may live.** :func:`checkout_roots` asks ``git`` for the target's top
  level and every worktree it lists, and :func:`enclosing_checkout` asks ``git`` for the
  repository holding the setting path itself, whatever repository that is.
  :func:`read_signing_identity` refuses a setting path at or under any of them, absent or
  not, since a file created there later would be one ``git add`` away from a commit. A
  root is matched lexically and by file identity, so a case variant of a checkout path on
  a case-insensitive volume is the same directory. Only git's own words for a folder
  outside every repository (:func:`is_not_a_repository`) mean no checkout: any other
  ``git`` failure is exit 2, never a skipped check.
* **How git runs.** :func:`git_environment` and :data:`GIT_TIMEOUT_SECONDS` are the one
  copy of git's environment and bound, which signed_app's git checks use too.
* **How it is read.** :func:`read_setting_text` opens it without following a link or
  blocking, and reads it only from a small regular file of the running user's that group
  and others cannot write.
* **What it must hold.** A non-empty string ``identity`` with no control or format
  character; anything else is exit 2.
* **How it is shown.** Never in full: :func:`render_identity` gives the first word plus an
  ellipsis, or a fixed placeholder for a one-word identity (a SHA-1, a team ID), and
  :func:`redact` scrubs every certificate common name and parenthesized team ID from
  ``codesign``'s own output, which echoes every matching certificate when an identity is
  ambiguous. Both rules live in :mod:`swgate_redact`, re-exported here.
  :func:`render_path` shows a path under the home as ``~/…`` in every message, matching
  the home as given and resolved, and every message here takes the caller's home,
  defaulting to the running user's.

Entry point assumptions
-----------------------
Reads one file through an injectable seam, and runs ``git`` only through the injected
:class:`~swgate_model.RunFn`. Signing itself is the stage's (``swgate_stages``).
"""

from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
import tomllib
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

from swgate_model import (
    Configured,
    NotConfigured,
    RunFn,
    SigningConfigError,
    SigningSetting,
    os_reason,
)
from swgate_redact import CERTIFICATE_TYPES, redact_text, render_identity

__all__ = [
    "CERTIFICATE_TYPES",
    "GIT_LOCAL_VARIABLES",
    "GIT_TIMEOUT_SECONDS",
    "SETTING_MAX_BYTES",
    "SettingRefused",
    "Configured",
    "NotConfigured",
    "SigningConfigError",
    "SigningSetting",
    "checkout_roots",
    "enclosing_checkout",
    "git_environment",
    "home_or_default",
    "is_not_a_repository",
    "read_setting_text",
    "read_signing_identity",
    "redact",
    "render_identity",
    "render_path",
]

IDENTITY_KEY = "identity"
_HOME = "~"
_WORKTREE_PREFIX = "worktree "  # a `git worktree list --porcelain` record's first line
# A git top-level or worktree query answers at once; a bound that long means git is wedged.
GIT_TIMEOUT_SECONDS: Final = 60.0
# Every repository-local variable, as `git rev-parse --local-env-vars` printed them
# (git 2.54), plus the ceiling, which bounds discovery. Any of them, inherited from a git
# hook or set by a caller, would make git answer about another repository, or none.
# Restated rather than asked of git at run time, so the set does not depend on which git
# is first on PATH; a suite test fails when the installed git names one not listed here.
GIT_LOCAL_VARIABLES: Final = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_OBJECT_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_REPLACE_REF_BASE",
        "GIT_PREFIX",
        "GIT_SHALLOW_FILE",
        "GIT_COMMON_DIR",
        "GIT_CEILING_DIRECTORIES",
    }
)
# The largest signing setting read: one short key needs far less, and the cap keeps a
# huge file from being read whole.
SETTING_MAX_BYTES: Final = 64 * 1024
# The group and other write bits: either lets someone else rewrite the identity.
_SHARED_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH
# Unicode's control (Cc) and format (Cf) categories: NUL, terminal escapes, bidirectional
# overrides and zero-width joiners, none of which belongs in a certificate's name.
_UNPRINTABLE_CATEGORIES: Final = frozenset({"Cc", "Cf"})
# git's untranslated messages, which the "not a git repository" match depends on.
_GIT_LOCALE: Final = "C"
# git's own words for a folder outside every repository, searched to the root or stopped
# at a file system boundary. A shorter "not a git repository: <path>" is a broken
# checkout (a .git file naming a folder that is gone), so it must not match.
_NOT_A_REPOSITORY: Final = (
    "not a git repository (or any of the parent directories)",
    "not a git repository (or any parent up to mount point",
)
_REFUSAL = "the signing setting must live outside every checkout"
# What a git that cannot answer leaves unchecked: the refusal above cannot be decided.
_UNCHECKED = (
    "swift_gate cannot check that the signing setting lives outside every checkout"
)

ReadTextFn = Callable[[Path], str]
FileId = tuple[int, int]


class SettingRefused(Exception):
    """The signing setting is not a file safe to read; *reason* completes "the file ..."."""

    def __init__(self, reason: str) -> None:
        """Record why the file was refused, in words that name no path."""
        super().__init__(reason)
        self.reason = reason


def read_setting_text(path: Path) -> str:
    """Read *path* as UTF-8, only from a small regular file of the user's alone to write.

    Opened without following a link (one swapped in after the checkout check is
    refused) and without blocking (a FIFO opens at once and is refused as not a regular
    file), then judged through the descriptor: a regular file, the running user's, with
    no group or other write, of at most :data:`SETTING_MAX_BYTES`. Raises
    :class:`SettingRefused` for any of those, ``FileNotFoundError`` for an absent file,
    and any other ``OSError`` or ``UnicodeDecodeError`` as itself.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        if path.is_dir():
            raise SettingRefused("is not a regular file")
        return path.read_text(encoding="utf-8")  # no POSIX uid, mode or no-follow open
    else:  # pragma: only-on posix
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise SettingRefused(
                    "is a symbolic link; name the file itself"
                ) from exc
            raise
        try:
            _require_safe_setting(os.fstat(descriptor))
            data = _read_capped(descriptor)
        finally:
            os.close(descriptor)
        return data.decode("utf-8")


def _require_safe_setting(status: os.stat_result) -> None:  # pragma: only-on posix
    """:class:`SettingRefused` unless *status* is a small regular file only its user writes."""
    if sys.platform == "win32":  # pragma: only-on win32
        return  # no POSIX uid to compare; read_setting_text never calls this there
    if not stat.S_ISREG(status.st_mode):
        raise SettingRefused("is not a regular file")
    if status.st_uid != os.getuid():
        raise SettingRefused("belongs to another user")
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE:
        raise SettingRefused(
            f"has mode {mode:04o}, which lets group or others write it: "
            "run chmod go-w on it"
        )
    if status.st_size > SETTING_MAX_BYTES:
        raise SettingRefused(f"is larger than {SETTING_MAX_BYTES} bytes")


def _read_capped(descriptor: int) -> bytes:  # pragma: only-on posix
    """Up to one byte past the cap from *descriptor*; a file that grew past it is refused."""
    chunks: list[bytes] = []
    remaining = SETTING_MAX_BYTES + 1
    while remaining > 0:
        chunk = os.read(descriptor, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    if remaining <= 0:
        raise SettingRefused(f"is larger than {SETTING_MAX_BYTES} bytes")
    return b"".join(chunks)


def _home_spellings(home: Path) -> tuple[Path, ...]:
    """*home* as given and resolved, longest first, so a symlinked home matches either.

    A path that reaches a message is often resolved while ``Path.home()`` names a link
    to it. Longest first, because one spelling can contain the other as a substring.
    """
    spellings = dict.fromkeys((home, home.resolve()))
    return tuple(sorted(spellings, key=lambda each: len(str(each)), reverse=True))


def render_path(path: Path, home: Path) -> str:
    """*path* as shown in a message: under *home*, as given or resolved, as ``~/…``."""
    for base in _home_spellings(home):
        if path == base:
            return _HOME
        if path.is_relative_to(base):
            return f"{_HOME}/{path.relative_to(base).as_posix()}"
    return str(path)


def _tilde_text(text: str, home: Path) -> str:
    """*text* with every path under *home* shown from ``~``, as :func:`render_path` does."""
    for base in _home_spellings(home):
        raw = str(base)
        escaped = raw.replace("\\", "\\\\")
        for prefix in dict.fromkeys((f"{raw}{os.sep}", f"{raw}/", f"{escaped}\\\\")):
            text = text.replace(prefix, f"{_HOME}/")
    return text


def redact(text: str, identity: str, *, home: Path | None = None) -> str:
    """*text* with every common name, team ID and the identity scrubbed.

    The rules are :func:`swgate_redact.redact_text`'s. With *home*, paths under it, as
    given or resolved, are shown from ``~``.
    """
    scrubbed = redact_text(text, identity)
    return scrubbed if home is None else _tilde_text(scrubbed, home)


def git_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """*environ* without any repository-local git variable or the ceiling, in locale C.

    A gate launched from a git hook inherits ``GIT_DIR``, and a ceiling, work-tree,
    index, object or config variable can make git answer for another repository, or
    "not a git repository" for a checkout: any of them would let
    the outside-every-checkout check answer about the wrong repository, or none.
    The set dropped is :data:`GIT_LOCAL_VARIABLES`. ``LC_ALL=C`` keeps git's
    stderr in English, because :func:`is_not_a_repository` matches it verbatim and a
    translated session would turn "no checkout" into an exit 2. ``LC_ALL`` outranks every
    other locale variable, so those are kept as they are.
    """
    env = {
        key: value for key, value in environ.items() if key not in GIT_LOCAL_VARIABLES
    }
    env["LC_ALL"] = _GIT_LOCALE
    return env


def is_not_a_repository(stderr: str) -> bool:
    """Whether git's *stderr* says the folder is outside every repository, and only that.

    Any other failure, a broken ``.git`` file among them, is no answer, so a check that
    reads this cannot fail open.
    """
    return any(phrase in stderr for phrase in _NOT_A_REPOSITORY)


def home_or_default(home: Path | None) -> Path:
    """*home*, or the running user's when the caller gave none, read at call time."""
    return Path.home() if home is None else home


def _git(
    run: RunFn, argv: Sequence[str], cwd: Path, timeout: float, home: Path
) -> subprocess.CompletedProcess[str]:
    """Run one git query; a git that cannot run or times out is a SigningConfigError.

    The exception's own text quotes the argv (``-C <dir>``) or the executable's path, so
    it is shown with *home* as ``~``, so no message carries the home's layout.
    """
    try:
        return run(argv, cwd=cwd, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SigningConfigError(
            f"could not run git, so {_UNCHECKED}: {_tilde_text(str(exc), home)}"
        ) from exc


def _toplevel(cwd: Path, run: RunFn, timeout: float, home: Path) -> Path | None:
    """The top level of the repository holding *cwd*, or None when there is none.

    Only git's "not a git repository" is None. Any other failure (dubious ownership, a
    corrupt or unreadable ``.git``) raises, so the outside-every-checkout check cannot
    fail open.
    """
    argv = ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"]
    done = _git(run, argv, cwd, timeout, home)
    if done.returncode == 0:
        return Path(done.stdout.strip())
    if is_not_a_repository(done.stderr):
        return None
    raise SigningConfigError(
        f"git rev-parse failed (rc {done.returncode}) in {render_path(cwd, home)}, so "
        f"{_UNCHECKED}: {_tilde_text(done.stderr.strip(), home)}"
    )


def checkout_roots(
    target: Path, run: RunFn, *, timeout: float, home: Path | None = None
) -> tuple[Path, ...]:
    """The target's git top level and every worktree of that repository, resolved.

    Outside any git repository there is no checkout, so the answer is ``()``. A ``git``
    that cannot run, times out, fails otherwise, or cannot list the worktrees raises
    :class:`SigningConfigError`: the outside-every-checkout check cannot be skipped by a
    broken tool. Its
    message shows a path under *home* (default: the running user's) from ``~``.
    """
    home_dir = home_or_default(home)
    top = _toplevel(target, run, timeout, home_dir)
    if top is None:
        return ()
    worktrees = ["git", "worktree", "list", "--porcelain"]
    listed = _git(run, worktrees, target, timeout, home_dir)
    if listed.returncode != 0:
        raise SigningConfigError(
            f"git worktree list failed (rc {listed.returncode}), so {_UNCHECKED}: "
            f"{_tilde_text(listed.stderr.strip(), home_dir)}"
        )
    roots = [top]
    roots.extend(
        Path(line[len(_WORKTREE_PREFIX) :])
        for line in listed.stdout.splitlines()
        if line.startswith(_WORKTREE_PREFIX)
    )
    return tuple(dict.fromkeys(root.resolve() for root in roots))


def enclosing_checkout(
    path: Path, run: RunFn, *, timeout: float, home: Path | None = None
) -> tuple[Path, ...]:
    """The top level of any repository holding the setting *path*, as ``()`` or one root.

    Asked from the path's nearest existing directory, since git needs one to start from,
    and git answers from the real path, case and links canonicalized, for any repository:
    the target's, a nested one, or an unrelated one such as a dotfiles checkout. *home*
    is as :func:`checkout_roots` takes it.
    """
    resolved = path.resolve()
    # The filesystem root always exists, so the search always ends on a directory.
    start = next(each for each in (resolved, *resolved.parents) if each.is_dir())
    top = _toplevel(start, run, timeout, home_or_default(home))
    return () if top is None else (top.resolve(),)


def _file_id(path: Path) -> FileId | None:
    """*path*'s device and inode, or None when it cannot be stat'd."""
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_dev, status.st_ino


def _refuse_inside(path: Path, roots: Sequence[Path], home: Path) -> Path:
    """*path* resolved, or :class:`SigningConfigError` when it is at or under any root.

    A root matches lexically, or by file identity against any existing ancestor, which is
    what catches a case variant on a case-insensitive volume: ``resolve`` keeps the given
    spelling, so ``Workspace`` and ``workspace`` differ lexically yet are one directory.
    """
    resolved = path.resolve()
    ancestors = {
        found
        for each in (resolved, *resolved.parents)
        if (found := _file_id(each)) is not None
    }
    for root in roots:
        root_id = _file_id(root)
        if resolved.is_relative_to(root.resolve()) or root_id in ancestors:
            raise SigningConfigError(
                f"{_REFUSAL}: {render_path(path, home)} is inside "
                f"{render_path(root, home)}"
            )
    return resolved


def read_signing_identity(
    path: Path,
    *,
    checkout_roots: Sequence[Path],
    read_text: ReadTextFn = read_setting_text,
    home: Path | None = None,
) -> SigningSetting:
    """The signing setting at *path*: :class:`Configured`, or :class:`NotConfigured`.

    Raises :class:`SigningConfigError` for a path inside any of *checkout_roots*, an
    unreadable or non-TOML file, one :func:`read_setting_text` refuses (a link, not a
    regular file, another user's, writable by group or others, over the cap), or a
    missing, empty or non-string ``identity`` or one with a control or format character. The file
    read is the resolved path the check accepted, not the one given. No message quotes
    the file's content, which is where the team ID is, and each shows a path under *home*
    (default: the running user's) from ``~``.
    """
    home_dir = home_or_default(home)
    resolved = _refuse_inside(path, checkout_roots, home_dir)
    shown = render_path(path, home_dir)
    try:
        text = read_text(resolved)
    except FileNotFoundError:
        return NotConfigured(path)
    except SettingRefused as exc:
        raise SigningConfigError(f"the signing setting {shown} {exc.reason}") from exc
    except UnicodeDecodeError as exc:
        raise SigningConfigError(f"the signing setting {shown} is not UTF-8") from exc
    except OSError as exc:
        raise SigningConfigError(
            f"cannot read the signing setting {shown}: {os_reason(exc)}"
        ) from exc
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise SigningConfigError(f"the signing setting {shown} is not TOML") from exc
    identity = data.get(IDENTITY_KEY)
    if not isinstance(identity, str) or not identity.strip():
        raise SigningConfigError(
            f'the signing setting {shown} needs {IDENTITY_KEY} = "<name>", '
            "a non-empty string"
        )
    if _has_unprintable(identity.strip()):
        # Never echoed: the identity is passed to codesign and shown in part, so a NUL
        # or a terminal escape in it would truncate an argument or rewrite the screen.
        raise SigningConfigError(
            f'the signing setting {shown} needs {IDENTITY_KEY} = "<name>", '
            "a string with no control or format character"
        )
    return Configured(identity.strip())


def _has_unprintable(text: str) -> bool:
    """Whether *text* holds a control (Cc) or format (Cf) character."""
    return any(unicodedata.category(each) in _UNPRINTABLE_CATEGORIES for each in text)
