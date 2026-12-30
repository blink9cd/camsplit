"""clean's pure half: the checked settings, each clip's deinterlace choice, the chain, argv.

`clean` runs every clip of a clips folder through one fixed order of cleanup steps:
deinterlace with bwdif, mask the head-switching band along the bottom, shift the chroma
left, then a light hqdn3d. Each step is one named option whose value is checked here, a
whole number in range or one of a few words, and the filter chain is built only from
those checked values, so no free text ever reaches ffmpeg. Whether a clip is
deinterlaced is decided per clip from idet's reading (`--deinterlace auto`), or forced
on or off. Everything here is pure; cs_clean_run runs it.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import cs_cut
import cs_probe
import cs_proc
from cs_compare import IdetCounts, idet_verdict
from cs_errors import InputError, ProcessError, UsageError
from cs_types import ProbeFacts

#: The folder each run claims beside the clips folder, and the record it writes there.
CLEAN_STEM, RECORD_NAME = "clean", "clean.json"
#: The only clips clean reads: what cut writes.
CLIP_SUFFIX = cs_cut.CLIP_SUFFIX
#: The format every clip is read as, whatever its content says: unforced, ffmpeg would
#: read an ffconcat script named `.mp4` as one, and clean a file it never listed.
CLIP_DEMUXER = cs_probe.CLIP_DEMUXER
#: --deinterlace's words: follow idet's reading, or always, or never.
DEINTERLACE_MODES = ("auto", "on", "off")
DEFAULT_DEINTERLACE = "auto"
#: The head-switching band's default height in lines, and the tallest band allowed.
DEFAULT_BAND_LINES, MAX_BAND_LINES = 12, 64
#: How far left the chroma moves by default, in pixels, and the furthest allowed.
DEFAULT_CHROMA_SHIFT, MAX_CHROMA_SHIFT = 4, 16
#: --denoise's words, and each one's hqdn3d strengths (None runs no denoiser).
DENOISE_FILTERS: dict[str, str | None] = {"light": "hqdn3d=2:1.5:3:2.25", "none": None}
DEFAULT_DENOISE = "light"
#: bwdif emitting one frame per frame, so the rate and frame count stay the clip's.
BWDIF = "bwdif=mode=send_frame:parity={parity}:deint=all"
#: The field orders bwdif is told; top first is what ffmpeg assumes when it is unknown.
TOP_FIRST, BOTTOM_FIRST = "tff", "bff"
#: What runs when every step is off: the picture unchanged, still re-encoded.
NULL_FILTER = "null"
#: Every pass over a clip is bounded by a fixed allowance plus this much per clip second,
#: capped at TIMEOUT_MAX_S (four hours) so a container claiming a huge duration cannot
#: buy an unbounded run: the default chain and an x264 medium encode run near real time
#: on SD video, so on picture alone this only stops a hang. Under --audio, adeclip is
#: bounded with w=15:o=50 so even heavily saturated audio runs faster than real time
#: instead of stalling in adeclip's default 55 ms / 75% overlap window.
TIMEOUT_BASE_S, TIMEOUT_PER_SECOND, TIMEOUT_MAX_S = 120.0, 20.0, 14400.0
#: How far past one frame a cleaned clip's duration may stray from its source's: the
#: container's duration rounded to the millisecond, on either side.
ROUNDING_ALLOWANCE_S = 0.002
#: How far a cleaned audio stream's duration may stray from its source's under --audio:
#: AAC framing and the audio filter chain's flush shift length by tens of milliseconds.
AUDIO_DURATION_SLACK_S = 0.1
#: --audio's chain; every audio stream goes through it.
#: aresample=async=1:first_pts=0 leads so audio PTS gaps from VHS digitizers are padded
#: with silence instead of shrinking the stream and breaking A/V sync. afftdn tracks
#: elevated VHS noise floors (tn=1, nf=-30), dynaudnorm caps peak and max gain
#: (p=0.80, m=6, s=12) to avoid hiss pumping, and alimiter prevents AAC clipping.
AUDIO_CHAIN = (
    "aresample=async=1:first_pts=0,"
    "highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,"
    "dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled"
)
#: cut's audio bitrate, so a cleaned clip's audio is the size of its source's.
AUDIO_BITRATE = "192k"


@dataclass(frozen=True)
class CleanSettings:
    """One run's checked choices: each step's setting and the x264 encode.

    Constructed only from values in range, so the chain built from it holds no free
    text; UsageError otherwise, whatever built it. `audio` is a plain flag,
    choosing AUDIO_CHAIN or a copy, so it has no range to check.
    """

    deinterlace: str = DEFAULT_DEINTERLACE
    band_lines: int = DEFAULT_BAND_LINES
    chroma_shift: int = DEFAULT_CHROMA_SHIFT
    denoise: str = DEFAULT_DENOISE
    crf: int = cs_cut.DEFAULT_CRF
    preset: str = "medium"
    audio: bool = True
    audio_bitrate: str = AUDIO_BITRATE

    def __post_init__(self) -> None:
        """Refuse any value out of range or not one of the listed words."""
        _check_word("deinterlace", self.deinterlace, DEINTERLACE_MODES)
        _check_word("denoise", self.denoise, tuple(DENOISE_FILTERS))
        _check_word("preset", self.preset, cs_cut.X264_PRESETS)
        _check_int("band_lines", self.band_lines, 0, MAX_BAND_LINES)
        _check_int("chroma_shift", self.chroma_shift, 0, MAX_CHROMA_SHIFT)
        _check_int("crf", self.crf, cs_cut.CRF_MIN, cs_cut.CRF_MAX)
        try:
            cs_cut.bitrate(self.audio_bitrate)
        except ValueError as exc:
            raise UsageError(f"audio_bitrate: {exc}") from exc


@dataclass(frozen=True)
class Deinterlace:
    """One clip's deinterlace choice: whether bwdif runs, its field order, and why."""

    applied: bool
    parity: str | None
    reason: str


def _check_word(name: str, value: str, allowed: Sequence[str]) -> None:
    """UsageError unless `value` is one of `allowed`."""
    if value not in allowed:
        raise UsageError(f"{name} must be one of {', '.join(allowed)}, not {value!r}")


def _check_int(name: str, value: int, low: int, high: int) -> None:
    """UsageError unless `value` is a whole number from `low` to `high`."""
    if type(value) is not int or not low <= value <= high:
        raise UsageError(f"{name} must be a whole number from {low} to {high}")


# fuzz-target
def whole_number_option(low: int, high: int) -> Callable[[str], int]:
    """An argparse type: a whole number from `low` to `high`, else ArgumentTypeError."""

    def parse(text: str) -> int:
        """`text` as a whole number in range."""
        try:
            value = int(text)
        except ValueError:
            value = low - 1
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(
                f"must be a whole number from {low} to {high}, not {text!r}"
            )
        return value

    return parse


def field_order(counts: IdetCounts | None) -> str:
    """The field order bwdif is told: bottom first when idet read more of it, else top.

    The raw counts decide whatever idet's verdict, so a grainy clip read `undetermined`
    and forced with `--deinterlace on` still gets the order most of its frames showed.
    """
    if counts is not None and counts.bff > counts.tff:
        return BOTTOM_FIRST
    return TOP_FIRST


def field_order_source(counts: IdetCounts | None) -> str:
    """Where field_order's answer came from: idet's counts, or the top-first default."""
    if counts is None:
        return "by default: no idet reading"
    if counts.bff == counts.tff:
        return "by default: idet's counts tie"
    return "from idet's counts"


def clip_note(choice: Deinterlace, counts: IdetCounts | None) -> str:
    """What a cleaned clip's line says of its deinterlace: the field order, or why not."""
    if choice.applied:
        return f"bwdif {choice.parity}, {field_order_source(counts)}"
    return f"not deinterlaced: {choice.reason}"


def choose_deinterlace(mode: str, counts: IdetCounts | None) -> Deinterlace:
    """Whether one clip is deinterlaced: `mode`'s answer, or idet's for `auto`.

    The field order comes from idet's reading either way, because a clip cut and
    re-encoded carries no field order of its own for bwdif to read.
    """
    verdict = idet_verdict(counts)
    if mode == "off":
        return Deinterlace(False, None, "--deinterlace off")
    if mode == "on":
        return Deinterlace(True, field_order(counts), "--deinterlace on")
    if verdict == "interlaced":
        return Deinterlace(True, field_order(counts), "idet read it interlaced")
    return Deinterlace(False, None, f"idet read it {verdict}")


def filter_chain(
    settings: CleanSettings, deinterlace: Deinterlace, *, fps: float | None = None
) -> str:
    """The one linear chain cleaning a clip, in the fixed order; `null` when all are off.

    When `deinterlace.applied` and `fps` is a positive finite rate, `fps=<rate>` follows
    `bwdif` so a dropped-frame VFR tail cannot stretch the last frame's duration.
    """
    steps: list[str] = []
    if deinterlace.applied:
        steps.append(BWDIF.format(parity=deinterlace.parity))
        if fps is not None and math.isfinite(fps) and fps > 0:
            frac = Fraction(fps).limit_denominator(1001)
            if frac > 0:
                steps.append(f"fps={frac}")
    if settings.band_lines:
        n = settings.band_lines
        steps.append(f"drawbox=x=0:y=ih-{n}:w=iw:h={n}:color=black:t=fill")
    if settings.chroma_shift:
        n = settings.chroma_shift
        steps.append(f"chromashift=cbh=-{n}:crh=-{n}")
    denoiser = DENOISE_FILTERS[settings.denoise]
    if denoiser is not None:
        steps.append(denoiser)
    return ",".join(steps) or NULL_FILTER


def run_timeout(seconds: float) -> float:
    """The bound on one ffmpeg pass over a clip `seconds` long, capped at TIMEOUT_MAX_S."""
    return min(TIMEOUT_MAX_S, TIMEOUT_BASE_S + TIMEOUT_PER_SECOND * max(0.0, seconds))


def idet_argv(ffmpeg: str, clip: Path) -> list[str]:
    """The interlace measure over the clip's main video stream, read as mp4."""
    return [
        ffmpeg, "-hide_banner", "-nostats", "-nostdin",
        *cs_probe.input_args(clip, demuxer=CLIP_DEMUXER), "-i", cs_proc.ffmpeg_file(clip),
        "-map", "0:v:0", "-an", "-vf", "idet", "-f", "null", "-",
    ]  # fmt: skip


def encode_argv(
    ffmpeg: str, clip: Path, chain: str, settings: CleanSettings, part: Path
) -> list[str]:
    """The call cleaning `clip` into a part: video re-encoded, audio copied or filtered.

    The first video stream goes through `chain` and is encoded as cut encodes a clip.
    Every audio stream comes through: copied unchanged, or with `settings.audio` each
    filtered through AUDIO_CHAIN into AAC (`_audio_args`); the trailing `?` lets a clip
    with no audio clean too. The clip is read as CLIP_DEMUXER. `-y` lets ffmpeg write
    into the part, which clean created exclusively, so it never writes over a file clean
    did not make.
    """
    return [
        ffmpeg, "-v", "error", "-nostdin", "-y",
        *cs_probe.input_args(clip, demuxer=CLIP_DEMUXER), "-i", cs_proc.ffmpeg_file(clip),
        "-map", "0:v:0", "-map", "0:a?", "-vf", chain,
        "-c:v", "libx264", "-crf", str(settings.crf), "-preset", settings.preset,
        "-pix_fmt", "yuv420p", *_audio_args(settings), "-movflags", "+faststart",
        cs_proc.ffmpeg_file(part),
    ]  # fmt: skip


def _audio_args(settings: CleanSettings) -> list[str]:
    """Copy every audio stream, or filter each through AUDIO_CHAIN into AAC."""
    if not settings.audio:
        return ["-c:a", "copy"]
    return ["-af", AUDIO_CHAIN, "-c:a", "aac", "-b:a", settings.audio_bitrate]


def _check_audio_durations(source: ProbeFacts, cleaned: ProbeFacts) -> None:
    """ProcessError unless every audio stream kept its source's duration within slack."""
    if len(cleaned.audio_durations) != len(source.audio_durations):
        raise ProcessError(
            f"the cleaned clip has {len(cleaned.audio_durations)} audio stream(s), "
            f"not the source's {len(source.audio_durations)}"
        )
    for index, (want_raw, got_raw) in enumerate(
        zip(source.audio_durations, cleaned.audio_durations, strict=True)
    ):
        want = source.duration if want_raw is None else want_raw
        got = cleaned.duration if got_raw is None else got_raw
        if not (abs(got - want) <= AUDIO_DURATION_SLACK_S):
            raise ProcessError(
                f"cleaned audio stream {index} lasts {got:.3f} s, "
                f"not the source's {want:.3f} s"
            )


def check_cleaned(
    source: ProbeFacts, cleaned: ProbeFacts, *, audio: bool = False
) -> None:
    """ProcessError unless the cleaned clip has its source's size, sound, and length.

    The length must lie within one frame, plus ROUNDING_ALLOWANCE_S, of the source's.
    With `audio`, every audio stream must also keep its length within
    AUDIO_DURATION_SLACK_S of its source stream's.
    """
    size, want = (cleaned.width, cleaned.height), (source.width, source.height)
    if size != want:
        raise ProcessError(
            f"the cleaned clip is {size[0]}x{size[1]}, not {want[0]}x{want[1]}"
        )
    if source.has_audio and not cleaned.has_audio:
        raise ProcessError("the cleaned clip has no audio, but its source does")
    if not (
        abs(cleaned.duration - source.duration)
        <= 1.0 / source.fps + ROUNDING_ALLOWANCE_S
    ):
        raise ProcessError(
            f"the cleaned clip lasts {cleaned.duration:.3f} s, not the source's "
            f"{source.duration:.3f} s"
        )
    if audio and source.has_audio:
        _check_audio_durations(source, cleaned)


def check_rate(source: ProbeFacts) -> None:
    """InputError unless the clip's probed frame rate is a positive number.

    check_cleaned allows its result a frame's length, so a rate of 0/1, which ffprobe
    can report, must fail the clip here rather than divide by zero.
    """
    if not source.fps > 0:
        raise InputError(f"the clip's frame rate of {source.fps:g} is not positive")


def check_band_fits(settings: CleanSettings, source: ProbeFacts) -> None:
    """UsageError when the band to mask is as tall as the clip's whole picture."""
    if settings.band_lines >= source.height:
        raise UsageError(
            f"--band-lines {settings.band_lines} is not below the clip's height "
            f"of {source.height}"
        )


def part_name(name: str) -> str:
    """The name a clip is encoded under before it is confirmed and published."""
    return cs_cut.part_path(Path(name)).name


def skip_reason(path: Path) -> str | None:
    """Why the folder entry `path` is not a clip to clean, or None when it is one.

    A hidden name (a volume's `._` sidecar files among them) and a part file a failed
    cut kept are not clips; nor is anything but a file ending in CLIP_SUFFIX.
    """
    if path.name.startswith("."):
        return "a hidden file"
    if not path.is_file():
        return "not a file"
    if path.name.endswith(cs_cut.PART_SUFFIX):
        return "a part file left by an unfinished encode"
    if path.suffix.lower() != CLIP_SUFFIX:
        return f"not a {CLIP_SUFFIX} clip"
    return None
