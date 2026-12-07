"""compare --audio's pure half: the audio excerpt, its probes, its checks, and argv.

`compare --audio` renders the audio of a clip's excerpt unfiltered and after each audio
variant, as WAV files a page plays one beside the other, so the filters a later cleanup
applies can be chosen by ear. Everything here is pure: the clip's audio streams read from
ffprobe, the excerpt worked out from them, every ffmpeg and ffprobe argv built, a
rendered file's length read and checked against the original's, and volumedetect's
levels read. Nothing here runs a program or touches a file. An excerpt may carry a
baseline, which the original and every variant start from, as cs_compare's picture run
does.

The stream probe asks for each audio stream's index as well as its rate and channels,
because ffprobe prints every stream of an MPEG transport stream (`.ts`, `.mts`, as
camcorders often write) a second time under its program: counting lines would count one
stream twice, so the streams are counted by distinct index instead.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import cs_probe
import cs_proc
from cs_compare_variants import Variant, after_baseline
from cs_errors import ProcessError, UsageError
from cs_types import ProbeFacts

#: The folder inside the compare folder that holds the rendered audio, and its files' suffix.
AUDIO_DIR, AUDIO_SUFFIX = "audio", ".wav"
#: 16-bit PCM, so what is heard is the filter and not a codec.
AUDIO_CODEC = "pcm_s16le"
#: The format the WAVs are written as, and read back as: compare's own files, never a clip.
WAV_DEMUXER = "wav"
#: How far, in seconds, a variant's length may sit from the original's.
DURATION_TOLERANCE_S = 0.1
#: What a probed stream may claim; anything outside either range is unreadable.
MIN_SAMPLE_RATE, MAX_SAMPLE_RATE = 1, 768000
MIN_CHANNELS, MAX_CHANNELS = 1, 64
#: The most one audio run may write. Every file is at the clip's own rate and channels,
#: which a crafted clip can set to the probe's bounds, so the run is sized first.
MAX_AUDIO_BYTES = 2 * 1024**3
#: What each WAV's `-fs` cap adds to its samples, so a file of the excerpt's own length
#: never reaches it: the WAV header (78 bytes on ffmpeg 9.0.2), `-t`'s rounding to the
#: millisecond, and a filter that adds a little sound. Half a MiB was chosen as well
#: above those. ffmpeg checks `-fs` between packets, so a part may run past the cap by
#: up to one packet, which can be as large as the excerpt; check_original_size and
#: check_filtered_size refuse any part that reached the cap, so none is kept.
WAV_MARGIN_BYTES = 512 * 1024
# Bytes in one sample of one channel of pcm_s16le, and in a megabyte as a message says it.
_SAMPLE_BYTES, _MB = 2, 1_000_000
# The decimal places ffprobe prints a length to. Two lengths are compared at that
# resolution, so one exactly the tolerance away is not pushed outside it by the
# binary fractions the two decimals were read into.
_DURATION_DECIMALS = 6
# One audio stream as audio_probe_argv's csv prints it: its index, its rate, then its
# channels. The digit caps keep a hostile line from building a huge integer; each is
# above anything its bound or a real clip's stream count allows.
_PROBE_LINE = re.compile(r"([0-9]{1,9}),([0-9]{1,7}),([0-9]{1,3})")
# The start of every line volumedetect logs, and the two values read from them.
_LEVEL_LINE = r"^\[Parsed_volumedetect_[^\n]*?\b{key}: (\S+) dB"
_MEAN_LINE = re.compile(_LEVEL_LINE.format(key="mean_volume"), re.MULTILINE)
_MAX_LINE = re.compile(_LEVEL_LINE.format(key="max_volume"), re.MULTILINE)


@dataclass(frozen=True)
class AudioFacts:
    """The clip's first audio stream, and how many audio streams the clip has."""

    sample_rate: int
    channels: int
    streams: int


@dataclass(frozen=True)
class AudioExcerpt:
    """The stretch of the clip's audio compared: its start, length, rate, and channels.

    The rate and channels are the clip's own, which every file rendered is written at.
    With a `baseline`, the original and every variant start from it.
    """

    start: float
    seconds: float
    sample_rate: int
    channels: int
    baseline: str | None = None


@dataclass(frozen=True)
class Levels:
    """What volumedetect measured over one rendered file: its mean and its peak, in dB."""

    mean_db: float
    peak_db: float


@dataclass(frozen=True)
class AudioResult:
    """How one variant went: its failure reason (None when it passed), speed, and file.

    `audio` is a path relative to the compare folder. When `ok`, `filter_seconds`,
    `realtime`, and `audio` are all set, which the page relies on; a failed variant has
    no speed. `levels` is None whenever volumedetect reported none.
    """

    variant: Variant
    reason: str | None
    filter_seconds: float | None
    realtime: float | None
    audio: str | None
    levels: Levels | None

    @property
    def ok(self) -> bool:
        """Whether the variant rendered."""
        return self.reason is None


@dataclass(frozen=True)
class AudioRun:
    """Everything an audio run reports: the excerpt, the original, and every variant."""

    tool_version: str
    clip: str
    excerpt: AudioExcerpt
    streams: int
    original_audio: str
    original_seconds: float
    original_levels: Levels | None
    results: tuple[AudioResult, ...]


def audio_probe_argv(ffprobe: str, clip: Path) -> list[str]:
    """The ffprobe call printing an `index,rate,channels` line per audio stream of `clip`.

    The index is asked for because a transport stream prints each stream again under its
    program; the repeat carries the same index, so parse_audio_probe counts it once. The
    clip is opened through cs_probe.input_args, as every pass opens it (_input_args).
    """
    return [
        ffprobe, "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=index,sample_rate,channels",
        "-of", "csv=p=0", *cs_probe.input_args(clip), cs_proc.ffmpeg_file(clip),
    ]  # fmt: skip


def _lines(text: str) -> list[str]:
    """The lines of `text` that hold anything, each without its surrounding blanks."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _probe_fields(line: str) -> tuple[int, int, int] | None:
    """`line`'s index, rate, and channels, or None when it is not three whole numbers."""
    found = _PROBE_LINE.fullmatch(line)
    if found is None:
        return None
    index, rate, channels = (int(g) for g in found.groups())
    return index, rate, channels


def _first_stream_facts(line: str) -> tuple[int, int, int]:
    """The first line's index, rate, and channels; ProcessError unless all are in bounds."""
    fields = _probe_fields(line)
    if fields is None or not (
        MIN_SAMPLE_RATE <= fields[1] <= MAX_SAMPLE_RATE
        and MIN_CHANNELS <= fields[2] <= MAX_CHANNELS
    ):
        raise ProcessError(
            f"ffprobe gave no sample rate and channel count for the audio: {line!r}"
        )
    return fields


# fuzz-target
def parse_audio_probe(stdout: str) -> AudioFacts | None:
    """audio_probe_argv's output: the first stream's facts, or None with no audio stream.

    Every line that holds anything is an `index,rate,channels` stream, and `streams` is
    the count of distinct indexes, since a transport stream repeats each stream under its
    program. Only the first line's rate and channels are read, as it is the stream every
    pass maps. ProcessError when that line is not three whole numbers with the rate and
    channels inside their bounds, and when any later line is not three whole numbers:
    ffprobe's own output is never half valid, so a malformed line means it is not
    ffprobe's. A later line's rate and channels are never used, so they are not bounded.
    """
    lines = _lines(stdout)
    if not lines:
        return None
    index, rate, channels = _first_stream_facts(lines[0])
    indexes = {index}
    for line in lines[1:]:
        fields = _probe_fields(line)
        if fields is None:
            raise ProcessError(f"ffprobe gave an unreadable audio stream: {line!r}")
        indexes.add(fields[0])
    return AudioFacts(rate, channels, len(indexes))


def audio_excerpt_of(
    facts: ProbeFacts,
    audio: AudioFacts,
    start: float,
    seconds: float,
    baseline: str | None,
) -> AudioExcerpt:
    """The audio excerpt `seconds` long from `start`, clamped to the clip's end.

    UsageError when `start` is at or past the end.
    """
    if start >= facts.duration:
        raise UsageError(
            f"--start {start:g} is at or past the clip's end ({facts.duration:.3f} s)"
        )
    length = min(seconds, facts.duration - start)
    return AudioExcerpt(start, length, audio.sample_rate, audio.channels, baseline)


def _input_args(clip: Path, ex: AudioExcerpt) -> list[str]:
    """The excerpt as ffmpeg's input: an input-side seek and length, then the clip.

    The clip is opened through cs_probe.input_args, as a picture run opens it
    (cs_compare.input_args): only as a whitelisted container, and as MP4 when `.mp4`.
    """
    return [
        "-ss", f"{ex.start:.3f}", "-t", f"{ex.seconds:.3f}",
        *cs_probe.input_args(clip), "-i", cs_proc.ffmpeg_file(clip),
    ]  # fmt: skip


def _first_stream(ffmpeg: str, clip: Path, ex: AudioExcerpt, *flags: str) -> list[str]:
    """The start of every pass: the excerpt's first audio stream, and no other stream."""
    return [
        ffmpeg, "-v", "error", "-nostdin", *flags, *_input_args(clip, ex),
        "-vn", "-sn", "-dn", "-map", "0:a:0",
    ]  # fmt: skip


def _wav_output(ex: AudioExcerpt, part: Path) -> list[str]:
    """The WAV output into `part`, at the clip's own rate and channels, its size capped.

    `-fs` caps the write itself, as the input-side `-t` cuts by timestamp and a clip's
    may claim far less sound than its packets decode to.
    """
    # Pinned because a filter may change either: loudnorm writes 192 kHz, and the two
    # players would then differ in more than the filter.
    return [
        "-ar", str(ex.sample_rate), "-ac", str(ex.channels), "-c:a", AUDIO_CODEC,
        "-fs", str(wav_cap(ex)), "-f", WAV_DEMUXER,
        cs_proc.ffmpeg_file(part),
    ]  # fmt: skip


def original_audio_argv(
    ffmpeg: str, clip: Path, ex: AudioExcerpt, part: Path
) -> list[str]:
    """The call writing the excerpt's audio, unfiltered but by its baseline, into `part`.

    `-y` lets ffmpeg write into that part; compare made it exclusively, so it never
    writes over a file compare did not make.
    """
    chain = [] if ex.baseline is None else ["-af", ex.baseline]
    return [*_first_stream(ffmpeg, clip, ex, "-y"), *chain, *_wav_output(ex, part)]


def audio_timing_argv(
    ffmpeg: str, clip: Path, ex: AudioExcerpt, variant: Variant
) -> list[str]:
    """The timing pass: baseline (if any) then filter, into nothing, so no file is timed.

    No `-y`: it writes no file.
    """
    return [
        *_first_stream(ffmpeg, clip, ex),
        "-af", after_baseline(ex.baseline, variant.filter), "-f", "null", "-",
    ]  # fmt: skip


def audio_render_argv(
    ffmpeg: str, clip: Path, ex: AudioExcerpt, variant: Variant, part: Path
) -> list[str]:
    """The call writing the excerpt's audio after `variant`'s filter into `part`.

    `-y` as in original_audio_argv: the part is one compare made for this call.
    """
    return [
        *_first_stream(ffmpeg, clip, ex, "-y"),
        "-af", after_baseline(ex.baseline, variant.filter), *_wav_output(ex, part),
    ]  # fmt: skip


def duration_probe_argv(ffprobe: str, audio: Path) -> list[str]:
    """The ffprobe call printing the length, in seconds, of `audio`'s first stream.

    `audio` is a WAV compare itself wrote, never the user's clip, so it is opened with no
    whitelist: wav is not a container a tape comes in, and nothing else names it. It is
    still read as `-f wav`, so not even that file is read as whatever its content says.
    """
    return [
        ffprobe, "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=duration", "-of", "csv=p=0",
        "-f", WAV_DEMUXER, cs_proc.ffmpeg_file(audio),
    ]  # fmt: skip


def _finite(text: str) -> float | None:
    """`text` as a finite float, or None when it is not one."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


# fuzz-target
def parse_duration(stdout: str) -> float | None:
    """duration_probe_argv's output: a finite length of at least 0, or None.

    Only the first line that holds anything is read. None when there is no such line,
    or it is `N/A`, not a number, not finite, or negative.
    """
    lines = _lines(stdout)
    value = _finite(lines[0]) if lines else None
    return None if value is None or value < 0 else value


def original_seconds(duration: float | None, ex: AudioExcerpt) -> float:
    """The original's probed length; UsageError when it holds no audio or too much.

    The probed clip length is the container's, which the picture can stretch past the
    audio's end, so an excerpt inside the clip can still decode to no sample. An original
    longer than the excerpt, by more than DURATION_TOLERANCE_S, means the clip's audio
    timestamps claim less sound than its packets decode to, since the input-side `-t`
    cuts by timestamp. An original `-fs` cut is refused before this, by
    check_original_size, as at a high byte rate the cap can sit within the tolerance
    of the excerpt's length.
    """
    if duration is None or not duration > 0:
        raise UsageError(f"the excerpt from --start {ex.start:g} holds no audio")
    if round(duration - ex.seconds, _DURATION_DECIMALS) > DURATION_TOLERANCE_S:
        raise UsageError(
            f"the excerpt from --start {ex.start:g} decoded to {duration:.3f} s of "
            f"audio, past its {ex.seconds:.3f} s: the clip's audio timestamps do not "
            "match its decoded length, so the excerpt cannot be cut safely"
        )
    return duration


def wav_bytes(ex: AudioExcerpt) -> int:
    """The bytes of samples in one WAV over `ex`: 16-bit PCM at its rate and channels.

    The header is left out, as it is a rounding error beside the samples; a part sample
    rounds up.
    """
    return math.ceil(ex.sample_rate * ex.channels * _SAMPLE_BYTES * ex.seconds)


def wav_cap(ex: AudioExcerpt) -> int:
    """The `-fs` value each WAV over `ex` is written with: its samples and the margin."""
    return wav_bytes(ex) + WAV_MARGIN_BYTES


def check_original_size(size: int, fs_bytes: int, ex: AudioExcerpt) -> None:
    """UsageError when the original's `size` reached its `-fs` value, `fs_bytes`.

    A file that reached the cap was cut by ffmpeg, or decoded past its cap, so the
    excerpt decoded to more sound than it can hold, whatever the file's length reads.
    """
    if size < fs_bytes:
        return
    raise UsageError(
        f"the excerpt from --start {ex.start:g} decoded past what its {ex.seconds:.3f} s "
        f"can hold: the original audio reached its size cap of {fs_bytes} bytes, as the "
        "clip's audio timestamps do not match its decoded length, so the excerpt cannot "
        "be cut safely"
    )


def check_filtered_size(size: int, fs_bytes: int) -> None:
    """ProcessError when a filtered file's `size` reached its `-fs` value, `fs_bytes`.

    The threshold is the cap itself, so a filter that adds a little sound fails only
    when ffmpeg actually cut its file.
    """
    if size >= fs_bytes:
        raise ProcessError(
            f"the filtered audio reached the size cap of {fs_bytes} bytes: ffmpeg cut "
            "it short"
        )


def audio_bytes(ex: AudioExcerpt, variants: int) -> int:
    """The bytes a run of `variants` writes over `ex`: the original's WAV and each variant's."""
    return wav_bytes(ex) * (variants + 1)


def check_audio_bytes(ex: AudioExcerpt, variants: int) -> None:
    """UsageError when a run of `variants` over `ex` would write past MAX_AUDIO_BYTES."""
    estimate = audio_bytes(ex, variants)
    if estimate <= MAX_AUDIO_BYTES:
        return
    unit = "channel" if ex.channels == 1 else "channels"
    raise UsageError(
        f"compare --audio would write about {estimate / _MB:.0f} MB, past its cap of "
        f"{MAX_AUDIO_BYTES / _MB:.0f} MB: {variants + 1} WAV files of {ex.seconds:g} s "
        f"at the clip's {ex.sample_rate} Hz, {ex.channels} {unit}; a shorter --seconds "
        "or fewer --variants shrinks it"
    )


def check_duration(duration: float | None, original: float) -> None:
    """ProcessError unless a filtered file is as long as the original, within tolerance.

    A filter that changes the tempo, or trims or pads, leaves the two players out of
    step. A length exactly DURATION_TOLERANCE_S away passes.
    """
    if duration is None:
        raise ProcessError("ffprobe gave no length for the filtered audio")
    apart = round(abs(duration - original), _DURATION_DECIMALS)
    # Written as a refusal of everything not inside, so a length that is no number fails.
    if not apart <= DURATION_TOLERANCE_S:
        raise ProcessError(
            f"the filter changed the audio's length: {duration:.3f} s where the "
            f"original is {original:.3f} s"
        )


def levels_argv(ffmpeg: str, audio: Path) -> list[str]:
    """The level measure: volumedetect over `audio`, its summary logged at info level.

    `audio` is compare's own WAV, opened unwhitelisted but as `-f wav`, as
    duration_probe_argv says.
    """
    return [
        ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-f", WAV_DEMUXER,
        "-i", cs_proc.ffmpeg_file(audio), "-af", "volumedetect", "-f", "null", "-",
    ]  # fmt: skip


def _last_level(line: re.Pattern[str], stderr: str) -> float | None:
    """The value on the last line of `stderr` matching `line`, or None if not finite."""
    found = line.findall(stderr)
    return _finite(found[-1]) if found else None


# fuzz-target
def parse_levels(stderr: str) -> Levels | None:
    """The mean and peak volumedetect logged in ffmpeg's `stderr`, or None.

    Only lines that start as volumedetect's own do are read, and of those the last
    mean and the last peak: ffmpeg configures the graph twice and the first, unused
    instance reports none, and a file name echoed earlier in the log can hold a line
    of its own. None when either is missing or is not a finite number. Digital silence
    measures a floor this module reads as a level (-91.0 dB for 16-bit PCM on the
    ffmpeg this was written against), but another build may print `-inf` for it, which
    is refused.
    """
    mean = _last_level(_MEAN_LINE, stderr)
    peak = _last_level(_MAX_LINE, stderr)
    return None if mean is None or peak is None else Levels(mean, peak)


def audio_name(name: str) -> str:
    """The file name of the audio rendered for the variant `name`."""
    return f"{name}{AUDIO_SUFFIX}"
