"""The demuxer whitelist against real OpenCV: the cut detectors refuse an ffconcat script.

Skipped without scenedetect and ffmpeg. PySceneDetect opens a tape through OpenCV's own
bundled FFmpeg, not the ffmpeg on PATH, so cs_probe.input_args never reaches it; the
detectors set OpenCV's open options instead (cs_opencv_open.opencv_whitelisted). A file
named `.mkv` whose contents are an `ffconcat` script naming a real sibling clip opens as a
concat list without them (proven first, so the refusal is not a fixture that never
opened), and both detectors refuse it with them; a real clip still opens and scores.
OpenCV reads the options at each open, so one process proves both.

The whitelist binds only OpenCV's FFmpeg backend. PySceneDetect opens with `CAP_ANY`, so
when FFmpeg refuses a file OpenCV tries its other backends, and its image reader opens
a PNG named `still.mkv`, or reads `tape001.mkv` beside `tape002.mkv` and `tape003.mkv`
as a numbered sequence. Both open that way (proven first here too), and both detectors
refuse each, since they first open the file through FFmpeg alone and stop when it
cannot. So OpenCV's other backends never see the file: a FIFO named `tape002.mkv` beside
a PNG `tape001.mkv` would otherwise block the image reader's open of it for good. That
case runs in a child process under a timeout, so a regression fails instead of hanging.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_opencv_open  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap

#: A bound on the helper ffmpeg call, seconds.
LIVE_TIMEOUT_S = 120.0
#: A PNG named as a tape, alone and first of a numbered run of three.
IMAGES = ("still.mkv", "seq/tape001.mkv")
#: What both detectors say of a file FFmpeg cannot open as a video.
REFUSED = "FFmpeg cannot open it as a video"
#: A bound on the child process that opens a PNG beside a FIFO, seconds: a refusal
#: takes well under one, a regression blocks until killed.
FIFO_TIMEOUT_S = 30.0
#: The child: each detector over argv[2], from the src folder argv[1]; prints each
#: refusal and exits 0 only when both refused.
FIFO_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
import cs_cuts
from cs_errors import InputError
from pathlib import Path
refused = 0
for detector in (cs_cuts.SceneDetectCuts(), cs_cuts.PairCuts()):
    try:
        detector.detect(Path(sys.argv[2]))
    except InputError as exc:
        print(exc)
        refused += 1
sys.exit(0 if refused == 2 else 1)
"""
HAS_TOOLS = (
    importlib.util.find_spec("scenedetect") is not None
    and shutil.which("ffmpeg") is not None
)


@unittest.skipUnless(HAS_TOOLS, "scenedetect and ffmpeg are needed for a live open")
class OpenCvWhitelistLiveTests(unittest.TestCase):
    tmp: ClassVar[Path]
    _dir: ClassVar[tempfile.TemporaryDirectory[str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._dir.name)
        clip = cls.tmp / "clip.mp4"
        cs_proc.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi",
             "-i", "testsrc=d=2:s=160x120:r=25", cs_proc.ffmpeg_file(clip)],
            LIVE_TIMEOUT_S,
        )  # fmt: skip
        (cls.tmp / "concat.mkv").write_bytes(b"ffconcat version 1.0\nfile clip.mp4\n")
        still = cls.tmp / "still.png"
        cs_proc.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi",
             "-i", "testsrc=d=1:s=160x120:r=25", "-frames:v", "1",
             cs_proc.ffmpeg_file(still)],
            LIVE_TIMEOUT_S,
        )  # fmt: skip
        (cls.tmp / "seq").mkdir()
        for name in (
            "still.mkv",
            "seq/tape001.mkv",
            "seq/tape002.mkv",
            "seq/tape003.mkv",
        ):
            shutil.copyfile(still, cls.tmp / name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    def test_the_script_opens_in_opencv_without_the_whitelist(self) -> None:
        import scenedetect

        saved = os.environ.pop(cs_opencv_open.OPENCV_OPTIONS_ENV, None)
        try:
            video = scenedetect.open_video(cs_cuts.opencv_path(self.tmp / "concat.mkv"))
        finally:
            if saved is not None:
                os.environ[cs_opencv_open.OPENCV_OPTIONS_ENV] = saved
        self.assertIsNotNone(video)

    def test_a_png_named_mkv_opens_in_opencv_through_its_image_reader(self) -> None:
        import scenedetect

        for name in IMAGES:
            with self.subTest(name=name), cs_opencv_open.opencv_whitelisted():
                video = scenedetect.open_video(cs_cuts.opencv_path(self.tmp / name))
                self.assertEqual(video.capture.getBackendName(), "CV_IMAGES")

    def test_both_detectors_refuse_a_png_named_as_a_tape(self) -> None:
        for name in IMAGES:
            for detector in (cs_cuts.SceneDetectCuts(), cs_cuts.PairCuts()):
                with self.subTest(name=name, detector=detector.name):
                    with self.assertRaisesRegex(InputError, REFUSED):
                        detector.detect(self.tmp / name)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is needed for a FIFO")
    def test_both_detectors_refuse_a_png_beside_a_fifo_promptly(self) -> None:
        # Looked up, not named: mypy's win32 pass knows os has no mkfifo there.
        mkfifo = getattr(os, "mkfifo")  # noqa: B009 - see the line above
        folder = self.tmp / "fifo"
        folder.mkdir()
        shutil.copyfile(self.tmp / "still.mkv", folder / "tape001.mkv")
        mkfifo(folder / "tape002.mkv")
        # cs_proc.run kills the child's whole tree at the bound and raises ProcessError,
        # as it does when the child exits nonzero, so either failure fails the test.
        done = cs_proc.run(
            [sys.executable, "-c", FIFO_CHILD, str(ROOT / "src"),
             str(folder / "tape001.mkv")],
            FIFO_TIMEOUT_S,
        )  # fmt: skip
        self.assertEqual(done.stdout.count(REFUSED), 2, done.stdout)
        self.assertNotIn("tape002", done.stderr)

    def test_both_detectors_refuse_an_ffconcat_script(self) -> None:
        for detector in (cs_cuts.SceneDetectCuts(), cs_cuts.PairCuts()):
            with self.subTest(detector=detector.name):
                with self.assertRaisesRegex(InputError, "concat.mkv"):
                    detector.detect(self.tmp / "concat.mkv")

    def test_both_detectors_still_open_a_real_clip(self) -> None:
        self.assertEqual(cs_cuts.SceneDetectCuts().detect(self.tmp / "clip.mp4"), [])
        scored = cs_cuts.PairCuts().detect_scored(self.tmp / "clip.mp4")
        assert scored.frames is not None
        self.assertEqual(len(scored.frames.scores), 50)


if __name__ == "__main__":
    unittest.main()
