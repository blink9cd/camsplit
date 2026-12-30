"""A clip's transcript, made on this machine by whisper.cpp's `whisper-cli`.

ffmpeg extracts the clip's audio as 16 kHz mono WAV into a scratch folder the caller
owns, and `whisper-cli` writes its text beside it, with voice activity detection so
silence and tape hiss are skipped rather than hallucinated into words. camsplit never
downloads a model: both files must already exist, named on the command line or linked
into `models_folder()`, and `check_models` says so before any work starts.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Sequence
from pathlib import Path

import platformdirs

import cs_compare
import cs_names
import cs_probe
import cs_proc
from cs_categorize_types import Transcript
from cs_errors import MissingToolError, ProcessError

#: The Whisper model file camsplit looks for in models_folder() by default.
MODEL_NAME = "ggml-large-v3-turbo.bin"
#: The voice activity detection model file it looks for there by default.
VAD_MODEL_NAME = "ggml-silero-v6.2.0.bin"

# Whisper's speed varies widely with the model, the hardware, and whether a GPU is used:
# a fixed allowance covers loading a large model, and ten seconds per second of clip is
# far slower than any working run, so the bound only stops a hang, never a slow machine.
WHISPER_TIMEOUT_BASE_S = 300.0
WHISPER_TIMEOUT_PER_SECOND = 10.0
# Extracting audio decodes no video and runs many times faster than real time, so one
# second per second of clip on top of a startup allowance only stops a hang.
EXTRACT_TIMEOUT_BASE_S = 60.0
EXTRACT_TIMEOUT_PER_SECOND = 1.0
# The memory each program's process tree may use: far over what it needs, so only a
# runaway trips it. Measured on ffmpeg 9 and whisper.cpp with ggml-large-v3-turbo, plainly
# and under guard malloc (which stress campaigns run them under, at a page or more per
# allocation): the extract of a 60 s 720x480 clip peaked at 20 MiB plainly and 24 MiB
# guarded, and whisper-cli at 1.9 GiB plainly on 15 s of speech, 2.0 GiB on 5 minutes, and
# 3.6 GiB guarded. Whisper's room also covers a larger model named with --whisper-model.
EXTRACT_MEMORY_LIMIT = 1 << 30
WHISPER_MEMORY_LIMIT = 8 << 30

#: What ffmpeg prints when the clip has no audio stream for -vn to leave behind.
NO_STREAM_MESSAGE = "does not contain any stream"
#: The detail of a clip that has no audio stream at all.
NO_AUDIO_DETAIL = "no audio"
# The rate and format whisper.cpp reads: 16 kHz, mono, signed 16-bit PCM.
SAMPLE_RATE = "16000"
WAV_NAME = "audio.wav"
# whisper-cli's -of takes a prefix and appends ".txt" itself under -otxt.
TEXT_PREFIX = "text"
TEXT_SUFFIX = ".txt"
#: Why no transcript is made when whisper-cli is not found.
NO_WHISPER = (
    "Whisper is not installed: whisper-cli was not found on PATH or standard install"
    " folders"
)
#: Why none is made when a model file is missing: the kind of model and its file name,
#: with GUI remediation wording. It names no folder, since it is written into every clip's
#: text record.
NO_MODEL = (
    "no {kind}: {name} was not found; run Setup models in Camsplit, choose the "
    "model file in Settings (Models), or pass --whisper-model / --vad-model "
    "(see categorize --help)"
)


def models_folder() -> Path:
    """The folder camsplit looks in for both model files when no option names them."""
    return Path(platformdirs.user_data_dir("camsplit")) / "models"


def _missing(path: Path, label: str) -> MissingToolError:
    """The error for one missing model file, naming Settings and CLI options."""
    return MissingToolError(
        f"the {label} file {path} was not found; run Setup models in Camsplit, "
        "choose an existing file in Settings (Models), or pass --whisper-model / "
        "--vad-model (see categorize --help)"
    )


def check_models(model: Path, vad_model: Path) -> None:
    """Raise MissingToolError unless both model files exist, naming the first missing."""
    if not model.is_file():
        raise _missing(model, "Whisper model")
    if not vad_model.is_file():
        raise _missing(vad_model, "voice-activity model")


def missing_model(model: Path, vad_model: Path) -> str | None:
    """Why no transcript can be made for want of a model file, or None when both exist.

    The Whisper model is checked first, as check_models checks it. The reason names the
    file, never a folder, so a text record that carries it can be shared.
    """
    for path, kind in (
        (model, "Whisper model"),
        (vad_model, "voice activity model"),
    ):
        if not path.is_file():
            return NO_MODEL.format(kind=kind, name=path.name)
    return None


def whisper_timeout(duration: float) -> float:
    """Seconds `whisper-cli` is allowed for a clip `duration` seconds long."""
    return cs_proc.cap_timeout(
        WHISPER_TIMEOUT_BASE_S + duration * WHISPER_TIMEOUT_PER_SECOND
    )


def tidy(text: str) -> str:
    """`text` on one line: lines joined, runs of whitespace collapsed, ends stripped."""
    return " ".join(text.split())


def extract_argv(ffmpeg: str, clip: Path, wav: Path) -> list[str]:
    """The ffmpeg command writing `clip`'s audio to `wav` as Whisper's input format.

    `wav` is in the clip's scratch folder, which is fresh and empty for each clip, so
    `-n` refuses a file already there rather than writing over one that is not ours.
    The clip is read as cs_probe.CLIP_DEMUXER whatever it holds, under the demuxer
    whitelist (cs_probe.input_args), so a clip that is really an ffconcat script fails
    rather than pulling in a file never listed.
    """
    return [
        ffmpeg,
        "-v",
        "error",
        "-n",
        *cs_probe.input_args(clip, demuxer=cs_probe.CLIP_DEMUXER),
        "-i",
        cs_proc.ffmpeg_file(clip),
        "-vn",
        "-ac",
        "1",
        "-ar",
        SAMPLE_RATE,
        "-c:a",
        "pcm_s16le",
        cs_proc.ffmpeg_file(wav),
    ]


def _failed(
    message: str, *, programs: Sequence[str], folders: Sequence[Path]
) -> Transcript:
    """A failed transcript, its `message` naming programs and files but no folder.

    The reason ships in the clip's text record, so each program's path is cut to its
    name, and the folder each path of `folders` sits in, the temporary folder, and the
    home folder are all cut out.
    """
    held = [Path(os.path.abspath(path)).parent for path in folders]
    reason = cs_compare.failure_reason(
        message, programs, (*held, *cs_names.machine_folders())
    )
    return Transcript("", "failed", reason)


def _cli_path(path: Path) -> str:
    """Format *path* so a leading `-` is never parsed as a CLI option."""
    text = str(path)
    return f"./{text}" if text.startswith("-") else text


#: Whisper cross-window context limit (0 disables context carry-over to stop loops).
WHISPER_MAX_CONTEXT = "0"
#: Whisper entropy threshold for suppressing repetitive hallucination loops.
WHISPER_ENTROPY_THRESHOLD = "2.4"


def whisper_argv(
    whisper: str, model: Path, vad_model: Path, language: str, prefix: Path, wav: Path
) -> list[str]:
    """The whisper-cli command writing `wav`'s text, untimed, to `prefix` plus .txt."""
    return [
        whisper,
        "-m",
        _cli_path(model),
        "--vad",
        "--vad-model",
        _cli_path(vad_model),
        "-l",
        language,
        "-mc",
        WHISPER_MAX_CONTEXT,
        "-et",
        WHISPER_ENTROPY_THRESHOLD,
        "-nt",
        "-otxt",
        "-of",
        _cli_path(prefix),
        "-f",
        _cli_path(wav),
    ]


def transcribe(
    clip: Path,
    *,
    duration: float,
    ffmpeg: str,
    whisper: str,
    model: Path,
    vad_model: Path,
    language: str,
    scratch: Path,
) -> Transcript:
    """`clip`'s transcript, its audio and text written under the existing `scratch`.

    A clip without an audio stream, or whose speech Whisper finds none of, is
    `no-speech`; a program that fails or times out makes it `failed` with the message.
    """
    wav, prefix = scratch / WAV_NAME, scratch / TEXT_PREFIX
    extract_timeout = cs_proc.cap_timeout(
        EXTRACT_TIMEOUT_BASE_S + duration * EXTRACT_TIMEOUT_PER_SECOND
    )
    failed = functools.partial(
        _failed, programs=(ffmpeg, whisper), folders=(clip, wav, model, vad_model)
    )
    try:
        argv = extract_argv(ffmpeg, clip, wav)
        cs_proc.run_bounded(argv, extract_timeout, memory_limit=EXTRACT_MEMORY_LIMIT)
    except ProcessError as exc:
        if NO_STREAM_MESSAGE in str(exc):
            return Transcript("", "no-speech", NO_AUDIO_DETAIL)
        return failed(str(exc))
    argv = whisper_argv(whisper, model, vad_model, language, prefix, wav)
    try:
        cs_proc.run_bounded(
            argv, whisper_timeout(duration), memory_limit=WHISPER_MEMORY_LIMIT
        )
    except ProcessError as exc:
        return failed(str(exc))
    written = Path(f"{prefix}{TEXT_SUFFIX}")
    if not written.is_file():
        return failed(f"{whisper} exited 0 but wrote no text file")
    # A byte that is not UTF-8 is replaced rather than failing the whole transcript.
    text = tidy(written.read_text(encoding="utf-8", errors="replace"))
    return Transcript(text, "made" if text else "no-speech")
