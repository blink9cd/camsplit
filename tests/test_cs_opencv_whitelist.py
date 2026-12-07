"""Tests for cs_opencv_open: each cut detector opens its video with the whitelist set.

PySceneDetect opens a video through OpenCV's own FFmpeg, which reads its open options
from the environment variable OPENCV_FFMPEG_CAPTURE_OPTIONS when a capture is opened.
These suites replace the PySceneDetect pass with a fake noting what the variable held
during the call, and check that it is put back as it was on every way out.
"""

from __future__ import annotations

import os
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_opencv_open  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap
from cs_types import FrameScores  # noqa: E402 - same bootstrap

ENV = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
EXPECTED = f"format_whitelist;{cs_probe.FORMAT_WHITELIST}"
NO_FRAMES = FrameScores((), (), (), (), ())


class _Seen:
    """A fake pass noting the variable, then returning `result` or raising `error`."""

    def __init__(self, result: Any, error: OSError | None = None) -> None:
        self.result = result
        self.error = error
        self.values: list[str | None] = []

    def __call__(self, *_args: object, **_kw: object) -> Any:
        self.values.append(os.environ.get(ENV))
        if self.error is not None:
            raise self.error
        return self.result


def _scenedetect(fake: _Seen) -> cs_cuts.CutDetector:
    return cs_cuts.SceneDetectCuts(detect_fn=fake)


def _pairs(fake: _Seen) -> cs_cuts.CutDetector:
    return cs_cuts.PairCuts(score_fn=fake)


#: Each detector, built over a fake pass, and what that pass returns.
DETECTORS: tuple[tuple[Callable[[_Seen], cs_cuts.CutDetector], Any], ...] = (
    (_scenedetect, []),
    (_pairs, NO_FRAMES),
)


class OptionsTests(unittest.TestCase):
    def test_the_options_name_the_whitelist_in_opencv_s_form(self) -> None:
        self.assertEqual(cs_opencv_open.OPENCV_OPTIONS_ENV, ENV)
        self.assertEqual(cs_opencv_open.OPENCV_CAPTURE_OPTIONS, EXPECTED)


class _Capture:
    """A fake cv2.VideoCapture naming its backend and noting a release."""

    def __init__(self, backend: str) -> None:
        self.backend = backend
        self.released = False

    def getBackendName(self) -> str:  # noqa: N802 - OpenCV's own method name
        return self.backend

    def release(self) -> None:
        self.released = True


class _Video:
    """A fake PySceneDetect VideoStreamCv2 holding a capture."""

    def __init__(self, backend: str) -> None:
        self.capture = _Capture(backend)


class BackendTests(unittest.TestCase):
    def test_a_video_opened_through_ffmpeg_is_handed_back(self) -> None:
        video = _Video("FFMPEG")
        self.assertIs(cs_opencv_open.ffmpeg_backend_only(video), video)
        self.assertFalse(video.capture.released)

    def test_any_other_backend_is_refused_and_released(self) -> None:
        for backend in ("CV_IMAGES", "AVFOUNDATION", "CV_MJPEG"):
            with self.subTest(backend=backend):
                video = _Video(backend)
                with self.assertRaisesRegex(OSError, f"its {backend} backend"):
                    cs_opencv_open.ffmpeg_backend_only(video)
                self.assertTrue(video.capture.released)

    def test_the_refusal_reads_as_a_detector_s_unreadable_tape(self) -> None:
        def opens_as_images(*_args: object, **_kw: object) -> Any:
            return cs_opencv_open.ffmpeg_backend_only(_Video("CV_IMAGES"))

        for make in (_scenedetect, _pairs):
            with self.subTest(make=make.__name__):
                detector = make(opens_as_images)  # type: ignore[arg-type]
                with self.assertRaisesRegex(InputError, "still.mkv.*CV_IMAGES"):
                    detector.detect(Path("still.mkv"))


class _Opened:
    """A fake cv2.VideoCapture opened through FFmpeg or not, noting each call."""

    def __init__(self, opened: bool, calls: list[str]) -> None:
        self.opened = opened
        self.calls = calls

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV's own method name
        self.calls.append("isOpened")
        return self.opened

    def release(self) -> None:
        self.calls.append("release")


def _opener(opened: bool, calls: list[str]) -> Callable[[str], _Opened]:
    def _open(path: str) -> _Opened:
        calls.append(f"open {path}")
        return _Opened(opened, calls)

    return _open


class FfmpegFirstTests(unittest.TestCase):
    def test_a_file_ffmpeg_opens_passes_and_its_capture_is_released(self) -> None:
        calls: list[str] = []
        cs_opencv_open.require_ffmpeg_open("/t/tape.mkv", _opener(True, calls))
        self.assertEqual(calls, ["open /t/tape.mkv", "isOpened", "release"])

    def test_a_file_ffmpeg_cannot_open_is_refused_after_the_release(self) -> None:
        calls: list[str] = []
        with self.assertRaisesRegex(OSError, "FFmpeg cannot open it as a video"):
            cs_opencv_open.require_ffmpeg_open("/t/still.mkv", _opener(False, calls))
        self.assertEqual(calls, ["open /t/still.mkv", "isOpened", "release"])

    def test_the_refusal_reads_as_a_detector_s_unreadable_tape(self) -> None:
        def refused(path: str, **_kw: object) -> Any:
            cs_opencv_open.require_ffmpeg_open(path, _opener(False, []))

        for make in (_scenedetect, _pairs):
            with self.subTest(make=make.__name__):
                detector = make(refused)  # type: ignore[arg-type]
                with self.assertRaisesRegex(
                    InputError, "still.mkv: FFmpeg cannot open it as a video"
                ):
                    detector.detect(Path("still.mkv"))


class DetectorOpenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop(ENV, None)

    def test_each_detector_opens_its_video_with_the_whitelist_set(self) -> None:
        for make, result in DETECTORS:
            with self.subTest(make=make.__name__):
                fake = _Seen(result)
                make(fake).detect(Path("tape.mkv"))
                self.assertEqual(fake.values, [EXPECTED])

    def test_an_unset_variable_is_unset_again_after_the_open(self) -> None:
        for make, result in DETECTORS:
            with self.subTest(make=make.__name__):
                make(_Seen(result)).detect(Path("tape.mkv"))
                self.assertNotIn(ENV, os.environ)

    def test_a_value_set_before_is_put_back_after_the_open(self) -> None:
        for make, result in DETECTORS:
            with self.subTest(make=make.__name__):
                os.environ[ENV] = "timeout;5"
                fake = _Seen(result)
                make(fake).detect(Path("tape.mkv"))
                self.assertEqual(fake.values, [EXPECTED])
                self.assertEqual(os.environ[ENV], "timeout;5")

    def test_a_failed_open_puts_the_value_back_too(self) -> None:
        for make, result in DETECTORS:
            with self.subTest(make=make.__name__):
                os.environ[ENV] = "timeout;5"
                fake = _Seen(result, OSError("cannot open"))
                with self.assertRaisesRegex(InputError, "cannot open"):
                    make(fake).detect(Path("tape.mkv"))
                self.assertEqual(os.environ[ENV], "timeout;5")


class RestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop(ENV, None)

    def test_a_block_that_removed_the_variable_keeps_its_own_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "the block's own"):
            with cs_opencv_open.opencv_whitelisted():
                del os.environ[ENV]
                raise ValueError("the block's own error")
        self.assertNotIn(ENV, os.environ)

    def test_a_value_set_before_is_put_back_after_a_block_removed_it(self) -> None:
        os.environ[ENV] = "timeout;5"
        with cs_opencv_open.opencv_whitelisted():
            del os.environ[ENV]
        self.assertEqual(os.environ[ENV], "timeout;5")


if __name__ == "__main__":
    unittest.main()
