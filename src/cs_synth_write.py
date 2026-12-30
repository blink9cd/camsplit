"""Write a synthetic tape cs_synth describes: encode it through ffmpeg, publish its truth.

The frames and audio come from cs_synth, which owns the recipe, the frame grid, and the
ground truth; this module owns the one ffmpeg call, run under cs_proc's watchdog, and
publishing both files without ever overwriting one already there.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import tempfile
import wave
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt

import cs_cut
import cs_proc
from cs_errors import UsageError
from cs_publish import publish_file
from cs_synth import (
    AUDIO_RATE,
    DEFAULT_FPS_DEN,
    DEFAULT_FPS_NUM,
    Segment,
    frame_counts,
    render_audio,
    render_frame,
    truth_of,
)

# Encoding a frame of a short synthetic tape takes well under these; a minute of slack
# covers a slow first start of ffmpeg.
ENCODE_TIMEOUT_BASE_S = 60.0
#: The widest and tallest frame synth renders: 8K, past any tape's picture, and a bound
#: on the memory one frame takes (8192 x 8192 rgb24 is 192 MiB).
MAX_SIDE_PX = 8192
ENCODE_TIMEOUT_PER_FRAME_S = 0.2


def _write_wav(path: Path, samples: npt.NDArray[np.int16]) -> None:
    """Write mono 16-bit samples as a WAV file."""
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(AUDIO_RATE)
        wav.writeframes(samples.astype("<i2").tobytes())


def _frames(
    recipe: Sequence[Segment], fps: float, width: int, height: int, seed: int
) -> Iterator[bytes]:
    """Every frame of the tape, in order, as raw rgb24 bytes."""
    rng = np.random.default_rng(seed)
    for seg, count in zip(recipe, frame_counts(recipe, fps), strict=True):
        for index in range(count):
            yield render_frame(seg, index, fps, width, height, rng).tobytes()


def _encode(argv: list[str], frames: Iterator[bytes], timeout: float) -> None:
    """Pipe `frames` into argv's stdin; the encoder is killed past `timeout` (cs_proc.Watched)."""
    child = cs_proc.Watched(
        argv, timeout, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
    )
    try:
        _feed(child.proc, frames)
        child.wait()
    finally:
        # Runs on every exit, a frame that failed to render included, so the child never
        # outlives the call.
        child.reap()
    child.check()


def _feed(proc: subprocess.Popen[bytes], frames: Iterator[bytes]) -> None:
    """Write every frame to proc's stdin, then close it; an encoder that quit ends the feed."""
    assert proc.stdin is not None  # set by stdin=PIPE in _encode
    try:
        for frame in frames:
            proc.stdin.write(frame)
        proc.stdin.close()  # the end of the input, so the encoder finishes
    except BrokenPipeError:
        pass  # the encoder exited or was killed; its exit status reports why
    except OSError as exc:  # pragma: no cover - Windows reports a broken pipe as EINVAL
        if exc.errno != errno.EINVAL:
            raise


def _write_json(path: Path, doc: object) -> None:
    """Write `doc` as JSON to `path`, a private temporary name that _publish moves."""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")


def _publish(tmp: Path, target: Path) -> None:
    """Give the finished `tmp` the name `target`, never replacing a file already there.

    A hard link fails if the name is taken, where os.replace would overwrite it: another
    program may claim the name while the tape encodes. cs_publish holds the route,
    hard link or exclusive copy; `tmp` is removed either way.
    """
    try:
        publish_file(tmp, target)
    except FileExistsError as exc:
        raise _name_taken(target) from exc


def _name_taken(target: Path) -> UsageError:
    """The error for a target name another program claimed first."""
    return UsageError(f"{target} already exists; camsplit never overwrites")


def _check_target(out: Path, width: int, height: int) -> Path:
    """Refuse an existing tape or truth file, a missing folder, or a bad frame size.

    A missing folder is refused, never made: camsplit creates nothing outside its own
    outputs, and a mistyped path should not leave a new folder behind.
    """
    if not out.suffix:
        raise UsageError(f"{out} needs a suffix, such as .mp4, to name its container")
    if not out.parent.is_dir():
        raise UsageError(f"{out.parent} is not an existing folder; make it first")
    truth = out.with_suffix(".truth.json")
    for path in (out, truth):
        if os.path.lexists(path):
            raise UsageError(f"{path} already exists; camsplit never overwrites")
    if width < 2 or height < 2 or width % 2 or height % 2:
        raise UsageError(
            f"width and height must be even and at least 2, not {width}x{height}"
        )
    if width > MAX_SIDE_PX or height > MAX_SIDE_PX:
        raise UsageError(
            f"width and height must be at most {MAX_SIDE_PX}, not {width}x{height}"
        )
    return truth


def write_tape(
    out: Path,
    recipe: Sequence[Segment],
    *,
    width: int,
    height: int,
    fps_num: int = DEFAULT_FPS_NUM,
    fps_den: int = DEFAULT_FPS_DEN,
    seed: int = 7,
) -> Path:
    """Render `recipe` to the video `out`, its truth to `out`'s `.truth.json`; return out.

    Both are finished under temporary names first. The truth is published before the
    tape, so a failure at any step leaves no tape without its truth. The converse can
    happen: if the tape's own publish fails after the truth's, the truth file is left
    behind and blocks that `out` until the caller removes it.
    """
    # numpy refuses a negative seed with a bare ValueError; refuse it here, by name.
    if seed < 0:
        raise UsageError(f"seed must not be negative, not {seed}")
    truth_path = _check_target(out, width, height)
    ffmpeg = cs_proc.require_tool("ffmpeg")
    fps = fps_num / fps_den
    truth = truth_of(recipe, fps=fps)
    nframes = sum(frame_counts(recipe, fps))
    timeout = ENCODE_TIMEOUT_BASE_S + ENCODE_TIMEOUT_PER_FRAME_S * nframes
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}.") as tmp:
        wav = Path(tmp) / "audio.wav"
        tmp_out = Path(tmp) / f"tape{out.suffix}"
        tmp_truth = Path(tmp) / "truth.json"
        _write_wav(wav, render_audio(recipe, np.random.default_rng(seed), fps))
        argv = [
            ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{width}x{height}", "-r", f"{fps_num}/{fps_den}", "-i", "pipe:0",
            "-i", cs_proc.ffmpeg_file(wav),
            "-c:v", "libx264", "-crf", str(cs_cut.DEFAULT_CRF),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            cs_proc.ffmpeg_file(tmp_out),
        ]  # fmt: skip
        _encode(argv, _frames(recipe, fps, width, height, seed), timeout)
        _write_json(tmp_truth, truth)
        _publish(tmp_truth, truth_path)
        _publish(tmp_out, out)
    return out
