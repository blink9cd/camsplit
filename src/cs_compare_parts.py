"""A compare run's part files, its publishing, its folder, its tripwire, and its probe.

Each output of a compare run is written into a part file made here exclusively, so the
only files a run ever removes are its own, and is published by cs_publish, which never
overwrites, into a folder claimed here: the first free `compare` folder (`compare-2`
when that is taken) under the clip's slug in the work folder. Every kind of compare run
holds its outputs to these rules by calling this one module.

Only probe_clip runs a program, ffprobe, reading the clip as both runs' passes read it;
`program` only chooses the name a runner is given.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import cs_area
import cs_compare
import cs_probe
import cs_proc
from cs_errors import InputChangedError, ProcessError, UsageError
from cs_publish import publish_bytes, publish_file
from cs_types import ProbeFacts


def probe_clip(clip: Path, *, runner: cs_proc.Runner = cs_proc.run) -> ProbeFacts:
    """The clip's ProbeFacts, read as cs_probe.demuxer_for names: as MP4 when `.mp4`.

    Both compare runs probe the clip with this by default, so each reads it as its
    passes do.
    """
    return cs_probe.probe(clip, runner=runner, demuxer=cs_probe.demuxer_for(clip))


def publish(part: Path, final: Path) -> None:
    """Publish the finished `part` as `final`; UsageError if another program took it."""
    try:
        publish_file(part, final)
    except FileExistsError as exc:
        raise UsageError(
            f"{final} already exists; an output is never overwritten"
        ) from exc


def publish_page(final: Path, payload: bytes) -> None:
    """Publish one report file's bytes; UsageError if another program took the name."""
    try:
        publish_bytes(final, payload)
    except FileExistsError as exc:
        raise UsageError(
            f"{final} already exists; an output is never overwritten"
        ) from exc


def remove_parts(parts: Sequence[Path]) -> None:
    """Remove these part files: each one compare made, and has not handed on."""
    for part in parts:
        part.unlink(missing_ok=True)


def make_parts(finals: Sequence[Path]) -> list[Path]:
    """Create each final path's part file, empty and exclusively, so compare owns them.

    ffmpeg then writes into them with `-y`, which can only ever overwrite a file made
    here. A part name another program holds is a ProcessError, the file left as it is,
    and the parts already made are removed.
    """
    made: list[Path] = []
    try:
        for final in finals:
            part = cs_compare.part_path(final)
            try:
                part.open("xb").close()
            except FileExistsError as exc:
                raise ProcessError(
                    f"{part} is taken by another program; it is left as it is"
                ) from exc
            made.append(part)
    except BaseException:
        # Only the parts made above, never the file that stopped the loop; re-raised.
        remove_parts(made)
        raise
    return made


def check_written(parts: Sequence[Path], labels: Sequence[str]) -> None:
    """ProcessError naming the first part ffmpeg left empty: it can exit 0 writing none."""
    for part, label in zip(parts, labels, strict=True):
        if not part.is_file() or part.stat().st_size == 0:
            raise ProcessError(f"ffmpeg wrote no {label}")


def publish_parts(
    parts: Sequence[Path],
    finals: Sequence[Path],
    pending: list[Path],
    published: list[Path],
) -> None:
    """Publish each part as its final, in order, recording each name it publishes.

    A part leaves `pending` before it is handed to publish_file, which removes it on
    every route, so a collision partway leaves `pending` holding only the parts still
    compare's to remove, and `published` what is already out.
    """
    for part, final in zip(parts, finals, strict=True):
        pending.remove(part)
        publish(part, final)
        published.append(final)


def claim_folder(root: Path, clip: Path, subfolders: Sequence[str]) -> Path:
    """Create the first free `compare` folder under the clip's slug, with `subfolders`.

    `subfolders` names each folder to create inside the claimed one.
    """
    tape_dir = root / cs_area.slug(clip.stem)
    tape_dir.mkdir(parents=True, exist_ok=True)
    folder = cs_area.claim_first_free(
        lambda: cs_area.next_free(tape_dir, cs_compare.COMPARE_STEM), Path.mkdir
    )
    for name in subfolders:
        (folder / name).mkdir()
    return folder


def program(name: str, runner: cs_proc.Runner) -> str:
    """The program `name` to run: its absolute path for the real runner, else its name."""
    return cs_proc.require_tool(name) if runner is cs_proc.run else name


def raise_if_changed(clip: Path, before: cs_area.InputPrint, exc: Exception) -> None:
    """While `exc` propagates: InputChangedError from it if the clip changed meanwhile."""
    try:
        cs_area.confirm_unchanged(clip, before)
    except InputChangedError as changed:
        raise changed from exc
