"""compare's --baseline, pure: the pass measuring the picture after it, and that read.

A baseline is one filter chain, checked by cs_compare_variants exactly as a variant's is,
that the left side, the unfiltered stills and every variant start from, so each page asks
what one variant adds to the step before it. The source's idet pass still runs first and
heads the page: its verdict is what says whether the clip needs deinterlacing at all,
which a deinterlacing baseline would hide. A second pass then runs the baseline, then
idet, over the excerpt. Its output stream gives the size of the picture compared, and its
idet counts give the frames it decodes to, which a baseline can change (`crop` the size,
`fps` or a per-field `bwdif` the count); its idet verdict says whether the baseline left
the picture progressive. Every later check, still pick and page size is against that
picture, not the clip. A baseline may grow the picture or its frames only so far, at
most MAX_SIZE_FACTOR times the clip's width or height and MAX_FRAMES_FACTOR times the
excerpt's frames, so a `scale` or an `fps` cannot have every later pass render a
picture or a frame count many times the size of what is compared.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from cs_compare import Excerpt, IdetCounts, input_args, parse_idet, parse_output_size
from cs_errors import ProcessError, UsageError

#: How many times the clip's width or height the picture after a baseline may be.
MAX_SIZE_FACTOR = 4
#: How many times the excerpt's frames the picture after a baseline may decode to.
MAX_FRAMES_FACTOR = 4


def baseline_argv(ffmpeg: str, clip: Path, ex: Excerpt, baseline: str) -> list[str]:
    """The measuring pass: the baseline then idet over the excerpt, at info level."""
    return [
        ffmpeg, "-hide_banner", "-nostats", "-nostdin", *input_args(clip, ex),
        "-an", "-vf", f"{baseline},idet", "-f", "null", "-",
    ]  # fmt: skip


def apply_baseline(
    ex: Excerpt, baseline: str, stderr: str
) -> tuple[Excerpt, IdetCounts]:
    """`ex` as the picture after `baseline`, read from the measuring pass's `stderr`.

    Returns the excerpt carrying the baseline, with the size and frame count after it,
    and idet's counts of that picture. ProcessError when the log gives no size or no
    idet summary, since every check would then be against a guess; UsageError when the
    baseline leaves no frame, or grows the picture or its frames past a cap.
    """
    size = parse_output_size(stderr)
    if size is None:
        raise ProcessError("ffmpeg gave no size for the picture after --baseline")
    counts = parse_idet(stderr)
    if counts is None:
        raise ProcessError(
            "ffmpeg gave no frame count for the picture after --baseline"
        )
    frames = counts.tff + counts.bff + counts.progressive + counts.undetermined
    if frames < 1:
        raise UsageError(f"--baseline leaves no frame of the excerpt: {baseline}")
    _check_caps(ex, size, frames)
    based = dataclasses.replace(
        ex, width=size[0], height=size[1], frames=frames, baseline=baseline
    )
    return based, counts


def _check_caps(ex: Excerpt, size: tuple[int, int], frames: int) -> None:
    """UsageError when the picture after the baseline is past a cap: wider, taller, frames."""
    width, height = size
    if width > MAX_SIZE_FACTOR * ex.width:
        raise UsageError(
            f"--baseline makes the picture wider than {MAX_SIZE_FACTOR} times the "
            f"clip's: {width} from {ex.width}"
        )
    if height > MAX_SIZE_FACTOR * ex.height:
        raise UsageError(
            f"--baseline makes the picture taller than {MAX_SIZE_FACTOR} times the "
            f"clip's: {height} from {ex.height}"
        )
    if frames > MAX_FRAMES_FACTOR * ex.frames:
        raise UsageError(
            f"--baseline makes more than {MAX_FRAMES_FACTOR} times the excerpt's "
            f"frames: {frames} from {ex.frames}"
        )
