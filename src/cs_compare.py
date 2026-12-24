"""compare's pure half: the excerpt, the still picks, idet, failure reasons, and argv.

`compare` renders a clip's excerpt before and after each cleanup filter, so the filters a
later cleanup applies can be chosen by eye. Everything here is pure: the excerpt and its
still picks worked out from the clip's probed facts and the frames idet saw, idet's
summary line read, a failed program's message cut to the one line naming the problem,
the side-by-side video's probe read and checked, and every ffmpeg argv built. The
variants themselves are cs_compare_variants'. An excerpt may carry a --baseline, which
every graph here starts both sides from, and every pass but idet's runs before the
variant's filter: idet measures the source. cs_compare_cli runs all of it, and
cs_compare_page writes what it produced.
"""

from __future__ import annotations

import argparse
import dataclasses
import math
import re
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cs_clip_txt
import cs_names
import cs_probe
import cs_proc
from cs_compare_variants import Variant, after_baseline
from cs_errors import ProcessError, UsageError
from cs_types import ProbeFacts

#: The longest excerpt compare renders: a sample of a clip, not a whole one.
MAX_SECONDS = 120.0
DEFAULT_START_S, DEFAULT_SECONDS = 0.0, 10.0
#: How many stills each variant shows, by default and at most.
DEFAULT_STILLS, MIN_STILLS, MAX_STILLS = 3, 1, 8
#: Every ffmpeg pass is bounded by a fixed allowance plus this much per excerpt second:
#: the slowest default filter, nlmeans, measured 0.06x real time on SD video, about 17 s
#: a second, and a render adds the encode to that.
TIMEOUT_BASE_S, TIMEOUT_PER_SECOND = 120.0, 60.0
#: The side-by-side video's x264 quality: close to transparent at a fraction of the
#: size of CRF 12. The lossless stills are the evidence; the video shows the motion.
RENDER_CRF = "16"
#: The longest failure reason printed: one line, cut at a word.
MAX_REASON_CHARS = 200
#: The folder each run claims, and what it holds.
COMPARE_STEM, JSON_NAME, HTML_NAME = "compare", "compare.json", "compare.html"
STILLS_DIR, VIDEOS_DIR = "stills", "videos"
STILL_SUFFIX, VIDEO_SUFFIX, PART_INFIX = ".png", ".mp4", ".part"
# A program's failure as cs_proc.run words it: the program, its exit code, its stderr tail.
_EXITED = re.compile(r"(\S+ exited -?[0-9]+): (.*)", re.DOTALL)
# An output's video stream in ffmpeg's info log; the last is read, as a name can spoof one.
_OUTPUT_SIZE = re.compile(
    r"^Output #0\b.*?^\s*Stream #0:0\b[^\n]*?: Video: [^\n]*?, "
    r"([0-9]{1,6})x([0-9]{1,6})[ ,\n]",
    re.DOTALL | re.MULTILINE,
)
# idet's summary over the whole excerpt; ffmpeg prints it at the info level.
_IDET_LINE = re.compile(
    r"Multi frame detection:\s*TFF:\s*([0-9]{1,18})\s*BFF:\s*([0-9]{1,18})"
    r"\s*Progressive:\s*([0-9]{1,18})\s*Undetermined:\s*([0-9]{1,18})"
)


@dataclass(frozen=True)
class CompareSettings:
    """One run's choices: the excerpt's start and length, stills, variants, baseline."""

    start: float
    seconds: float
    stills: int
    variants: tuple[Variant, ...]
    baseline: str | None = None


@dataclass(frozen=True)
class Excerpt:
    """The stretch of the clip compared: its start and length, rate, size, frame count.

    With a `baseline`, the size and frame count are those of the picture after it,
    which is what every side of every comparison shows; the rate stays the clip's.
    """

    start: float
    seconds: float
    fps: float
    width: int
    height: int
    frames: int
    baseline: str | None = None


@dataclass(frozen=True)
class IdetCounts:
    """The idet filter's multi-frame verdicts over the excerpt, one count per kind."""

    tff: int
    bff: int
    progressive: int
    undetermined: int


@dataclass(frozen=True)
class StackFacts:
    """What ffprobe reads of a side-by-side video: its size, and how many frames."""

    width: int
    height: int
    frames: int


@dataclass(frozen=True)
class VariantResult:
    """How one variant went: its failure reason (None when it passed), speed, and files.

    `stills` and `video` are paths relative to the compare folder. A failed variant
    has no speed, and holds only what it published before it failed, which is nothing
    unless another program took one of its names partway through.
    """

    variant: Variant
    reason: str | None
    filter_seconds: float | None
    realtime: float | None
    stills: tuple[str, ...]
    video: str | None

    @property
    def ok(self) -> bool:
        """Whether the variant rendered."""
        return self.reason is None


@dataclass(frozen=True)
class CompareRun:
    """Everything compare.json and compare.html report about one run."""

    tool_version: str
    clip: str
    excerpt: Excerpt
    idet: IdetCounts | None
    picks: tuple[int, ...]
    original_stills: tuple[str, ...]
    results: tuple[VariantResult, ...]
    baseline_idet: IdetCounts | None = None


def _number(text: str) -> float:
    """`text` as a finite float; ArgumentTypeError otherwise."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a finite number, not {text!r}")
    return value


def start_option(text: str) -> float:
    """--start: seconds into the clip, a finite number of at least 0."""
    value = _number(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be at least 0, not {text!r}")
    return value


def seconds_option(text: str) -> float:
    """--seconds: the excerpt's length, above 0 and at most MAX_SECONDS."""
    value = _number(text)
    if not 0 < value <= MAX_SECONDS:
        raise argparse.ArgumentTypeError(
            f"must be above 0 and at most {MAX_SECONDS:g}, not {text!r}"
        )
    return value


def stills_option(text: str) -> int:
    """--stills: how many stills each variant shows, a whole number in range."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not MIN_STILLS <= value <= MAX_STILLS:
        raise argparse.ArgumentTypeError(
            f"must be a whole number from {MIN_STILLS} to {MAX_STILLS}, not {text!r}"
        )
    return value


def excerpt_of(facts: ProbeFacts, start: float, seconds: float) -> Excerpt:
    """The excerpt `seconds` long from `start`, clamped to the clip's end.

    UsageError when `start` is at or past the end, or the excerpt holds no whole frame.
    """
    if start >= facts.duration:
        raise UsageError(
            f"--start {start:g} is at or past the clip's end ({facts.duration:.3f} s)"
        )
    length = min(seconds, facts.duration - start)
    frames = math.floor(length * facts.fps)
    if frames < 1:
        raise UsageError(f"the excerpt from --start {start:g} holds no whole frame")
    return Excerpt(start, length, facts.fps, facts.width, facts.height, frames)


def still_picks(count: int, frames: int) -> tuple[int, ...]:
    """`count` frame indexes spread evenly over `frames`, each at its slice's middle.

    Clamped to the last frame and made unique, so a short excerpt gives fewer.
    """
    picks = {min(frames - 1, round((i + 0.5) / count * frames)) for i in range(count)}
    return tuple(sorted(picks))


# fuzz-target
def parse_idet(stderr: str) -> IdetCounts | None:
    """The last idet multi-frame summary in ffmpeg's `stderr`, or None when there is none.

    The last one is the run's: ffmpeg can configure a graph twice, and the first,
    unused instance reports all zeros.
    """
    found = list(_IDET_LINE.finditer(stderr))
    if not found:
        return None
    tff, bff, progressive, undetermined = (int(g) for g in found[-1].groups())
    return IdetCounts(tff, bff, progressive, undetermined)


def idet_verdict(counts: IdetCounts | None) -> str:
    """The verdict on the frames idet called: undetermined, interlaced, or progressive.

    `undetermined` when idet left more frames uncalled than it called, since a verdict
    on the few it did call says little (grain does this); else `interlaced` when more
    frames read as either field order than as progressive.
    """
    if counts is None:
        return "unknown"
    called = counts.tff + counts.bff + counts.progressive
    if counts.undetermined > called:
        return "undetermined"
    interlaced = counts.tff + counts.bff > counts.progressive
    return "interlaced" if interlaced else "progressive"


def with_decoded_frames(ex: Excerpt, counts: IdetCounts | None) -> Excerpt:
    """`ex` with the frame count idet saw, the frames the excerpt really decodes to.

    The probed duration is the container's, which longer audio can stretch past the
    video's end, so the estimate from it can count frames that never decode. idet calls
    each frame once, so its four counts add up to them. Without a summary the estimate
    stands. UsageError when the excerpt decodes to no frame at all.
    """
    if counts is None:
        return ex
    frames = counts.tff + counts.bff + counts.progressive + counts.undetermined
    if frames < 1:
        raise UsageError(
            f"--start {ex.start:g} holds no video frame: the clip's video ends before "
            "it, though its audio or container runs on"
        )
    return dataclasses.replace(ex, frames=frames)


# fuzz-target
def failure_reason(
    message: str, programs: Sequence[str], folders: Sequence[Path] = ()
) -> str:
    """A failure's `message` as one printable line of whole words, `folders` cut out.

    A program's absolute path from `programs` is cut to its name, and a nonzero exit
    keeps from its stderr tail only the first line, the one that names the problem
    (ffmpeg's later lines repeat that it failed). The line is cut at a word to
    MAX_REASON_CHARS, after every path of `folders` is cut to the names below it.
    """
    for program in programs:
        if message.startswith(program):
            message = Path(program).name + message[len(program) :]
            break
    exited = _EXITED.fullmatch(message)
    if exited is not None:
        line = cs_names.problem_line(exited.group(2), folders)
        message = f"{exited.group(1)}: {line}" if line else exited.group(1)
    message = cs_clip_txt.one_line(cs_names.hide_folders(message, folders))
    return textwrap.shorten(
        message, width=MAX_REASON_CHARS, placeholder=" ...", break_on_hyphens=False
    )


def run_timeout(seconds: float) -> float:
    """The bound on one ffmpeg pass over an excerpt `seconds` long."""
    return TIMEOUT_BASE_S + TIMEOUT_PER_SECOND * seconds


def input_args(clip: Path, ex: Excerpt) -> list[str]:
    """The excerpt as ffmpeg's input: an input-side seek and length, then the clip.

    The clip is opened through cs_probe.input_args: only as a whitelisted container, and
    as MP4 when named `.mp4`, so one that is really an ffconcat script fails rather than
    pulling in a file never named, whatever its name.
    """
    return [
        "-ss", f"{ex.start:.3f}", "-t", f"{ex.seconds:.3f}",
        *cs_probe.input_args(clip), "-i", cs_proc.ffmpeg_file(clip),
    ]  # fmt: skip


def idet_argv(ffmpeg: str, clip: Path, ex: Excerpt) -> list[str]:
    """The interlace measure: idet over the excerpt, its summary logged at info level."""
    return [
        ffmpeg, "-hide_banner", "-nostats", "-nostdin", *input_args(clip, ex),
        "-an", "-vf", "idet", "-f", "null", "-",
    ]  # fmt: skip


def timing_argv(ffmpeg: str, clip: Path, ex: Excerpt, variant: Variant) -> list[str]:
    """The timing pass: baseline (if any) then filter, into nothing, so no encode is timed."""
    return [
        ffmpeg, "-v", "error", "-nostdin", *input_args(clip, ex),
        "-an", "-vf", after_baseline(ex.baseline, variant.filter), "-f", "null", "-",
    ]  # fmt: skip


def _select_chains(picks: Sequence[int]) -> list[str]:
    """One chain per pick, taking that frame from its branch `sN` as the link `pN`."""
    return [f"[s{i}]select=eq(n\\,{k})[p{i}]" for i, k in enumerate(picks)]


def _branches(count: int) -> str:
    """The `[s0][s1]...` labels of `count` still branches."""
    return "".join(f"[s{i}]" for i in range(count))


def original_stills_graph(picks: Sequence[int], baseline: str | None = None) -> str:
    """The graph taking each picked frame of the excerpt unfiltered, but by `baseline`."""
    split = "[0:v]" + after_baseline(
        baseline, f"split={len(picks)}{_branches(len(picks))}"
    )
    return ";".join([split, *_select_chains(picks)])


def render_graph(chain: str, picks: Sequence[int], baseline: str | None = None) -> str:
    """The graph stacking the excerpt beside its filtered self, and taking its stills.

    The stills come off the filter's own output, before any encode, so they show the
    filter rather than H.264. Both stacked sides are made yuv420p, which hstack needs,
    and both start from `baseline`, so the page asks what `chain` adds to it.
    """
    return ";".join(
        [
            "[0:v]" + after_baseline(baseline, "split=2[o][f]"),
            "[o]format=yuv420p[ov]",
            f"[f]{chain},split={len(picks) + 1}[fv]{_branches(len(picks))}",
            "[fv]format=yuv420p[fy]",
            "[ov][fy]hstack[out]",
            *_select_chains(picks),
        ]
    )


def _still_outputs(parts: Sequence[Path]) -> list[str]:
    """One single-frame PNG output per still part, from the links `p0`, `p1`, ..."""
    out: list[str] = []
    for i, part in enumerate(parts):
        out += ["-map", f"[p{i}]", "-frames:v", "1", "-update", "1"]
        out.append(cs_proc.ffmpeg_file(part))
    return out


def original_stills_argv(
    ffmpeg: str, clip: Path, ex: Excerpt, picks: Sequence[int], parts: Sequence[Path]
) -> list[str]:
    """The call writing the unfiltered stills into the part files compare made.

    `-y` lets ffmpeg write into those parts; compare made each one exclusively, so it
    never writes over a file compare did not make.
    """
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y", *input_args(clip, ex),
        "-filter_complex", original_stills_graph(picks, ex.baseline),
        *_still_outputs(parts),
    ]  # fmt: skip


def render_argv(
    ffmpeg: str,
    clip: Path,
    ex: Excerpt,
    variant: Variant,
    picks: Sequence[int],
    video: Path,
    stills: Sequence[Path],
) -> list[str]:
    """The one decode writing a variant's side-by-side video and stills into its parts.

    `-y` as in original_stills_argv: every part is one compare made for this call.
    """
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y", *input_args(clip, ex),
        "-filter_complex", render_graph(variant.filter, picks, ex.baseline),
        "-map", "[out]", "-an", "-c:v", "libx264", "-crf", RENDER_CRF,
        "-preset", "medium", "-pix_fmt", "yuv420p", cs_proc.ffmpeg_file(video),
        *_still_outputs(stills),
    ]  # fmt: skip


def size_probe_argv(
    ffmpeg: str, clip: Path, ex: Excerpt, variant: Variant
) -> list[str]:
    """One frame through the baseline (if any) then the filter, logged for its size.

    Run only after a render failed: a filter that changed the picture's height makes
    hstack refuse, and the line saying so is too early in ffmpeg's stderr for the tail
    a failure keeps, so the filtered size is read here instead.
    """
    return [
        ffmpeg, "-hide_banner", "-nostats", "-nostdin", *input_args(clip, ex),
        "-an", "-vf", after_baseline(ex.baseline, variant.filter),
        "-frames:v", "1", "-f", "null", "-",
    ]  # fmt: skip


# fuzz-target
def parse_output_size(stderr: str) -> tuple[int, int] | None:
    """The width and height the last output video in ffmpeg's info log gives, or None."""
    found = [*_OUTPUT_SIZE.finditer(stderr)]
    return (int(found[-1].group(1)), int(found[-1].group(2))) if found else None


def size_change(size: tuple[int, int] | None, ex: Excerpt) -> str | None:
    """Why a render failed, when the filtered picture is not the excerpt's size; or None."""
    if size is None or size == (ex.width, ex.height):
        return None
    return (
        "the filter changed the picture's size: the filtered picture is "
        f"{size[0]}x{size[1]}, not {ex.width}x{ex.height}"
    )


def stack_probe_argv(ffprobe: str, video: Path) -> list[str]:
    """The ffprobe call reading a side-by-side video's size and counting its packets."""
    return [
        ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets",
        "-show_entries", "stream=width,height,nb_read_packets",
        "-of", "default=noprint_wrappers=1", cs_proc.ffmpeg_file(video),
    ]  # fmt: skip


def parse_stack_probe(stdout: str) -> StackFacts:
    """stack_probe_argv's `key=value` lines, in any order; ProcessError if unreadable."""
    values = {
        key: value
        for key, _, value in (line.partition("=") for line in stdout.splitlines())
    }
    try:
        return StackFacts(
            int(values["width"]), int(values["height"]), int(values["nb_read_packets"])
        )
    except (KeyError, ValueError) as exc:
        raise ProcessError(
            f"ffprobe gave no size and frame count for the video: {stdout!r}"
        ) from exc


def check_stack(facts: StackFacts, ex: Excerpt) -> None:
    """ProcessError unless the video is the excerpt twice over, side by side, frame for frame.

    A filter that changes the width gets past hstack, and one that changes the frame
    rate leaves the two sides out of step, so both are caught here.
    """
    want = (2 * ex.width, ex.height)
    if (facts.width, facts.height) != want:
        raise ProcessError(
            "the filter changed the picture's size: the side-by-side video is "
            f"{facts.width}x{facts.height}, not {want[0]}x{want[1]}"
        )
    if facts.frames != ex.frames:
        raise ProcessError(
            "the filter changed the frame count: the side-by-side video holds "
            f"{facts.frames} frames where the excerpt has {ex.frames}"
        )


def still_name(name: str, index: int) -> str:
    """The file name of the still numbered `index` from 1 for the variant `name`."""
    return f"{name}_{index:02d}{STILL_SUFFIX}"


def video_name(name: str) -> str:
    """The file name of the variant `name`'s side-by-side video."""
    return f"{name}{VIDEO_SUFFIX}"


def part_path(final: Path) -> Path:
    """Where ffmpeg writes `final` before it is published: `.part` before its suffix."""
    return final.with_name(f"{final.stem}{PART_INFIX}{final.suffix}")
