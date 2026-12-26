"""Audio spectral step across candidate cuts: 24-band log-STFT cosine distance.

Measures how much the audio spectrum changes between a 1.5 s window before a candidate
cut ([t - 1.7, t - 0.2]) and a 1.5 s window after it ([t + 0.2, t + 1.7]), decoded at
16 kHz mono via bounded ffmpeg calls. A real camera stop usually shifts the acoustic
background; a brief visual disturbance inside one continuous recording keeps the same
spectral profile, yielding a near-zero cosine distance.

Every ffmpeg invocation opens the tape through cs_probe.input_args and cs_proc.ffmpeg_file
and streams under cs_proc.stream_raw's timeout and memory bound.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt

import cs_probe
import cs_proc
from cs_types import CutCandidate, FrameScores

#: Audio decode rate, in samples per second.
SAMPLE_RATE = 16000
#: STFT frame length and hop size, in samples.
N_FFT = 512
HOP = 256
#: Number of log-spaced frequency bands between FREQ_LOW_HZ and FREQ_HIGH_HZ.
N_BANDS = 24
FREQ_LOW_HZ = 80.0
FREQ_HIGH_HZ = 7500.0
#: Floor added to spectral power and cosine denominator to avoid log(0) or /0.
EPS = 1e-12
#: Comparison windows around a candidate cut time t, in seconds.
BEFORE_OUTER_S = 1.7
BEFORE_INNER_S = 0.2
AFTER_INNER_S = 0.2
AFTER_OUTER_S = 1.7
MIN_SEG_S = 0.1
#: Span threshold below which one ffmpeg call covers both before and after windows.
SINGLE_CALL_SPAN_S = 3.6
#: Bytes per little-endian float32 sample and per streamed chunk (one STFT hop).
BYTES_PER_SAMPLE = 4
CHUNK_BYTES = HOP * BYTES_PER_SAMPLE
#: Timeout for each short segment decode, in seconds.
SEGMENT_TIMEOUT_S = 30.0
#: Maximum unique candidate timestamps decoded per tape to bound ffmpeg invocations.
#: Trade-off: if a tape yields more than MAX_CANDIDATES unique timestamps, only the
#: earliest MAX_CANDIDATES are measured and later candidates keep NaN audio steps.
MAX_CANDIDATES = 256


def _stft_log_bands(samples: npt.NDArray[np.float32]) -> npt.NDArray[np.float64]:
    """24-band log10 STFT energies of `samples`, shape (n_frames, N_BANDS)."""
    if len(samples) < N_FFT:
        return np.zeros((0, N_BANDS), dtype=np.float64)
    n_frames = 1 + (len(samples) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n_frames)[:, None]
    frames = samples[idx].astype(np.float64) * np.hanning(N_FFT)[None, :]
    spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2 + EPS
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / SAMPLE_RATE)
    edges = np.geomspace(FREQ_LOW_HZ, FREQ_HIGH_HZ, N_BANDS + 1)
    band_energies = np.zeros((n_frames, N_BANDS), dtype=np.float64)
    for band in range(N_BANDS):
        mask = (freqs >= edges[band]) & (freqs < edges[band + 1])
        if np.any(mask):
            band_energies[:, band] = np.mean(spec[:, mask], axis=1)
        else:
            center = 0.5 * (edges[band] + edges[band + 1])
            nearest = int(np.argmin(np.abs(freqs - center)))
            band_energies[:, band] = spec[:, nearest]
    return np.log10(band_energies + EPS)


def spectral_cosine_distance(
    before: npt.NDArray[np.float32], after: npt.NDArray[np.float32]
) -> float:
    """Volume-normalized cosine distance between mean 24-band log-STFT profiles.

    Returns NaN when either window is shorter than one STFT frame (N_FFT samples).
    """
    lb_before = _stft_log_bands(before)
    lb_after = _stft_log_bands(after)
    if len(lb_before) == 0 or len(lb_after) == 0:
        return math.nan
    mu_before = np.mean(lb_before, axis=0)
    mu_after = np.mean(lb_after, axis=0)
    norm_before = mu_before - np.mean(mu_before)
    norm_after = mu_after - np.mean(mu_after)
    denom = float(np.linalg.norm(norm_before) * np.linalg.norm(norm_after)) + EPS
    return float(1.0 - np.dot(norm_before, norm_after) / denom)


def segment_argv(ffmpeg: str, path: Path, start_s: float, dur_s: float) -> list[str]:
    """The ffmpeg argv decoding `[start_s, start_s + dur_s]` of `path` to 16 kHz f32le mono."""
    return [
        ffmpeg, "-v", "error",
        "-ss", f"{max(0.0, start_s):.3f}", "-t", f"{dur_s:.3f}",
        *cs_probe.input_args(path), "-i", cs_proc.ffmpeg_file(path),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1",
    ]  # fmt: skip


def _decode_segment(
    path: Path, start_s: float, dur_s: float, ffmpeg: str
) -> npt.NDArray[np.float32]:
    """Decode one short mono audio segment under cs_proc.stream_raw's bounds."""
    argv = segment_argv(ffmpeg, path, start_s, dur_s)
    chunks = list(cs_proc.stream_raw(argv, CHUNK_BYTES, SEGMENT_TIMEOUT_S))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(b"".join(chunks), dtype="<f4")


def audio_step_at(path: Path, t: float, duration: float) -> float:
    """The spectral cosine distance across candidate time `t` on a tape of `duration` s."""
    ffmpeg = cs_proc.require_tool("ffmpeg")
    before_start = max(0.0, t - BEFORE_OUTER_S)
    before_dur = max(MIN_SEG_S, (t - BEFORE_INNER_S) - before_start)
    after_start = min(max(0.0, duration - MIN_SEG_S), t + AFTER_INNER_S)
    after_dur = max(MIN_SEG_S, min(duration, t + AFTER_OUTER_S) - after_start)
    if before_start + SINGLE_CALL_SPAN_S <= duration:
        buf = _decode_segment(
            path, before_start, (t + AFTER_OUTER_S) - before_start, ffmpeg
        )
        n_before = round(before_dur * SAMPLE_RATE)
        off_after = round((after_start - before_start) * SAMPLE_RATE)
        n_after = round(after_dur * SAMPLE_RATE)
        before_samples = buf[:n_before]
        after_samples = buf[off_after : off_after + n_after]
    else:
        before_samples = _decode_segment(path, before_start, before_dur, ffmpeg)
        after_samples = _decode_segment(path, after_start, after_dur, ffmpeg)
    return spectral_cosine_distance(before_samples, after_samples)


def measure_audio_steps(
    path: Path,
    duration: float,
    has_audio: bool,
    cuts: Sequence[CutCandidate],
    frames: FrameScores | None,
) -> tuple[float, ...] | None:
    """Measure audio spectral step at each unique cut candidate time, aligned to `frames`.

    Returns None when the tape has no audio, no frame scores, or no cut candidates.
    Non-candidate frames hold NaN.
    """
    if not has_audio or frames is None or not cuts:
        return None
    series = [math.nan] * len(frames.scores)
    for t in sorted({c.t for c in cuts})[:MAX_CANDIDATES]:
        step = audio_step_at(path, t, duration)
        lo = bisect_left(frames.seconds, t)
        hi = bisect_right(frames.seconds, t)
        for idx in range(lo, hi):
            series[idx] = step
    return tuple(series)
