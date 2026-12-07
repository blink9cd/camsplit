"""Tests for the memory bound on each native call that reads untrusted input.

cs_proc.run_bounded runs a program under a timeout and a memory bound and words every
failure as a ProcessError. tesseract (the stamp's and the titles'), the transcript's ffmpeg
extract and whisper-cli, compare's ffmpeg and ffprobe, compare --audio's, and clean's each
pass their own bound through it; each is checked here with a faked bounded runner, so no
tool is needed.
"""

from __future__ import annotations

import inspect
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_run  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock  # noqa: E402 - same bootstrap
import cs_compare_audio_cli  # noqa: E402 - same bootstrap
import cs_compare_cli  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_titles  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from cs_categorize_types import ClipSource  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

#: A bound far over what a one-line Python child uses, so it never trips by accident.
ROOMY = 1 << 30
#: A bound a child allocating ALLOCATE bytes passes at once.
TIGHT_MIB = 64
ALLOCATE = 512 << 20
#: The seconds a live child here is given.
TIMEOUT_S = 30.0
#: The platforms bounded_run can watch a tree's memory on.
_WATCHABLE = sys.platform in ("darwin", "linux")


def _done(argv: Sequence[str], stdout: str = "") -> subprocess.CompletedProcess[str]:
    """A successful run of argv that printed `stdout`."""
    return subprocess.CompletedProcess(list(argv), 0, stdout, "")


class RunBoundedTests(unittest.TestCase):
    def test_returns_the_completed_run(self) -> None:
        _fakes.patch_windows_memory_limit(self)
        argv = [sys.executable, "-c", "print('ok')"]
        done = cs_proc.run_bounded(argv, TIMEOUT_S, memory_limit=ROOMY)
        self.assertEqual(done.stdout.strip(), "ok")

    def test_a_nonzero_exit_is_a_process_error_with_the_stderr_tail(self) -> None:
        _fakes.patch_windows_memory_limit(self)
        code = "import sys; sys.stderr.write('boom'); sys.exit(3)"
        with self.assertRaisesRegex(ProcessError, "exited 3: boom"):
            cs_proc.run_bounded(
                [sys.executable, "-c", code], TIMEOUT_S, memory_limit=ROOMY
            )

    def test_a_timeout_is_a_process_error(self) -> None:
        _fakes.patch_windows_memory_limit(self)
        argv = [sys.executable, "-c", "import time; time.sleep(5)"]
        with self.assertRaisesRegex(ProcessError, "timed out after 0.5 s"):
            cs_proc.run_bounded(argv, 0.5, memory_limit=ROOMY)

    @unittest.skipUnless(
        _WATCHABLE, "a memory bound is watched on macOS and Linux only"
    )
    def test_a_child_past_its_bound_is_killed_and_named(self) -> None:
        code = (
            f"import time; b = bytearray({ALLOCATE}); b[::4096] = b'x' * len(b[::4096]); "
            "time.sleep(20)"
        )
        argv = [sys.executable, "-c", code]
        with self.assertRaisesRegex(
            ProcessError, f"passed its memory bound of {TIGHT_MIB} MiB"
        ) as caught:
            cs_proc.run_bounded(argv, TIMEOUT_S, memory_limit=TIGHT_MIB << 20)
        self.assertIsInstance(
            caught.exception.__cause__, cs_proc.bounded_run.MemoryLimitExceeded
        )

    def test_a_memory_breach_is_a_process_error_naming_the_bound(self) -> None:
        breach = cs_proc.bounded_run.MemoryLimitExceeded(["tool"], 3 << 20, 4 << 20)
        with (
            mock.patch.object(cs_proc.bounded_run, "run_bounded", side_effect=breach),
            self.assertRaisesRegex(
                ProcessError, "tool passed its memory bound of 3 MiB"
            ) as caught,
        ):
            cs_proc.run_bounded(["tool"], TIMEOUT_S, memory_limit=3 << 20)
        self.assertIs(caught.exception.__cause__, breach)

    def test_a_watch_that_failed_is_a_process_error_naming_the_bound(self) -> None:
        failed = cs_proc.bounded_run.MemoryWatchFailed(["tool"], 3 << 20)
        with (
            mock.patch.object(cs_proc.bounded_run, "run_bounded", side_effect=failed),
            self.assertRaisesRegex(
                ProcessError,
                "tool's memory could not be watched against its bound of 3 MiB",
            ) as caught,
        ):
            cs_proc.run_bounded(["tool"], TIMEOUT_S, memory_limit=3 << 20)
        self.assertIs(caught.exception.__cause__, failed)

    def test_the_bound_and_the_timeout_reach_bounded_run(self) -> None:
        with mock.patch.object(
            cs_proc.bounded_run, "run_bounded", return_value=_done(["tool"])
        ) as bounded:
            cs_proc.run_bounded(("tool", "x"), 7.0, memory_limit=ROOMY)
        bounded.assert_called_once_with(["tool", "x"], timeout=7.0, memory_limit=ROOMY)

    def test_a_platform_with_no_memory_reader_is_a_process_error(self) -> None:
        # bounded_run's own refusal, raised for real: it reads sys.platform at call time
        # and refuses before spawning, so no child is started under the faked platform.
        with (
            mock.patch.object(cs_proc.bounded_run.sys, "platform", "plan9"),
            self.assertRaisesRegex(
                ProcessError,
                "tool's memory bound of 3 MiB cannot be enforced on this platform",
            ) as caught,
        ):
            cs_proc.run_bounded(["tool"], TIMEOUT_S, memory_limit=3 << 20)
        self.assertIsInstance(caught.exception.__cause__, ValueError)

    def test_an_unrelated_value_error_is_not_mapped(self) -> None:
        unrelated = ValueError("embedded null byte")
        with (
            mock.patch.object(
                cs_proc.bounded_run, "run_bounded", side_effect=unrelated
            ),
            self.assertRaises(ValueError) as caught,
        ):
            cs_proc.run_bounded(["tool"], TIMEOUT_S, memory_limit=ROOMY)
        self.assertIs(caught.exception, unrelated)

    def test_a_bad_bound_is_not_reworded_as_the_platform(self) -> None:
        # The same pre-spawn check refuses a bound that is not a positive int: a caller's
        # defect, which must surface as itself even where the platform has no reader.
        with (
            mock.patch.object(cs_proc.bounded_run.sys, "platform", "plan9"),
            self.assertRaisesRegex(ValueError, "positive int"),
        ):
            cs_proc.run_bounded(["tool"], TIMEOUT_S, memory_limit=0)

    def test_a_real_spawn_value_error_passes_through(self) -> None:
        _fakes.patch_windows_memory_limit(self)
        # Popen refuses an argument holding a NUL after the bound was accepted: a defect
        # in the argv, not a platform without a reader, so it must not be reworded.
        with self.assertRaisesRegex(ValueError, "null"):
            cs_proc.run_bounded(["tool\0"], TIMEOUT_S, memory_limit=ROOMY)


class TesseractBoundTests(unittest.TestCase):
    def test_the_ocr_runs_under_its_bound_over_the_list_file(self) -> None:
        image = np.zeros((4, 6), np.uint8)
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            with mock.patch.object(
                cs_clock.cs_proc,
                "run_bounded",
                side_effect=lambda argv, _t, **_k: _done(argv, "12:00AM\f"),
            ) as bounded:
                got = cs_clock._tesseract("tess", scratch, 9.0, [image])
            list_file = scratch / "crop_list.txt"
            self.assertEqual(got, ["12:00AM"])
        argv, timeout = bounded.call_args.args
        self.assertEqual(argv, cs_clock.ocr_argv("tess", str(list_file)))
        self.assertEqual(timeout, 9.0)
        self.assertEqual(
            bounded.call_args.kwargs, {"memory_limit": cs_clock.OCR_MEMORY_LIMIT}
        )

    def test_the_ocr_argv_reads_one_line_per_image_within_the_whitelist(self) -> None:
        self.assertEqual(
            cs_clock.ocr_argv("tess", "in"),
            [
                "tess", "in", "stdout", "--psm", "7",
                "-c", f"tessedit_char_whitelist={cs_clock.OCR_WHITELIST}",
            ],
        )  # fmt: skip


class TranscribeBoundTests(unittest.TestCase):
    def test_the_extract_and_whisper_each_run_under_their_own_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)

            def run(argv: Sequence[str], _t: float, **_k: Any) -> Any:
                if argv[0] == "whisper":
                    (scratch / "text.txt").write_bytes(b"words")
                return _done(argv)

            with mock.patch.object(
                cs_transcribe.cs_proc, "run_bounded", side_effect=run
            ) as bounded:
                got = cs_transcribe.transcribe(
                    scratch / "c.mp4", duration=2.0, ffmpeg="ff", whisper="whisper",
                    model=scratch / "m", vad_model=scratch / "v", language="en",
                    scratch=scratch,
                )  # fmt: skip
        self.assertEqual(got.text, "words")
        limits = [c.kwargs["memory_limit"] for c in bounded.call_args_list]
        self.assertEqual(
            limits,
            [cs_transcribe.EXTRACT_MEMORY_LIMIT, cs_transcribe.WHISPER_MEMORY_LIMIT],
        )


class CompareBoundTests(unittest.TestCase):
    def test_the_compare_runner_runs_under_its_bound(self) -> None:
        with mock.patch.object(
            cs_compare_parts.cs_proc, "run_bounded", return_value=_done(["ff"])
        ) as bounded:
            cs_compare_parts.run_compare(["ff", "-i", "x"], 5.0)
        bounded.assert_called_once_with(
            ["ff", "-i", "x"], 5.0, memory_limit=cs_compare_parts.COMPARE_MEMORY_LIMIT
        )

    def test_compare_runs_and_probes_through_the_bounded_runner_by_default(
        self,
    ) -> None:
        compare = inspect.signature(cs_compare_cli.compare_clip).parameters
        probe = inspect.signature(cs_compare_parts.probe_clip).parameters
        self.assertIs(compare["runner"].default, cs_compare_parts.run_compare)
        self.assertIs(probe["runner"].default, cs_compare_parts.run_compare)

    def test_the_audio_compare_s_clip_probe_is_bounded_too(self) -> None:
        params = inspect.signature(cs_compare_audio_cli.compare_audio_clip).parameters
        self.assertIs(params["prober"].default, cs_compare_parts.probe_clip)

    def test_the_bounded_runner_is_a_real_runner(self) -> None:
        with mock.patch.object(
            cs_proc, "require_tool", return_value="found/ffmpeg"
        ) as require:
            name = cs_compare_parts.program("ffmpeg", cs_compare_parts.run_compare)
        self.assertEqual(name, "found/ffmpeg")
        require.assert_called_once_with("ffmpeg")

    def test_the_default_clip_probe_runs_ffprobe_by_its_path_under_the_bound(
        self,
    ) -> None:
        seen: list[list[str]] = []

        def run(argv: Sequence[str], _t: float, **kwargs: Any) -> Any:
            seen.append([*argv, str(kwargs["memory_limit"])])
            return _done(argv, PROBE_JSON)

        with (
            mock.patch.object(cs_proc, "require_tool", return_value="found/ffprobe"),
            mock.patch.object(cs_proc, "run_bounded", side_effect=run),
        ):
            facts = cs_compare_parts.probe_clip(Path("c.mp4"))
        self.assertEqual(facts.width, 8)
        self.assertEqual(seen[0][0], "found/ffprobe")
        self.assertEqual(seen[0][-1], str(cs_compare_parts.COMPARE_MEMORY_LIMIT))
        self.assertEqual(
            seen[0][:-1],
            cs_probe.probe_argv("found/ffprobe", Path("c.mp4"), demuxer="mp4"),
        )


class CompareAudioBoundTests(unittest.TestCase):
    def test_the_audio_runner_runs_under_its_own_bound(self) -> None:
        with mock.patch.object(
            cs_compare_parts.cs_proc, "run_bounded", return_value=_done(["ff"])
        ) as bounded:
            cs_compare_parts.run_compare_audio(["ff", "-i", "x"], 5.0)
        bounded.assert_called_once_with(
            ["ff", "-i", "x"], 5.0,
            memory_limit=cs_compare_parts.COMPARE_AUDIO_MEMORY_LIMIT,
        )  # fmt: skip

    def test_compare_audio_runs_through_the_bounded_runner_by_default(self) -> None:
        params = inspect.signature(cs_compare_audio_cli.compare_audio_clip).parameters
        self.assertIs(params["runner"].default, cs_compare_parts.run_compare_audio)

    def test_the_audio_runner_is_a_real_runner(self) -> None:
        with mock.patch.object(
            cs_proc, "require_tool", return_value="found/ffprobe"
        ) as require:
            name = cs_compare_parts.program(
                "ffprobe", cs_compare_parts.run_compare_audio
            )
        self.assertEqual(name, "found/ffprobe")
        require.assert_called_once_with("ffprobe")


class CleanBoundTests(unittest.TestCase):
    def test_the_clean_runner_runs_under_its_bound(self) -> None:
        with mock.patch.object(
            cs_clean_run.cs_proc, "run_bounded", return_value=_done(["ff"])
        ) as bounded:
            cs_clean_run.run_clean(["ff", "-i", "x"], 5.0)
        bounded.assert_called_once_with(
            ["ff", "-i", "x"], 5.0, memory_limit=cs_clean_run.CLEAN_MEMORY_LIMIT
        )

    def test_clean_runs_through_the_bounded_runner_by_default(self) -> None:
        params = inspect.signature(cs_clean_run.clean_clips).parameters
        self.assertIs(params["runner"].default, cs_clean_run.run_clean)

    def test_the_clean_runner_is_given_each_program_s_path(self) -> None:
        with mock.patch.object(
            cs_proc, "require_tool", return_value="found/ffmpeg"
        ) as require:
            name = cs_clean_run._program("ffmpeg", cs_clean_run.run_clean)
        self.assertEqual(name, "found/ffmpeg")
        require.assert_called_once_with("ffmpeg")

    def test_clean_s_probe_runs_ffprobe_by_its_path_under_the_bound(self) -> None:
        seen: list[tuple[list[str], int]] = []

        def run(argv: Sequence[str], _t: float, **kwargs: Any) -> Any:
            seen.append((list(argv), kwargs["memory_limit"]))
            return _done(argv, PROBE_JSON)

        with (
            mock.patch.object(cs_proc, "require_tool", return_value="found/ffprobe"),
            mock.patch.object(cs_proc, "run_bounded", side_effect=run),
        ):
            facts = cs_clean_run.probe_clip(Path("c.mov"))
        self.assertEqual(facts.width, 8)
        argv = cs_probe.probe_argv("found/ffprobe", Path("c.mov"), demuxer="mp4")
        # Compare's clip probe is this same command line, so it runs under compare's bound.
        self.assertEqual(seen, [(argv, cs_compare_parts.COMPARE_MEMORY_LIMIT)])


class TitlesBoundTests(unittest.TestCase):
    def test_the_title_ocr_runs_under_its_bound_over_the_masked_frame(self) -> None:
        frame = np.zeros((4, 6, 3), np.uint8)
        source = ClipSource(Path("c.mp4"), "t", "T", 1, 0.0, 4.0, None)
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            with (
                mock.patch.object(cs_titles, "_grab", return_value=frame),
                mock.patch.object(
                    cs_titles.cs_proc, "run_bounded",
                    side_effect=lambda argv, _t, **_k: _done(argv, "HELLO"),
                ) as bounded,
            ):  # fmt: skip
                got = cs_titles._read_frame(source, 3, 1.0, ("ff", "tess"), scratch)
        self.assertEqual(got, "HELLO")
        argv, timeout = bounded.call_args.args
        self.assertEqual(argv, cs_titles.ocr_argv("tess", str(scratch / "ocr_03.png")))
        self.assertEqual(timeout, cs_titles.OCR_TIMEOUT_S)
        self.assertEqual(
            bounded.call_args.kwargs, {"memory_limit": cs_titles.OCR_MEMORY_LIMIT}
        )

    def test_the_title_ocr_argv_reads_the_whole_frame_to_stdout(self) -> None:
        self.assertEqual(
            cs_titles.ocr_argv("tess", "in.png"), ["tess", "in.png", "stdout"]
        )

    def test_the_title_frame_grab_runs_under_its_bound(self) -> None:
        frame = np.zeros((4, 6, 3), np.uint8)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "frame.png"

            def run(argv: Sequence[str], _t: float, **_k: Any) -> Any:
                out.write_bytes(b"png")
                return _done(argv)

            with (
                mock.patch.object(
                    cs_titles.cs_proc, "run_bounded", side_effect=run
                ) as bounded,
                mock.patch.object(cs_titles.cv2, "imread", return_value=frame),
            ):
                got = cs_titles._grab("ff", Path("c.mp4"), 1.25, out)
        self.assertIs(got, frame)
        argv, timeout = bounded.call_args.args
        self.assertEqual(argv, cs_titles.grab_argv("ff", Path("c.mp4"), 1.25, out))
        self.assertEqual(timeout, cs_titles.FRAME_TIMEOUT_S)
        self.assertEqual(
            bounded.call_args.kwargs, {"memory_limit": cs_titles.FRAME_MEMORY_LIMIT}
        )


class ProbeArgvTests(unittest.TestCase):
    def test_probe_runs_the_argv_probe_argv_builds(self) -> None:
        seen: list[list[str]] = []

        def run(argv: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            seen.append(list(argv))
            return _done(argv, PROBE_JSON)

        cs_probe.probe(Path("t.mkv"), runner=run)
        self.assertEqual(seen, [cs_probe.probe_argv("ffprobe", Path("t.mkv"))])

    def test_a_named_program_is_run_whatever_the_runner(self) -> None:
        seen: list[str] = []

        def run(argv: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            seen.append(argv[0])
            return _done(argv, PROBE_JSON)

        cs_probe.probe(Path("t.mkv"), runner=run, ffprobe="named/ffprobe")
        self.assertEqual(seen, ["named/ffprobe"])


#: ffprobe's JSON for a small clip with sound.
PROBE_JSON = (
    '{"format": {"duration": "1.0"}, "streams": ['
    '{"codec_type": "video", "width": 8, "height": 6, "r_frame_rate": "25/1"},'
    '{"codec_type": "audio"}]}'
)


if __name__ == "__main__":
    unittest.main()
