"""The audio signal: each 0.1 s window's loudness and spectral flatness, from ffmpeg.

Tape hiss between recordings is broadband noise, so its power spectrum is flat
(flatness near 1); a recording's sound is tonal or structured (flatness near 0); a
silent window is neither, and reads as the loudness floor with flatness 0. The stream
is decoded by one ffmpeg call to 8 kHz mono 16-bit PCM, which keeps the windows small,
the tape opened through cs_probe.input_args, so only as a container camsplit accepts.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import numpy.typing as npt

import cs_probe
import cs_proc
from cs_types import AudioSample

#: The decode rate, in samples per second.
AUDIO_RATE = 8000
#: The length of one window, in seconds.
WINDOW_S = 0.1
#: Samples in one window, and the bytes of one s16le window.
WINDOW_SAMPLES = round(AUDIO_RATE * WINDOW_S)
BYTES_PER_SAMPLE = 2
FRAME_BYTES = WINDOW_SAMPLES * BYTES_PER_SAMPLE
#: The loudness reported for a silent window, and the floor under every reading.
SILENCE_DB = -120.0
#: int16 full scale, the 0 dB reference.
FULL_SCALE = 32768.0
#: Added to every power bin, so the geometric mean's log never sees zero.
EPS = 1e-12
#: The decode's timeout: at least this, or twice the tape's length when that is longer.
MIN_TIMEOUT_S = 120.0
TIMEOUT_PER_TAPE_SECOND = 2.0


# fuzz-target
def samples_of(pcm: npt.NDArray[np.int16], start_t: float) -> AudioSample:
    """Measure one int16 mono window that starts at `start_t` seconds.

    rms_db is 20 log10(rms / 32768), floored at SILENCE_DB. Flatness is the power
    spectrum's geometric mean over its arithmetic mean, and 0.0 for an all-zero window.
    """
    if pcm.ndim != 1:
        raise ValueError(f"an audio window must be mono (1-D), not shape {pcm.shape}")
    if pcm.size == 0:
        raise ValueError("an audio window must not be empty")
    signal = pcm.astype(np.float64)
    rms = float(np.sqrt(np.mean(signal**2)))
    if rms == 0.0:
        return AudioSample(t=start_t, rms_db=SILENCE_DB, flatness=0.0)
    rms_db = max(SILENCE_DB, 20.0 * float(np.log10(rms / FULL_SCALE)))
    return AudioSample(t=start_t, rms_db=rms_db, flatness=_flatness(signal))


def _flatness(signal: npt.NDArray[np.float64]) -> float:
    """The power spectrum's geometric mean over its arithmetic mean, in [0, 1]."""
    power = np.abs(np.fft.rfft(signal)) ** 2 + EPS
    geometric = float(np.exp(np.mean(np.log(power))))
    # The AM-GM inequality bounds the ratio by 1; min() trims float rounding above it.
    return min(1.0, geometric / float(np.mean(power)))


def audio_argv(ffmpeg: str, path: Path) -> list[str]:
    """The ffmpeg argv that decodes `path`'s sound to raw mono AUDIO_RATE samples."""
    return [
        ffmpeg, "-v", "error",
        *cs_probe.input_args(path), "-i", cs_proc.ffmpeg_file(path), "-vn",
        "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "s16le", "pipe:1",
    ]  # fmt: skip


def stream_audio(
    path: Path, duration: float, has_audio: bool
) -> tuple[AudioSample, ...]:
    """Every full WINDOW_S window of `path`'s audio, in order; () when it has no audio.

    A tape without audio never starts ffmpeg. A partial last window is dropped. Each
    sample's t is seconds from the start of the decoded stream, and ignores any
    container start_time offset.
    """
    if not has_audio:
        return ()
    argv = audio_argv(cs_proc.require_tool("ffmpeg"), path)
    timeout = cs_proc.cap_timeout(
        max(MIN_TIMEOUT_S, duration * TIMEOUT_PER_TAPE_SECOND)
    )
    return tuple(
        samples_of(np.frombuffer(frame, dtype="<i2"), index * WINDOW_S)
        for index, frame in enumerate(cs_proc.stream_raw(argv, FRAME_BYTES, timeout))
    )
