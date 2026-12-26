"""Apply a plan: encode one clip per planned recording, confirm each, and list them.

`cut_tape` re-encodes every clip of a plan.json from its tape with one ffmpeg call per
clip (an input-side seek with a re-encode is frame-accurate), into a new `clips` folder
beside the plan, and writes `splits.csv` beside that. Both names take the next free
number when taken (`clips-2`, `splits-2.csv`), so a second cut of an edited plan never
touches the first.

Each clip is encoded under a `.part.mp4` name, which ffmpeg's `-n` refuses to write over,
then probed: its duration must be within one frame of the planned span, plus a
millisecond-rounding allowance, and it must have audio when the tape does. Only then is it
published under its final name, by cs_publish, which never overwrites. A clip that fails
the check keeps its `.part.mp4` for inspection. The only file camsplit removes is its own
temporary one, which includes a confirmed part whose final name another program took
mid-encode (cs_publish).

The tape is only read, never changed: fingerprinted first and confirmed unchanged last,
and opened through cs_probe.input_args, so only as a container camsplit accepts. The
entry point assumes ffmpeg and ffprobe are on PATH unless a test passes its own runner
and prober.
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cs_area
import cs_plan
import cs_probe
import cs_proc
import cs_progress
from cs_errors import ProcessError, UsageError
from cs_plan import PlanClip
from cs_publish import publish_bytes, publish_file
from cs_types import ProbeFacts

#: The stem of the folder the clips go in, and of the list beside it.
CLIPS_STEM, SPLITS_STEM, SPLITS_SUFFIX = "clips", "splits", ".csv"
CLIP_SUFFIX, PART_SUFFIX = ".mp4", ".part.mp4"
#: splits.csv's header, one row per clip after it.
SPLITS_COLUMNS = ("index", "file", "start", "end", "duration", "flags", "first_stamp")
#: How a clip's several flags share one CSV cell.
FLAG_SEPARATOR = ";"
#: The characters a spreadsheet reads as the start of a formula when a cell opens with one.
FORMULA_LEADS = ("=", "+", "-", "@", "\t", "\r")
#: What makes such a cell plain text again: a spreadsheet shows the rest as written.
INERT_PREFIX = "'"
#: x264's quality scale: 0 is lossless, 51 the worst.
CRF_MIN, CRF_MAX = 0, 51
#: x264's speed presets, fastest first; a slower one packs the same quality smaller.
X264_PRESETS = (
    "ultrafast", "superfast", "veryfast", "faster", "fast",
    "medium", "slow", "slower", "veryslow", "placebo",
)  # fmt: skip
# An AAC bitrate in whole kilobits per second, as ffmpeg's -b:a takes it ("192k").
_BITRATE = re.compile(r"[1-9][0-9]*k")
# How far past one frame a correct clip's probed duration may stray. The probe reads
# the longer stream, and the video is quantized to the frame grid, which one frame
# covers; on top of that, -ss and -t are written rounded to 0.001 s, which this covers.
ROUNDING_ALLOWANCE_S = 0.002
# A standard-definition re-encode runs faster than real time on any recent machine, so
# ten seconds per second of clip, on top of a fixed allowance for startup, only stops a
# hang; it never cuts a slow but working encode short.
ENCODE_TIMEOUT_BASE_S = 120.0
ENCODE_TIMEOUT_PER_SECOND = 10.0

# x264's quality for every encode camsplit makes, a clip by default and a synthetic tape.
DEFAULT_CRF = 18

type Prober = Callable[[Path], ProbeFacts]


@dataclass(frozen=True)
class EncodeSettings:
    """How each clip is encoded: x264 quality and speed, and the AAC bitrate."""

    crf: int = DEFAULT_CRF
    preset: str = "medium"
    audio_bitrate: str = "192k"


def bitrate(text: str) -> str:
    """`text` if it is a whole number of kilobits such as "192k"; else ValueError."""
    if not _BITRATE.fullmatch(text):
        raise ValueError(f"not a bitrate in kilobits such as 192k: {text!r}")
    return text


def clip_name(slug: str, index: int) -> str:
    """A clip's file name: the plan's slug and the clip's two-digit number."""
    return f"{slug}_clip{index:02d}{CLIP_SUFFIX}"


def part_path(out: Path) -> Path:
    """Where the clip `out` is encoded before it is confirmed and published."""
    return out.with_suffix(PART_SUFFIX)


#: Memory bound for one clip encode ffmpeg invocation (measured ~617 MiB peak RSS on
#: macOS 720p H.264/AAC; 4 GiB gives ~6.6x headroom).
ENCODE_MEMORY_LIMIT = 4 << 30


def run_cut(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run one cut ffmpeg call under ENCODE_MEMORY_LIMIT."""
    # native-input: ffmpeg cut_encode
    return cs_proc.run_bounded(argv, timeout, memory_limit=ENCODE_MEMORY_LIMIT)


#: Runners that invoke the real ffmpeg binary on PATH.
_REAL_RUNNERS: tuple[cs_proc.Runner, ...] = (cs_proc.run, run_cut)


def encode_timeout(seconds: float) -> float:
    """The time one clip of `seconds` may take to encode, capped at a finite maximum."""
    return cs_proc.cap_timeout(
        ENCODE_TIMEOUT_BASE_S + seconds * ENCODE_TIMEOUT_PER_SECOND
    )


def clip_argv(
    ffmpeg: str, tape: Path, clip: PlanClip, out: Path, enc: EncodeSettings
) -> list[str]:
    """The ffmpeg argv that encodes `clip` of `tape` into `out`'s part file.

    `-n` refuses an existing part file rather than overwrite it. The first video and the
    first audio stream are kept; the trailing `?` lets a tape with no audio encode too.
    """
    duration = clip.end - clip.start
    return [
        ffmpeg, "-v", "error", "-n",
        "-ss", f"{clip.start:.3f}", *cs_probe.input_args(tape),
        "-i", cs_proc.ffmpeg_file(tape),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-crf", str(enc.crf), "-preset", enc.preset,
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", enc.audio_bitrate,
        "-movflags", "+faststart", cs_proc.ffmpeg_file(part_path(out)),
    ]  # fmt: skip


def confirm_clip(
    out: Path, clip: PlanClip, fps: float, *, has_audio: bool, prober: Prober
) -> None:
    """Raise ProcessError unless `out` is `clip`'s span long and has the sound it should.

    The probed duration must lie within one frame (at `fps`, the tape's rate) plus
    ROUNDING_ALLOWANCE_S of the planned span, and when the tape `has_audio` the clip
    must carry an audio stream.
    """
    facts = prober(out)
    span = clip.end - clip.start
    if not (abs(facts.duration - span) <= 1.0 / fps + ROUNDING_ALLOWANCE_S):
        raise ProcessError(
            f"{out} lasts {facts.duration:.3f} s, not the planned {span:.3f} s"
        )
    if has_audio and not facts.has_audio:
        raise ProcessError(f"{out} has no audio, but its tape does")


@dataclass(frozen=True)
class _Job:
    """What every clip of one cut shares: the programs, the tape, and the settings."""

    ffmpeg: str
    tape: Path
    facts: ProbeFacts
    enc: EncodeSettings
    runner: cs_proc.Runner
    prober: Prober


def _cut_one(job: _Job, clip: PlanClip, out: Path) -> None:
    """Encode, confirm, and publish one clip as `out`; a failed check keeps the part."""
    span = clip.end - clip.start
    job.runner(
        clip_argv(job.ffmpeg, job.tape, clip, out, job.enc), encode_timeout(span)
    )
    part = part_path(out)
    confirm_clip(
        part, clip, job.facts.fps, has_audio=job.facts.has_audio, prober=job.prober
    )
    try:
        publish_file(part, out)
    except FileExistsError as exc:
        raise UsageError(f"{out} already exists; a clip is never overwritten") from exc


def inert_cell(text: str) -> str:
    """`text` as a CSV cell no spreadsheet runs: a formula's lead gets INERT_PREFIX."""
    return INERT_PREFIX + text if text.startswith(FORMULA_LEADS) else text


def splits_csv(rows: Sequence[tuple[PlanClip, str]]) -> bytes:
    """splits.csv's bytes: the header, then each clip with its file's relative path.

    Every cell passes through inert_cell, behind the plan's own checks, so no hand
    edit can plant a formula for a spreadsheet opening the list to run.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(SPLITS_COLUMNS)
    for clip, file in rows:
        cells = (
            str(clip.index),
            file,
            f"{clip.start:.3f}",
            f"{clip.end:.3f}",
            f"{clip.end - clip.start:.3f}",
            FLAG_SEPARATOR.join(clip.flags),
            clip.first_stamp or "",
        )
        writer.writerow(inert_cell(cell) for cell in cells)
    return buffer.getvalue().encode("utf-8")


def _publish_splits(run_dir: Path, payload: bytes) -> Path:
    """Publish splits.csv under the first free splits name in `run_dir`."""
    return cs_area.claim_first_free(
        lambda: cs_area.next_free(run_dir, SPLITS_STEM, SPLITS_SUFFIX),
        lambda target: publish_bytes(target, payload),
    )


def _start(
    tape: Path, plan_path: Path, runner: cs_proc.Runner, prober: Prober
) -> tuple[cs_plan.Plan, cs_area.InputPrint, ProbeFacts, str]:
    """Check everything before any write: the run folder, the plan, the tape, ffmpeg."""
    cs_area.check_output_allowed(plan_path.parent, [tape])
    plan = cs_plan.load_plan(plan_path)
    before = cs_area.fingerprint_input(tape)
    facts = prober(tape)
    cs_plan.check_plan_matches(plan, tape, facts)
    ffmpeg = cs_proc.require_tool("ffmpeg") if runner in _REAL_RUNNERS else "ffmpeg"
    return plan, before, facts, ffmpeg


def cut_tape(
    tape: Path,
    plan_path: Path,
    enc: EncodeSettings,
    *,
    runner: cs_proc.Runner = run_cut,
    prober: Prober = cs_probe.probe,
    on_clip: cs_progress.OnClip | None = None,
) -> Path:
    """Cut every clip of the plan at `plan_path` from `tape`; return the clips folder.

    Everything is written beside the plan. A plan made for another tape, or one inside
    an input folder, is refused before any write. ffmpeg is looked up on PATH only when
    the default runner is used, so a test passing its own needs none installed. `on_clip`
    hears each clip's number and total before its encode starts.
    """
    plan, before, facts, ffmpeg = _start(tape, plan_path, runner, prober)
    run_dir = plan_path.parent
    clips_dir = cs_area.claim_first_free(
        lambda: cs_area.next_free(run_dir, CLIPS_STEM), Path.mkdir
    )
    job = _Job(ffmpeg, tape, facts, enc, runner, prober)
    tick = cs_progress.clip_counter(on_clip, len(plan.clips))
    rows: list[tuple[PlanClip, str]] = []
    for clip in plan.clips:
        tick()
        name = clip_name(plan.slug, clip.index)
        _cut_one(job, clip, clips_dir / name)
        rows.append((clip, f"{clips_dir.name}/{name}"))
    _publish_splits(run_dir, splits_csv(rows))
    cs_area.confirm_unchanged(tape, before)
    return clips_dir
