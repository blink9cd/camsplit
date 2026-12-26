"""Tests for cs_synth_write and `camsplit synth`: encoding through a fake or live ffmpeg,
publishing without overwrite, the encoder's lifetime, and the frame and sample grids
agreeing in a live tape."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth_write  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import (  # noqa: E402 - import follows the sys.path bootstrap above
    MissingToolError,
    ProcessError,
    UsageError,
)
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above

W, H, FPS = 160, 120, 30000 / 1001
TWO_SEGMENTS = (
    Segment("rec", 1.0, datetime(2000, 1, 1, 10, 0, 0), 0),
    Segment("snow", 0.5),
)
ONE_REC = (Segment("rec", 1.5, datetime(2000, 1, 1, 10), 0),)
# The bound a timing test states, and the slack its measured run is allowed past it.
SHORT_TIMEOUT_S, SLACK_S = 1.0, 0.6

# A fake ffmpeg that drains its stdin, then writes its last argument (the output file,
# named with ffmpeg's file: protocol).
DRAIN_AND_WRITE = (
    "import sys\nsys.stdin.buffer.read()\n"
    "open(sys.argv[-1].removeprefix('file:'), 'wb').write(b'video')\n"
)


def _fake_writing(also: Path, content: bytes) -> str:
    """A fake ffmpeg that drains stdin, writes its output, and then creates `also`.

    `also` stands for another program claiming the target name while camsplit encodes.
    """
    return DRAIN_AND_WRITE + f"open({str(also)!r}, 'wb').write({content!r})\n"


def _kill_recorded(pid_file: Path) -> None:
    """Kill the process whose id `pid_file` holds, if the file was written and it lives."""
    if pid_file.is_file():
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGTERM)


class FakeFfmpegCase(unittest.TestCase):
    """A temporary folder whose bin/ is the whole PATH, so no host ffmpeg can run."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"PATH": str(self.bin)}))
        self.enterContext(mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()))
        self.out = self.tmp / "tape.mp4"
        self.truth = self.tmp / "tape.truth.json"

    def _fake(self, body: str) -> None:
        _fakes.write_fake_tool(self.bin, "ffmpeg", body)

    def _write(self, recipe: tuple[Segment, ...] = TWO_SEGMENTS, **kw: Any) -> Path:
        kw.setdefault("width", W)
        return cs_synth_write.write_tape(self.out, recipe, height=H, **kw)


class WriteTapeFakeTests(FakeFfmpegCase):
    def test_success_writes_tape_and_truth(self) -> None:
        self._fake(DRAIN_AND_WRITE)
        self.assertEqual(self._write(), self.out)
        self.assertEqual(self.out.read_bytes(), b"video")
        truth = json.loads(self.truth.read_text("utf-8"))
        self.assertEqual(truth, cs_synth.truth_of(TWO_SEGMENTS))
        self.assertEqual(
            sorted(p.name for p in self.tmp.iterdir()),
            ["bin", "tape.mp4", "tape.truth.json"],
        )

    def test_the_audio_input_and_the_output_are_named_as_local_files(self) -> None:
        log = self.tmp / "argv.json"
        logging = f"import json\nopen({str(log)!r}, 'w').write(json.dumps(sys.argv))\n"
        self._fake(DRAIN_AND_WRITE + logging)
        self._write()
        argv = json.loads(log.read_text("utf-8"))
        inputs = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-i"]
        self.assertEqual(inputs[0], "pipe:0")
        self.assertRegex(inputs[1], r"^file:.*audio\.wav$")
        self.assertRegex(argv[-1], r"^file:.*tape\.mp4$")

    def test_existing_out_is_refused(self) -> None:
        self.out.write_bytes(b"keep")
        with self.assertRaisesRegex(UsageError, "exists"):
            self._write()
        self.assertEqual(self.out.read_bytes(), b"keep")

    def test_existing_truth_is_refused(self) -> None:
        self.truth.write_bytes(b"{}")
        with self.assertRaisesRegex(UsageError, "exists"):
            self._write()

    def test_an_out_in_a_missing_folder_is_refused_and_no_folder_made(self) -> None:
        self.out = self.tmp / "absent" / "tape.mp4"
        self._fake(DRAIN_AND_WRITE)
        with self.assertRaisesRegex(UsageError, "absent"):
            self._write()
        self.assertFalse((self.tmp / "absent").exists())

    def test_an_out_whose_folder_is_a_file_is_refused(self) -> None:
        (self.tmp / "plain").write_bytes(b"keep")
        self.out = self.tmp / "plain" / "tape.mp4"
        with self.assertRaisesRegex(UsageError, "plain"):
            self._write()
        self.assertEqual((self.tmp / "plain").read_bytes(), b"keep")

    def test_odd_size_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "even"):
            self._write(width=161)

    def test_a_side_over_the_cap_is_refused_naming_it(self) -> None:
        self.assertEqual(cs_synth_write.MAX_SIDE_PX, 8192)
        over = cs_synth_write.MAX_SIDE_PX + 2
        for width, height in ((over, H), (W, over)):
            with (
                self.subTest(width=width, height=height),
                self.assertRaisesRegex(UsageError, "at most 8192"),
            ):
                cs_synth_write.write_tape(
                    self.out, TWO_SEGMENTS, width=width, height=height
                )

    def test_a_side_at_the_cap_is_allowed(self) -> None:
        cap = cs_synth_write.MAX_SIDE_PX
        self.assertEqual(cs_synth_write._check_target(self.out, cap, cap), self.truth)

    def test_a_negative_seed_is_refused_before_any_work(self) -> None:
        with self.assertRaisesRegex(UsageError, "seed must not be negative, not -1"):
            self._write(seed=-1)

    def test_missing_ffmpeg(self) -> None:
        with self.assertRaisesRegex(MissingToolError, "ffmpeg"):
            self._write()

    def test_nonzero_exit_is_process_error(self) -> None:
        self._fake(
            "import sys\nsys.stdin.buffer.read()\nsys.stderr.write('bad')\n"
            "sys.exit(3)\n"
        )
        with self.assertRaisesRegex(ProcessError, "exited 3: bad"):
            self._write()
        self.assertFalse(self.out.exists())

    def test_early_exit_breaks_the_pipe(self) -> None:
        self._fake("import sys\nsys.exit(1)\n")
        with self.assertRaisesRegex(ProcessError, "exited 1"):
            self._write()

    def test_an_encoder_flooding_stderr_is_not_misreported_as_a_timeout(self) -> None:
        # Undrained, the encoder blocks on a full stderr pipe, the frames back up behind
        # it, and the watchdog kills it at the deadline.
        self._fake(
            "import sys\nsys.stderr.write('x' * (1 << 20) + 'END')\nsys.stderr.flush()\n"
            "sys.stdin.buffer.read()\nsys.exit(3)\n"
        )
        with (
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_BASE_S", 5.0),
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_PER_FRAME_S", 0.0),
            self.assertRaises(ProcessError) as caught,
        ):
            self._write()
        self.assertIn("exited 3", str(caught.exception))
        self.assertTrue(str(caught.exception).endswith("END"))

    def test_a_grandchild_holding_stderr_cannot_stretch_the_timeout(self) -> None:
        # The encoder leaves a grandchild holding its stderr open, then hangs. The
        # watchdog kills the encoder at the deadline; nothing may then wait out the
        # grandchild for a second full timeout.
        pid_file = self.tmp / "grandchild.pid"
        self.addCleanup(_kill_recorded, pid_file)
        self._fake(
            "import subprocess, sys, time\n"
            "kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'],"
            " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)\n"
            f"open({str(pid_file)!r}, 'w').write(str(kid.pid))\n"
            "sys.stdin.buffer.read()\ntime.sleep(30)\n"
        )
        started = time.monotonic()
        with (
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_BASE_S", SHORT_TIMEOUT_S),
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_PER_FRAME_S", 0.0),
            self.assertRaisesRegex(ProcessError, "timed out"),
        ):
            self._write()
        self.assertLess(time.monotonic() - started, SHORT_TIMEOUT_S + SLACK_S)

    def test_timeout_kills_the_encoder(self) -> None:
        self._fake("import time\ntime.sleep(30)\n")
        with (
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_BASE_S", 0.5),
            mock.patch.object(cs_synth_write, "ENCODE_TIMEOUT_PER_FRAME_S", 0.0),
            self.assertRaisesRegex(ProcessError, "timed out"),
        ):
            self._write()


class PublishTests(FakeFfmpegCase):
    def test_tape_claimed_during_encode_is_not_overwritten(self) -> None:
        self._fake(_fake_writing(self.out, b"keep"))
        with self.assertRaisesRegex(UsageError, "exists"):
            self._write(ONE_REC)
        self.assertEqual(self.out.read_bytes(), b"keep")

    def test_truth_claimed_during_encode_leaves_no_tape(self) -> None:
        self._fake(_fake_writing(self.truth, b"keep"))
        with self.assertRaisesRegex(UsageError, "exists"):
            self._write(ONE_REC)
        self.assertEqual(self.truth.read_bytes(), b"keep")
        self.assertFalse(self.out.exists())

    def test_failed_truth_write_leaves_no_tape(self) -> None:
        self._fake(_fake_writing(self.tmp / "unused", b""))
        with (
            mock.patch.object(
                cs_synth_write.json, "dump", side_effect=OSError("disk full")
            ),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            self._write(ONE_REC)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["bin", "unused"])

    def _no_hard_links(self) -> None:
        """Make os.link fail as on a volume without hard links (exFAT, FAT)."""
        eperm = OSError(errno.EPERM, "Operation not permitted")
        self.enterContext(mock.patch.object(os, "link", side_effect=eperm))

    def test_without_hard_links_both_files_are_copied_exclusively(self) -> None:
        self._fake(DRAIN_AND_WRITE)
        self._no_hard_links()
        self._write()
        self.assertEqual(self.out.read_bytes(), b"video")
        truth = json.loads(self.truth.read_text("utf-8"))
        self.assertEqual(truth, cs_synth.truth_of(TWO_SEGMENTS))
        self.assertEqual(
            sorted(p.name for p in self.tmp.iterdir()),
            ["bin", "tape.mp4", "tape.truth.json"],
        )

    def test_without_hard_links_a_claimed_name_is_not_overwritten(self) -> None:
        self._fake(_fake_writing(self.out, b"keep"))
        self._no_hard_links()
        with self.assertRaisesRegex(UsageError, "exists"):
            self._write(ONE_REC)
        self.assertEqual(self.out.read_bytes(), b"keep")

    def test_publish_always_removes_the_temp(self) -> None:
        for taken in (False, True):
            with self.subTest(taken=taken):
                tmp = self.tmp / "work.tmp"
                target = self.tmp / f"final-{taken}.bin"
                tmp.write_bytes(b"data")
                if taken:
                    target.write_bytes(b"keep")
                    with self.assertRaises(UsageError):
                        cs_synth_write._publish(tmp, target)
                else:
                    cs_synth_write._publish(tmp, target)
                self.assertFalse(tmp.exists())
                self.assertEqual(target.read_bytes(), b"keep" if taken else b"data")

    def test_out_without_suffix_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "suffix"):
            cs_synth_write.write_tape(self.tmp / "tape", ONE_REC, width=W, height=H)


class EncoderLifetimeTests(unittest.TestCase):
    def test_render_error_mid_feed_leaves_no_live_child(self) -> None:
        started: list[subprocess.Popen[bytes]] = []
        real_popen = subprocess.Popen

        def _recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
            proc: subprocess.Popen[bytes] = real_popen(*args, **kwargs)
            started.append(proc)
            return proc

        def _frames() -> Iterator[bytes]:
            yield b"\0" * 16
            raise RuntimeError("render failed")

        with tempfile.TemporaryDirectory() as tmp:
            # Reads stdin to its end, so it would live as long as the pipe stays open.
            fake = _fakes.write_fake_tool(
                Path(tmp), "ffmpeg", "import sys\nsys.stdin.buffer.read()\n"
            )
            with (
                mock.patch.object(cs_synth_write.subprocess, "Popen", _recording_popen),
                self.assertRaisesRegex(RuntimeError, "render failed"),
            ):
                cs_synth_write._encode([str(fake)], _frames(), 60.0)
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll())


@unittest.skipIf(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    "ffmpeg and ffprobe are needed for a live tape",
)
class WriteTapeLiveTests(unittest.TestCase):
    def test_live_tape_has_the_recipes_duration_and_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(out, TWO_SEGMENTS, width=W, height=H)
            facts = cs_probe.probe(out)
        self.assertLessEqual(abs(facts.duration - 1.5), 1 / FPS)
        self.assertTrue(facts.has_audio)
        self.assertEqual((facts.width, facts.height), (W, H))

    def test_every_rendered_frame_reaches_the_tape(self) -> None:
        # 1.5 s at 29.97 fps rounds up to 45 frames; -shortest must not drop the last.
        expected = sum(cs_synth.frame_counts(ONE_REC, FPS))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(out, ONE_REC, width=W, height=H)
            counted = _count_video_frames(out)
            truth = json.loads(out.with_suffix(".truth.json").read_text("utf-8"))
        self.assertEqual(expected, 45)
        self.assertEqual(counted, expected)
        self.assertEqual(truth["segments"][0]["frames"], expected)


def _count_video_frames(path: Path) -> int:
    """Decode the tape's video stream with ffprobe and return how many frames it holds."""
    argv = [
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path),
    ]  # fmt: skip
    # cs_proc.run, the bounded seam production uses: it kills the whole process tree on
    # expiry and raises ProcessError on a nonzero exit.
    return int(cs_proc.run(argv, cs_probe.PROBE_TIMEOUT_S).stdout.strip())


class SynthCommandTests(unittest.TestCase):
    def test_synth_writes_the_default_recipe(self) -> None:
        out = Path("t.mp4")
        with (
            mock.patch.object(cs_synth_write, "write_tape", return_value=out) as wt,
            redirect_stdout(io.StringIO()) as printed,
        ):
            code = camsplit.main(["synth", "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertIn(str(out), printed.getvalue())
        wt.assert_called_once_with(
            out, cs_synth.DEFAULT_RECIPE, width=720, height=480, seed=7
        )

    def test_synth_parses_a_given_recipe(self) -> None:
        recipe = '[{"kind": "blue", "seconds": 2}]'
        argv = ["synth", "--out", "x.mp4", "--recipe", recipe]
        argv += ["--width", "160", "--height", "120", "--seed", "3"]
        with (
            mock.patch.object(cs_synth_write, "write_tape") as wt,
            redirect_stdout(io.StringIO()),
        ):
            camsplit.main(argv)
        wt.assert_called_once_with(
            Path("x.mp4"), (Segment("blue", 2.0),), width=160, height=120, seed=3
        )

    def test_synth_bad_recipe_exits_2(self) -> None:
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            code = camsplit.main(["synth", "--out", "x.mp4", "--recipe", "[]"])
        self.assertEqual(code, 2)

    def test_synth_into_a_missing_folder_exits_2_naming_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "absent" / "demo.mp4"
            code, _, err = _cli_case.run_main(["synth", "--out", str(out)])
            made = out.parent.exists()
        self.assertEqual(code, 2)
        self.assertIn(str(out.parent), err)
        self.assertFalse(made)

    def test_a_negative_or_unwhole_seed_exits_2_naming_the_rule(self) -> None:
        for seed in ("-1", "1.5", "x"):
            with (
                self.subTest(seed=seed),
                mock.patch.object(cs_synth_write, "write_tape") as wt,
            ):
                with self.assertRaises(SystemExit) as caught:
                    _cli_case.run_main(["synth", "--out", "x.mp4", "--seed", seed])
                self.assertEqual(caught.exception.code, 2)
                wt.assert_not_called()

    def test_the_seed_rule_is_stated_in_the_error(self) -> None:
        err = io.StringIO()
        with (
            mock.patch.object(cs_synth_write, "write_tape"),
            redirect_stderr(err),
            self.assertRaises(SystemExit),
        ):
            camsplit.main(["synth", "--out", "x.mp4", "--seed", "-1"])
        self.assertIn(
            "--seed: must be a non-negative integer, not '-1'", err.getvalue()
        )

    def test_a_seed_of_zero_is_allowed(self) -> None:
        with (
            mock.patch.object(cs_synth_write, "write_tape") as wt,
            redirect_stdout(io.StringIO()),
        ):
            camsplit.main(["synth", "--out", "x.mp4", "--seed", "0"])
        self.assertEqual(wt.call_args.kwargs["seed"], 0)

    def test_synth_help_states_each_limit(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["synth", "--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("frame width, even, at most 8192", text)
        self.assertIn("frame height, even, at most 8192", text)
        self.assertIn("at most 86400 s in all", text)
        self.assertIn("seed for snow and noise, a whole number of 0 or more", text)

    def test_synth_help_states_the_ffmpeg_prerequisite(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["synth", "--help"])
        self.assertIn("ffmpeg", out.getvalue().split("(default: 7)")[-1])


if __name__ == "__main__":
    unittest.main()
