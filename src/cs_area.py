"""The inputs/work layout and the read-only inputs: camsplit writes only under work/.

An area is a folder holding a read-only `inputs` folder; camsplit writes only under the
`work` folder beside it, in numbered run folders, and never overwrites or deletes.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_scratch
from cs_errors import InputChangedError, InputError, UsageError

INPUTS_DIR_NAME = "inputs"
WORK_DIR_NAME = "work"
#: Hidden marker file written at a work folder root so folder discovery skips it.
WORK_MARKER: Final = ".camsplit-work"
_MARKER_MODE: Final = 0o644
RUN_PREFIX = "run-"
HASH_CHUNK_BYTES = 8 * 1024 * 1024
# next_free's first numbered name is stem-2: the bare stem is the implicit first.
FIRST_NUMBERED_SUFFIX = 2


@dataclass(frozen=True)
class InputPrint:
    """What is compared before and after a run, to prove an input unchanged: size, mtime, hash."""

    size: int
    mtime_ns: int
    sha256: str


def slug(name: str) -> str:
    """Lowercase `name`, runs of non-alphanumerics to one underscore; 'tape' if empty."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return cleaned or "tape"


def _as_given(path: Path) -> Path:
    """`path` made absolute with `..` collapsed, but no symlink followed."""
    return Path(os.path.abspath(path))


def _is_inputs_folder(path: Path) -> bool:
    """Whether `path` is an inputs folder: named so, or on disk the same folder as one.

    `resolve()` keeps the typed case, so on a case-insensitive volume `INPUTS` names the
    real `inputs` folder under another spelling; identity with `parent/inputs` tells. A
    separate `INPUTS` folder on a case-sensitive volume has its own identity and does not
    count, which casefold() would get wrong.
    """
    if path.name == INPUTS_DIR_NAME:
        return True
    own = _identity(path)
    return own is not None and own == _identity(path.parent / INPUTS_DIR_NAME)


def _inputs_ancestors(path: Path) -> list[Path]:
    """Every ancestor of `path` that is an inputs folder, nearest first."""
    return [parent for parent in path.parents if _is_inputs_folder(parent)]


def find_area(path: Path) -> Path | None:
    """Return the parent of the nearest inputs-folder ancestor, or None.

    The path as given is searched first, so a symlinked file inside `inputs`, or an
    `inputs` folder that is itself a link to another volume, keeps its area; the resolved
    path is the fallback, for a link from outside pointing into an area.
    """
    for candidate in (_as_given(path), path.resolve()):
        found = _inputs_ancestors(candidate)
        if found:
            return found[0].parent.resolve()
    return None


def work_root(
    input_path: Path, explicit: Path | None, *, input_dir: Path | None = None
) -> Path:
    """The work folder: `explicit`, else area/scratch work, else `--input-dir` sibling/scratch."""
    if explicit is not None:
        return explicit.resolve()
    area = find_area(input_path)
    if area is not None:
        routed = cs_scratch.default_work_dir(slug(area.name))
        return routed.resolve() if routed is not None else area / WORK_DIR_NAME
    if input_dir is not None:
        resolved_dir = input_dir.resolve()
        routed = cs_scratch.default_work_dir(slug(resolved_dir.name))
        if routed is not None:
            return routed.resolve()
        return resolved_dir.parent / f"{resolved_dir.name}-{WORK_DIR_NAME}"
    raise UsageError(
        f"{input_path} has no default work folder (not under '{INPUTS_DIR_NAME}' "
        "and not from --input-dir): pass --work"
    )


def mark_work_root(work: Path) -> Path:
    """Ensure `<work>/.camsplit-work` exists as a regular file, written atomically."""
    work.mkdir(parents=True, exist_ok=True)
    marker = work / WORK_MARKER
    if marker.is_symlink() or marker.is_dir():
        raise UsageError(f"{marker} is not a regular file; refusing to update it")
    if marker.is_file():
        return marker
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=work,
        prefix=f".{WORK_MARKER}.",
        suffix=".tmp",
        delete=False,
    )
    tmp_path = Path(handle.name)
    try:
        with handle:
            handle.write("camsplit work folder\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, _MARKER_MODE)
        os.replace(tmp_path, marker)
    except BaseException:  # pragma: no cover - filesystem write failure cleanup
        tmp_path.unlink(missing_ok=True)
        raise
    return marker


def _protected_dirs(inputs: Sequence[Path]) -> list[Path]:
    """Every `inputs` ancestor of each input, plus each folder input or file's real folder."""
    protected: list[Path] = []
    for item in inputs:
        given = _as_given(item)
        resolved = item.resolve()
        named = _inputs_ancestors(given) + _inputs_ancestors(resolved)
        own = [given, resolved] if resolved.is_dir() else [resolved.parent]
        protected += named + [folder.resolve() for folder in named] + own
    return protected


def _identity(path: Path) -> tuple[int, int] | None:
    """The `(st_dev, st_ino)` that names `path`'s folder on disk, or None if absent."""
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_dev, info.st_ino)


def _chain(path: Path) -> list[Path]:
    """`path` and every ancestor, both as given and resolved."""
    given, resolved = _as_given(path), path.resolve()
    return [given, *given.parents, resolved, *resolved.parents]


def check_output_allowed(target: Path, inputs: Sequence[Path]) -> None:
    """Refuse (UsageError) a target inside a protected input folder.

    A target that is, or is under, any inputs folder (`_is_inputs_folder`) is refused
    outright. Otherwise each existing folder on the target's chain is compared with
    the protected folders by identity, not by spelling: a case-insensitive volume answers
    `INPUTS` for `inputs`, and a symlink can reach the same folder under any name.
    """
    refusal = f"refusing to write {target}: it is inside an input folder"
    for path in (_as_given(target), target.resolve()):
        if _is_inputs_folder(path) or _inputs_ancestors(path):
            raise UsageError(f"{refusal} (an '{INPUTS_DIR_NAME}' folder)")
    protected = {_identity(folder) for folder in _protected_dirs(inputs)}
    protected.discard(None)
    if any(_identity(folder) in protected for folder in _chain(target)):
        raise UsageError(refusal)


def next_free(folder: Path, stem: str, suffix: str = "") -> Path:
    """`folder/stem+suffix`, else the first free `stem-N+suffix` from N = 2.

    A dangling symlink counts as taken (lexists), since writing through it would land
    wherever it points. The answer is only a proposal: the caller must create it
    exclusively (`mkdir()` or `open(..., "x")`) and ask again on FileExistsError.
    """
    candidate = folder / f"{stem}{suffix}"
    number = FIRST_NUMBERED_SUFFIX
    while os.path.lexists(candidate):
        candidate = folder / f"{stem}-{number}{suffix}"
        number += 1
    return candidate


def claim_first_free[T](
    propose: Callable[[], Path], create: Callable[[Path], T]
) -> Path:
    """Create the first free name `propose` offers; ask again if one is claimed first.

    next_free only proposes a name, so another program can take it before `create`
    does; `create` must fail with FileExistsError rather than write over it (an
    exclusive `mkdir`, or cs_publish), and the next proposal skips the taken name.
    """
    while True:
        target = propose()
        try:
            create(target)
        except FileExistsError:
            continue
        return target


def new_run_dir(tape_dir: Path) -> Path:
    """Create and return the next free `run-NN` folder under `tape_dir`."""
    tape_dir.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        run_dir = tape_dir / f"{RUN_PREFIX}{number:02d}"
        # mkdir is the existence test, not a separate exists() check: two concurrent runs
        # racing for the same number get one success and one FileExistsError, never a
        # shared folder.
        try:
            run_dir.mkdir()
        except FileExistsError:
            number += 1
            continue
        return run_dir


def fingerprint(path: Path) -> InputPrint:
    """Size, mtime, and SHA-256 of `path`, read in chunks (opened read-only)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    stat = path.stat()
    return InputPrint(stat.st_size, stat.st_mtime_ns, digest.hexdigest())


def refuse_a_file_as_work(work: Path) -> None:
    """UsageError when `work` exists but is not a folder: camsplit makes its run folders in it."""
    if work.exists() and not work.is_dir():
        raise UsageError(f"{work} exists and is not a folder: pass a folder to --work")


def fingerprint_input(path: Path) -> InputPrint:
    """`path`'s fingerprint, taken before a run reads it; unreadable or missing is an InputError.

    The tripwire's first reading: a file that cannot be read before the run starts is an
    unusable input (exit 2), not one that changed during the run (exit 1).
    """
    try:
        return fingerprint(path)
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc.strerror or exc}") from exc


def confirm_unchanged(path: Path, before: InputPrint) -> None:
    """Raise InputChangedError if `path` no longer matches `before`: the read-only tripwire."""
    try:
        after = fingerprint(path)
    except OSError as error:
        # Deleted, renamed, or made unreadable mid-run is a change too, and exits 1.
        raise InputChangedError(
            f"input changed during the run (no longer readable): {path}"
        ) from error
    if after != before:
        raise InputChangedError(f"input changed during the run: {path}")
