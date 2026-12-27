"""Show clips, Open report, and Review boundaries: row actions on a finished run.

All three read the tape's latest dock record (cd_record). Show clips reveals categorize's
`by_year/` folder in Finder, or the categorize run folder itself when no clip was dated;
Open report opens analyze's `report.html` in split's run folder, since categorize writes
no report of its own; Review boundaries starts a local loopback browser review session for
that run. A recorded path that resolves outside the work folder, through `..`, an absolute
path, or a link, is refused: the record is a file anyone could edit.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

import cd_record
import cd_review_server

#: macOS `open` executable, invoked directly without PATH lookup.
OPEN_BIN: Final = "/usr/bin/open"
#: How long `open` may take to hand the path to Finder or the browser.
OPEN_TIMEOUT_SECONDS: Final = 30
#: The folder categorize copies dated clips into, and analyze's report.
BY_YEAR: Final = "by_year"
REPORT: Final = "report.html"

#: Runs one `open` argv; raises OSError or a subprocess error when it fails.
Opener = Callable[[Sequence[str]], object]


def system_opener(argv: Sequence[str]) -> None:  # pragma: no cover - real-host seam
    """Run macOS `open` with *argv*; the tests pass their own opener instead."""
    subprocess.run(list(argv), timeout=OPEN_TIMEOUT_SECONDS, check=True)


#: An action: (work folder, tape, opener) to its exit code.
Action = Callable[[Path, Path, Opener], int]


def _refuse(tape: Path) -> int:
    """Say the tape has no finished run to open; return the exit code."""
    print(f"no finished run of {tape.name} in the work folder", file=sys.stderr)
    return 1


def _resolve_inside(work: Path, target: Path) -> Path | None:
    """Canonical *target* when it lies strictly inside *work*, else None."""
    if "\x00" in str(work) or "\x00" in str(target):
        return None
    real_work = Path(os.path.realpath(work))
    real_target = Path(os.path.realpath(target))
    if real_target == real_work or not real_target.is_relative_to(real_work):
        return None
    return real_target


def _is_regular_file(path: Path) -> bool:
    """Whether *path* exists and is a plain regular file (never following symlinks)."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _open(argv: Sequence[str], opener: Opener, done: str) -> int:
    """Run *argv* through *opener*; print *done* and return 0, or say why it failed."""
    try:
        opener(argv)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"open: {error}", file=sys.stderr)
        return 1
    print(done, file=sys.stdout)
    return 0


def show(work: Path, tape: Path, opener: Opener = system_opener) -> int:
    """Reveal the dated clips of *tape*'s last finished run in Finder."""
    record = cd_record.latest_record(work, tape)
    if record is None:
        return _refuse(tape)
    run = work / record["categorize_run"]
    _clips, dated, _look = cd_record.counts(record["clips"])
    target = run / BY_YEAR if dated else run
    real_target = _resolve_inside(work, target)
    if real_target is None or not real_target.is_dir():
        return _refuse(tape)
    return _open([OPEN_BIN, "-R", "--", str(real_target)], opener, "shown 1")


def report(work: Path, tape: Path, opener: Opener = system_opener) -> int:
    """Open the report of *tape*'s last finished run."""
    record = cd_record.latest_record(work, tape)
    if record is None:
        return _refuse(tape)
    target = work / record["split_run"] / REPORT
    real_target = _resolve_inside(work, target)
    if (
        real_target is None
        or real_target.name != REPORT
        or not _is_regular_file(target)
        or not _is_regular_file(real_target)
    ):
        return _refuse(tape)
    return _open([OPEN_BIN, "--", str(real_target)], opener, "opened 1")


def review(
    work: Path,
    tape: Path,
    opener: Opener = system_opener,
    *,
    global_defaults: Mapping[str, object] | None = None,
) -> int:
    """Pop out the interactive boundary review UI for *tape*'s last finished run."""
    record = cd_record.latest_record(work, tape)
    if record is None:
        return _refuse(tape)
    run_dir = work / record["split_run"]
    real_run = _resolve_inside(work, run_dir)
    if real_run is None or not _is_regular_file(real_run / "plan.json"):
        return _refuse(tape)
    cat_candidate = _resolve_inside(work, work / record["categorize_run"])
    library_dir = (
        cat_candidate
        if cat_candidate is not None and (cat_candidate / "categorize.json").is_file()
        else None
    )
    return cd_review_server.serve_review(
        real_run,
        tape,
        opener,
        open_bin=OPEN_BIN,
        global_defaults=global_defaults,
        library_dir=library_dir,
    )


def library(
    work: Path,
    opener: Opener = system_opener,
    *,
    global_defaults: Mapping[str, object] | None = None,
) -> int:
    """Open the Review App directly to the Library / Re-date tab for *work*."""
    import cd_review_tape

    dirs = cd_review_tape.list_categorized_dirs(work)
    lib_dir: Path | None = Path(dirs[0]) if dirs else None
    return cd_review_server.serve_review(
        None,
        None,
        opener,
        open_bin=OPEN_BIN,
        global_defaults=global_defaults,
        library_dir=lib_dir,
        initial_tab="library",
    )
