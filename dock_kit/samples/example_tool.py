#!/usr/bin/env python3
"""A stand-in tool for the dock kit's sample: counts what is in a folder.

It prints one counts line in the shape ``samples/manifest.json``'s summary pattern reads:
``written <files> · skipped <folders> · errors 0``, where *files* and *folders* are the
visible files and subfolders directly inside ``--path``.

With ``--progress`` it first writes a small run record, ``.example/run-<n>/record.json``
inside the folder, every entry unreached, and prints ``record: .example/run-<n>/`` (the
manifest's record pattern); then, per entry, it fills that entry in and prints
``step N of M`` (the manifest's progress pattern). With
``--undo`` it removes the newest such record folder and prints ``undone 1``, or
``undone 0`` when there is none. Nothing else in the folder is ever changed.

Entry point assumptions: run by the kit (``example_entry.py``) or by hand, with the
sibling ``stdio_utf8`` library two folders up, which it locates from its own path.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "stdio_utf8"))

import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above

#: The hidden folder each run record goes in, inside the counted folder.
RECORDS = ".example"
#: The record file's name inside one run's folder.
RECORD_FILE = "record.json"
#: The record's format, which the manifest's tracks section names.
RECORD_SCHEMA = 1


def visible_entries(folder: Path) -> list[Path]:
    """The entries directly inside *folder* whose names do not start with a dot, sorted."""
    return sorted(path for path in folder.iterdir() if not path.name.startswith("."))


def count_line(folder: Path) -> str:
    """The counts line for *folder*: its visible files and its visible subfolders."""
    entries = visible_entries(folder)
    files = sum(1 for path in entries if path.is_file())
    folders = sum(1 for path in entries if path.is_dir())
    return f"written {files} · skipped {folders} · errors 0"


def write_record(folder: Path) -> None:
    """Write the run's record, print its line, then a step per entry, rewriting it each.

    The record line comes first, right after the record is first written with every
    entry unreached (``after`` null), so a watcher can read it while the steps arrive.
    """
    entries = visible_entries(folder)
    rows: list[dict[str, object]] = [
        {"name": path.name, "after": None} for path in entries
    ]
    relative = f"{RECORDS}/run-{time.time_ns()}"
    run = folder / relative
    run.mkdir(parents=True)
    _save_record(run, rows)
    # Flushed at once: stdout to a pipe is block-buffered, and the kit reads it live.
    print(f"record: {relative}/", flush=True)
    for number, (path, row) in enumerate(zip(entries, rows, strict=True), start=1):
        status, kind = ("written", "file") if path.is_file() else ("skipped", "folder")
        row["after"] = {"status": status, "kind": kind}
        _save_record(run, rows)
        print(f"step {number} of {len(entries)}", flush=True)


def _save_record(run: Path, rows: list[dict[str, object]]) -> None:
    """Write the record file in *run* holding *rows*."""
    document = {"schema": RECORD_SCHEMA, "entries": rows}
    (run / RECORD_FILE).write_text(
        json.dumps(document, indent=2), encoding="utf-8", newline="\n"
    )


def undo_newest(folder: Path) -> int:
    """Remove the newest record folder; how many were removed, 0 or 1."""
    records = folder / RECORDS
    runs = sorted(records.glob("run-*")) if records.is_dir() else []
    if not runs:
        return 0
    shutil.rmtree(runs[-1])
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Print the counts line for --path (or undo its newest record); exit 0."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", required=True, type=Path, help="the folder to count")
    parser.add_argument(
        "--progress",
        action="store_true",
        help="write a run record and print its line first, then a step per entry",
    )
    parser.add_argument(
        "--undo", action="store_true", help="remove the newest run record instead"
    )
    args = parser.parse_args(argv)
    if args.undo:
        print(f"undone {undo_newest(args.path)}")
        return 0
    if args.progress:
        write_record(args.path)
    print(count_line(args.path))
    return 0


if __name__ == "__main__":  # pragma: no cover - the sample's direct entry point
    sys.exit(main())
