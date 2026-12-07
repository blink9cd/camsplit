"""How a cut detector opens its video in OpenCV: under the demuxer whitelist, through FFmpeg only.

PySceneDetect reads a tape through OpenCV, whose bundled FFmpeg never sees
cs_probe.input_args, so `opencv_whitelisted` hands it the same demuxer whitelist through
OpenCV's open-options variable. That binds only OpenCV's FFmpeg backend, so `open_video`
first opens the file through FFmpeg alone and stops when it cannot
(`require_ffmpeg_open`), keeping every other backend away from it, and then reads only
a capture OpenCV opened through FFmpeg (`ffmpeg_backend_only`). cs_cuts' two detector
seams open every video here.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from typing import Any

import cs_probe

#: The environment variable OpenCV's FFmpeg layer reads its open options from, each time
#: a capture is opened (checked live on opencv-python 4.14: set, unset, and set again in
#: one process, each open followed it).
OPENCV_OPTIONS_ENV = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
#: The options a detector opens its video with, in OpenCV's `key;value|key;value` form:
#: cs_probe's demuxer whitelist, whose commas are part of the one value. OpenCV bundles
#: its own FFmpeg, which never sees cs_probe.input_args, so an ffconcat script named
#: `.mkv` would otherwise open as a concat list of the files it names.
OPENCV_CAPTURE_OPTIONS = f"format_whitelist;{cs_probe.FORMAT_WHITELIST}"


@contextlib.contextmanager
def opencv_whitelisted() -> Iterator[None]:
    """Run the block with OpenCV's open options set to OPENCV_CAPTURE_OPTIONS.

    Any value the variable held before is replaced, not added to, so no option given
    from outside can lift the whitelist; it is put back, or the variable removed again,
    on every way out, even when the block removed it itself. It stays set for the
    detector's whole pass, its decode as well as its open, never at import. That is safe
    because the pass runs on the calling thread and starts no subprocess, so nothing else
    opens a file under options it did not ask for while it is set.
    """
    before = os.environ.get(OPENCV_OPTIONS_ENV)
    os.environ[OPENCV_OPTIONS_ENV] = OPENCV_CAPTURE_OPTIONS
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(OPENCV_OPTIONS_ENV, None)
        else:
            os.environ[OPENCV_OPTIONS_ENV] = before


#: The one OpenCV capture backend a detector reads through, as getBackendName names it.
#: PySceneDetect 0.7.2 opens with `cv2.CAP_ANY` and takes no other: when FFmpeg refuses
#: a file, OpenCV tries its other backends, and its image reader opens a PNG named
#: `still.mkv`, or `tape001.mkv` beside `tape002.mkv` as a numbered sequence, opening
#: and reading each numbered sibling (a FIFO among them blocks the open for good).
OPENCV_BACKEND = "FFMPEG"


def require_ffmpeg_open(video_path: str, open_capture: Callable[[str], Any]) -> None:
    """Return when OpenCV's FFmpeg backend alone opens `video_path`; OSError otherwise.

    `open_capture(path)` is cv2.VideoCapture(path, cv2.CAP_FFMPEG) outside the tests, run
    under the whitelist the detectors set. Its capture is released either way, and a
    refusal is raised before PySceneDetect's own `CAP_ANY` open, so OpenCV's other
    backends never see a file FFmpeg refused, nor any sibling of it.
    """
    capture = open_capture(video_path)
    try:
        opened = bool(capture.isOpened())
    finally:
        capture.release()
    if not opened:
        raise OSError("FFmpeg cannot open it as a video")


def ffmpeg_backend_only(video: Any) -> Any:
    """`video`, a PySceneDetect VideoStreamCv2, if OpenCV opened it through FFmpeg.

    The backstop behind require_ffmpeg_open, for a file swapped between that open and
    PySceneDetect's: any other backend's capture is released and refused with OSError
    before the detector decodes a frame from it. By then that backend has opened the
    file, so it is require_ffmpeg_open, not this check, that keeps other backends away.
    """
    capture = video.capture
    backend = capture.getBackendName()
    if backend != OPENCV_BACKEND:
        capture.release()
        raise OSError(f"OpenCV opened it with its {backend} backend, not as a video")
    return video


# A real-library seam: the tests hand require_ffmpeg_open a fake opener instead, and
# the live tests run this one.
def _ffmpeg_capture(video_path: str) -> Any:  # pragma: no cover - the real-library seam
    """OpenCV's capture of `video_path` through its FFmpeg backend only, no other."""
    import cv2

    return cv2.VideoCapture(video_path, cv2.CAP_FFMPEG)


# A real-library seam, run by both of cs_cuts' detector seams.
def open_video(video_path: str) -> Any:  # pragma: no cover - the real-library seam
    """PySceneDetect's OpenCV stream of `video_path`, opened only through FFmpeg.

    FFmpeg alone opens it first (require_ffmpeg_open), so a file it refuses never
    reaches PySceneDetect's `CAP_ANY` open. PySceneDetect raises OSError for a missing
    file; VideoOpenFailure, for a file that exists but cannot be opened, derives only
    from Exception, so it is re-raised as OSError here and no library exception type
    leaves the seam.
    """
    import scenedetect

    require_ffmpeg_open(video_path, _ffmpeg_capture)
    try:
        video = scenedetect.open_video(video_path)
    except scenedetect.VideoOpenFailure as exc:
        raise OSError(str(exc)) from exc
    return ffmpeg_backend_only(video)
