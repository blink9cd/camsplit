"""Tests for cd_job: split then categorize against the fake camsplit, and the record."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - in tests/; puts the dock and camsplit on sys.path
from dock_case import SLUG, SPLIT_STEPS, entry  # noqa: E402 - same

import cd_job  # noqa: E402 - on sys.path through dock_case
import cd_record  # noqa: E402 - on sys.path through dock_case
import cd_route  # noqa: E402 - on sys.path through dock_case

#: Seconds a stopped fake lingers before it exits.
LINGER = 0.2
#: Seconds a fake lingers when the runner must give up on it first.
STUCK = 5.0
# Each read where the host has it: the gate also type-checks as a Windows host.
if sys.platform == "win32":
    RUNS_AS_ROOT, KILLED = False, 0
else:
    RUNS_AS_ROOT, KILLED = os.geteuid() == 0, int(signal.SIGKILL)
#: The record line of the first record of the tape.
RECORD_LINE = f"record: {SLUG}/dock/run-01/"


class FinishedJobTest(dock_case.JobCase):
    """Split then categorize run to the end: the lines, the argv, and the record."""

    def test_an_all_dated_tape_prints_its_summary_and_record(self) -> None:
        self.script("split", self.cut())
        self.script("clean", self.cleaned())
        self.script("categorize", self.categorized([entry("a.mp4"), entry("b.mp4")]))
        outcome = self.job(cd_route.Routed(self.work, [], []))
        self.assertEqual(outcome.code, 0, outcome.err)
        self.assertEqual(outcome.err, "")
        lines = outcome.out.splitlines()
        self.assertEqual(lines[:2], list(SPLIT_STEPS))
        self.assertEqual(lines[-2:], ["clips 2 · dated 2 · look 0", RECORD_LINE])
        calls = self.calls()
        self.assertEqual([c[0] for c in calls], ["split", "clean", "categorize"])
        self.assertIn("--no-clean", calls[0])
        self.assertIn("--audio", calls[1])

    def test_clean_step_runs_between_split_and_categorize(self) -> None:
        cleaned = self.split_run / "clean"
        self.script("split", self.cut())
        self.script(
            "clean",
            {"stdout": [f"-> {cleaned}"], "files": {str(cleaned / "clip01.mp4"): "v"}},
        )
        self.script("categorize", self.categorized([entry("a.mp4")]))
        for mode, audio_flag in (("video+audio", "--audio"), ("video", "--no-audio")):
            with self.subTest(mode=mode):
                if self.log.exists():
                    self.log.unlink()
                routed = cd_route.Routed(self.work, [], [], clean=mode)
                outcome = self.job(routed)
                self.assertEqual(outcome.code, 0, outcome.err)
                calls = self.calls()
                self.assertEqual(
                    [c[0] for c in calls], ["split", "clean", "categorize"]
                )
                self.assertEqual(
                    calls[1],
                    [
                        "clean",
                        "--clips-dir",
                        str(self.split_run / "clips"),
                        audio_flag,
                    ],
                )
                self.assertIn(str(cleaned), calls[2])

    def test_clean_failure_or_missing_output_stops_job(self) -> None:
        self.script("split", self.cut())
        self.script("clean", {"exit": 1, "stderr": ["boom"]})
        routed = cd_route.Routed(self.work, [], [], clean="video")
        outcome = self.job(routed)
        self.assertEqual(outcome.code, 1)
        self.assertIn("clean: boom", outcome.err)
        self.script("clean", {"exit": 0, "stdout": ["no arrow here"]})
        outcome2 = self.job(routed)
        self.assertEqual(outcome2.code, 1)
        self.assertIn("clean: it named no clean folder", outcome2.err)

    def test_resume_skip_line_resolves_latest_clips_dir_and_continues(self) -> None:
        clips = self.split_run / "clips"
        clips_2 = self.split_run / "clips-2"
        clips.mkdir(parents=True)
        clips_2.mkdir(parents=True)
        (self.split_run / "thumbs").mkdir()
        (self.split_run / "clips-notnum").mkdir()
        (self.split_run / "splits-2.csv").write_text(
            "file\nclips-2/a.mp4\n", encoding="utf-8", newline="\n"
        )
        (clips_2 / "a.mp4").write_bytes(b"clip")
        (clips_2 / "._a.mp4").write_bytes(b"meta")
        self.script(
            "split",
            {"exit": 0, "stdout": [f"SKIP {self.tape} -> {self.split_run}"]},
        )
        self.script("categorize", self.categorized([entry("a.mp4")]))
        outcome = self.job(self.routed("--resume"))
        self.assertEqual(outcome.code, 0, outcome.err)
        self.assertIn(str(clips_2), self.calls()[1])
        # Generic SKIP line (different path text) and unreadable/empty run dirs
        self.assertIsNone(cd_job._latest_clips_dir(self.split_run / "missing"))
        empty_run = self.work / SLUG / "run-02"
        empty_run.mkdir(parents=True)
        (empty_run / "clips-link").symlink_to(clips_2)
        self.assertIsNone(cd_job._latest_clips_dir(empty_run))
        plain_run = self.work / SLUG / "run-03"
        (plain_run / "clips").mkdir(parents=True)
        (plain_run / "clips" / "b.mp4").write_bytes(b"clip")
        (plain_run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/b.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        found = cd_job._clips_folder(
            self.tape,
            cd_job.Finished(0, [f"SKIP other.mp4 -> {plain_run}"], []),
        )
        self.assertEqual(found, (plain_run / "clips", 1))

    def test_both_commands_get_their_inputs_and_settings(self) -> None:
        self.script("split", self.cut())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        routed = self.routed("--crf=20", categorize=["--link"])
        self.assertEqual(self.job(routed).code, 0)
        clips = self.split_run / "clips"
        self.assertEqual(
            self.calls(),
            [
                ["split", "--input", str(self.tape), "--work", str(self.work),
                 "--no-clean", "--progress-lines", "--crf=20"],
                ["categorize", "--clips-dir", str(clips),
                 "--plan", str(self.split_run / "plan.json"),
                 "--splits", str(self.split_run / "splits.csv"),
                 "--work", str(self.work), "--progress-lines", "--link"],
            ],
        )  # fmt: skip

    def test_each_progress_line_is_relayed_in_order_and_flushed(self) -> None:
        self.script("split", self.cut())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        events = self.job().events
        relayed = [*SPLIT_STEPS, "clips: clip 1 of 1"]
        starts = [events.index(f"write {line!r}") for line in relayed]
        self.assertEqual(starts, sorted(starts))
        for start in starts:
            self.assertEqual(events[start + 1 : start + 3], ["write '\\n'", "flush"])

    def test_failed_clips_are_a_finished_run_that_needs_a_look(self) -> None:
        failed = entry("b.mp4", ok=False, destination=None, reason="no transcript")
        self.script("split", self.cut())
        self.script("categorize", self.categorized([entry("a.mp4"), failed], code=1))
        outcome = self.job()
        self.assertEqual(outcome.code, 0, outcome.err)
        self.assertIn("clips 2 · dated 1 · look 1", outcome.out)
        record = cd_record.latest_record(self.work, self.tape)
        assert record is not None  # narrows: the job wrote one
        self.assertEqual(record["clips"][1]["outcome"], "failed")
        self.assertEqual(record["clips"][1]["why"], "no transcript")
        self.assertEqual(record["split_run"], f"{SLUG}/run-01")
        self.assertEqual(record["categorize_run"], "categorized/run-01")
        self.assertEqual(record["tape"], str(self.tape))

    def test_the_splits_file_naming_the_new_clips_is_the_one_passed(self) -> None:
        recut = self.cut(folder="clips-2", splits="splits-2.csv")
        recut["files"].update(self.cut()["files"])
        # Read in name order, an empty splits file and a folder name no clips at all.
        recut["files"][str(self.split_run / "splits-0.csv")] = ""
        os.makedirs(self.split_run / "splits-1.csv")
        self.script("split", recut)
        self.script("categorize", self.categorized([entry("a.mp4")]))
        self.assertEqual(self.job().code, 0)
        categorize = self.calls()[1]
        given = categorize[categorize.index("--splits") + 1]
        self.assertEqual(given, str(self.split_run / "splits-2.csv"))

    @unittest.skipIf(
        sys.platform == "win32", "Windows NTFS forbids '>' in folder names"
    )
    def test_work_folder_holding_arrow_delimiter_succeeds(self) -> None:
        self.work = self.root / "work -> two"
        self.work.mkdir()
        self.split_run = self.work / SLUG / "run-01"
        self.categorize_run = self.work / "categorized" / "run-01"
        self.script("split", self.cut())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        outcome = self.job()
        self.assertEqual(outcome.code, 0, outcome.err)
        self.assertIn("clips 1 · dated 1 · look 0", outcome.out)

    def test_clips_folder_fallback_when_ok_line_names_other_tape_spelling(self) -> None:
        clips = self.split_run / "clips"
        script = self.cut()
        script["stdout"] = [f"OK /other/tape.mp4 -> {clips} (1 clips)"]
        self.script("split", script)
        self.script("categorize", self.categorized([entry("a.mp4")]))
        self.assertEqual(self.job().code, 0)

    def test_symlinked_categorize_json_fails(self) -> None:
        secret = self.root / "secret.json"
        secret.write_bytes(b'{"clips": []}')
        self.categorize_run.mkdir(parents=True)
        (self.categorize_run / "categorize.json").symlink_to(secret)
        script = self.categorized([entry("a.mp4")])
        script["files"] = {}
        self.script("split", self.cut())
        self.script("categorize", script)
        outcome = self.job()
        self.assertEqual(outcome.code, 1)
        self.assertIn("cannot read", outcome.err)


class FailedJobTest(dock_case.JobCase):
    """A step that fails as a whole fails the job with its own reason."""

    def assert_failed(self, err: str, *, calls: int) -> None:
        """The job exits 1 with *err* alone on stderr, after *calls* commands ran."""
        outcome = self.job()
        self.assertEqual((outcome.code, outcome.err), (1, err + "\n"))
        self.assertEqual(len(self.calls()), calls)

    def test_a_split_failure_gives_its_fail_lines_reason(self) -> None:
        failing = [SPLIT_STEPS[0], f"FAIL {self.tape}: ffmpeg failed: disk full"]
        self.script("split", {"stdout": failing, "stderr": ["noise"], "exit": 1})
        self.assert_failed("split: ffmpeg failed: disk full", calls=1)

    def test_a_split_failure_without_a_fail_line_gives_its_last_error(self) -> None:
        self.script(
            "split",
            {
                "stdout": [SPLIT_STEPS[0]],
                "stderr": ["warning", "ffmpeg: not found"],
                "exit": 2,
            },
        )
        self.assert_failed("split: ffmpeg: not found", calls=1)

    def test_a_silent_split_failure_gives_its_exit_code(self) -> None:
        self.script("split", {"exit": 3})
        self.assert_failed("split: exited 3", calls=1)

    def test_an_ok_line_without_its_clip_count_names_no_clips_folder(self) -> None:
        clips = self.split_run / "clips"
        script = self.cut()
        script["stdout"] = [f"OK {self.tape} -> {clips}"]
        self.script("split", script)
        self.assert_failed("split: it named no clips folder", calls=1)

    def test_a_tape_split_into_no_clips_fails_saying_so(self) -> None:
        clips = self.split_run / "clips"
        script = self.cut()
        script["stdout"] = [*SPLIT_STEPS, f"OK {self.tape} -> {clips} (0 clips)"]
        self.script("split", script)
        self.assert_failed("split: no clips", calls=1)

    def test_a_split_naming_no_clips_folder_fails(self) -> None:
        self.script("split", {"stdout": list(SPLIT_STEPS)})
        self.assert_failed("split: it named no clips folder", calls=1)

    def test_a_clips_folder_no_splits_file_names_fails(self) -> None:
        script = self.cut()
        other = self.cut(folder="clips-2")["files"][str(self.split_run / "splits.csv")]
        script["files"][str(self.split_run / "splits.csv")] = other
        self.script("split", script)
        self.assert_failed(
            f"split: no splits file in {self.split_run} names clips", calls=1
        )

    def test_a_categorize_failure_gives_its_last_error(self) -> None:
        self.script("split", self.cut())
        self.script("categorize", {"stderr": ["ollama: not found"], "exit": 2})
        self.assert_failed("categorize: ollama: not found", calls=2)

    def test_a_categorize_run_with_no_total_line_fails(self) -> None:
        self.script("split", self.cut())
        self.script("categorize", {"stdout": ["clips: clip 1 of 1"]})
        self.assert_failed("categorize: exited 0", calls=2)

    def test_a_total_line_with_another_exit_code_fails(self) -> None:
        script = self.categorized([entry("a.mp4")], code=2)
        self.script("split", self.cut())
        self.script("categorize", script)
        self.assert_failed("categorize: exited 2", calls=2)

    def test_a_missing_categorize_record_fails(self) -> None:
        script = self.categorized([entry("a.mp4")])
        script["files"] = {}
        self.script("split", self.cut())
        self.script("categorize", script)
        path = self.categorize_run / "categorize.json"
        outcome = self.job()
        self.assertEqual(outcome.code, 1)
        self.assertTrue(outcome.err.startswith(f"categorize: cannot read {path}: "))

    def test_a_malformed_categorize_record_fails(self) -> None:
        script = self.categorized([entry("a.mp4")])
        script["files"] = {str(self.categorize_run / "categorize.json"): "[1]"}
        self.script("split", self.cut())
        self.script("categorize", script)
        self.assert_failed("categorize: categorize.json holds no clips list", calls=2)

    def test_a_run_folder_outside_the_work_folder_fails(self) -> None:
        elsewhere = self.root / "elsewhere"
        script = self.categorized([entry("a.mp4")])
        script["stdout"] = [f"1 clips: 1 passed, 0 failed -> {elsewhere}"]
        script["files"] = {str(elsewhere / "categorize.json"): '{"clips": []}'}
        self.script("split", self.cut())
        self.script("categorize", script)
        self.assert_failed(
            f"categorize: its run folder {elsewhere} is outside the work folder",
            calls=2,
        )

    def test_a_record_that_cannot_be_written_fails(self) -> None:
        self.script("split", self.cut())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        (self.work / SLUG).mkdir()
        (self.work / SLUG / "dock").write_bytes(b"in the way")
        outcome = self.job()
        self.assertEqual(outcome.code, 1)
        self.assertTrue(outcome.err.startswith("record: "), outcome.err)

    def test_a_python_that_cannot_start_fails(self) -> None:
        missing = self.root / "no-python"
        with mock.patch.object(sys, "executable", str(missing)):
            outcome = self.job()
        self.assertEqual(outcome.code, 1)
        self.assertTrue(outcome.err.startswith("split: cannot start: "), outcome.err)


class WorkFolderTest(dock_case.JobCase):
    """A work folder that is not set, missing, a file, or read-only runs nothing."""

    def assert_refused(self, routed: cd_route.Routed, err: str) -> None:
        """The job exits 2 with *err* and runs no command."""
        outcome = self.job(routed)
        self.assertEqual((outcome.code, outcome.err), (2, err + "\n"))
        self.assertEqual(self.calls(), [])

    def test_no_work_folder_is_refused(self) -> None:
        self.assert_refused(cd_route.Routed(None, [], []), "work folder: not set")

    def test_a_missing_work_folder_is_refused(self) -> None:
        missing = self.root / "missing"
        self.assert_refused(
            cd_route.Routed(missing, [], []), f"work folder: {missing} does not exist"
        )

    def test_a_file_is_refused(self) -> None:
        file = self.root / "file"
        file.write_bytes(b"x")
        self.assert_refused(
            cd_route.Routed(file, [], []), f"work folder: {file} is not a folder"
        )

    @unittest.skipIf(RUNS_AS_ROOT, "root writes through any mode")
    def test_a_read_only_folder_is_refused(self) -> None:
        if sys.platform == "win32":
            # Windows chmod(0o500) does not make a directory unwritable to os.access.
            with mock.patch.object(cd_job.os, "access", return_value=False):
                self.assert_refused(
                    self.routed(), f"work folder: {self.work} is not writable"
                )
            return
        self.work.chmod(0o500)
        self.addCleanup(self.work.chmod, 0o700)
        self.assert_refused(self.routed(), f"work folder: {self.work} is not writable")


class StopTest(dock_case.JobCase):
    """Stop's SIGINT mid-run: the runner waits for the child, then exits 130."""

    def setUp(self) -> None:
        """Hold Python's own Ctrl-C handler, whatever the test runner inherited."""
        super().setUp()
        previous = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, previous)

    def assert_stopped(self, outcome: dock_case.Outcome) -> None:
        """The job exited 130 and its last stderr line says it stopped.

        Only the last line: a SIGINT landing inside a finalizer makes Python print an
        "Exception ignored" note first, which is noise, not the job's reason.
        """
        self.assertEqual(outcome.code, 130)
        self.assertEqual(outcome.err.splitlines()[-1], "stopped")
        self.assertEqual(len(self.calls()), 1)

    @unittest.skipIf(sys.platform == "win32", "Stop's SIGINT to a process is POSIX's")
    def test_stop_mid_split_waits_and_exits_130(self) -> None:
        self.script(
            "split", {"stdout": [SPLIT_STEPS[0]], "interrupt": True, "sleep": LINGER}
        )
        outcome = self.job()
        self.assert_stopped(outcome)
        self.assertEqual(outcome.out, SPLIT_STEPS[0] + "\n")

    @unittest.skipIf(sys.platform == "win32", "Stop's SIGINT to a process is POSIX's")
    def test_a_child_that_outlasts_the_stop_wait_is_killed(self) -> None:
        self.script("split", {"interrupt": True, "sleep": STUCK})
        started = time.monotonic()
        with mock.patch.object(cd_job, "STOP_WAIT_SECONDS", LINGER):
            outcome = self.job()
        # Killed, not waited out: the fake would sleep STUCK seconds before exiting.
        self.assertLess(time.monotonic() - started, STUCK / 2)
        self.assert_stopped(outcome)

    def test_stop_while_the_output_reader_starts_still_reaps_the_child(self) -> None:
        self.script("split", {"stdout": [SPLIT_STEPS[0]]})

        class Interrupted(threading.Thread):
            """A reader thread whose start is interrupted by Stop's SIGINT."""

            def start(self) -> None:
                raise KeyboardInterrupt

        with mock.patch.object(cd_job.threading, "Thread", Interrupted):
            outcome = self.job()
        self.assert_stopped(outcome)

    def test_stop_kills_a_child_that_outlasts_wait_on_interrupt(self) -> None:
        self.script("split", {"close_stdout": True, "sleep": STUCK})

        class Interrupted(threading.Thread):
            """A reader thread whose start is interrupted by Stop's SIGINT."""

            def start(self) -> None:
                raise KeyboardInterrupt

        started = time.monotonic()
        with (
            mock.patch.object(cd_job.threading, "Thread", Interrupted),
            mock.patch.object(cd_job, "STOP_WAIT_SECONDS", LINGER),
        ):
            outcome = self.job()
        self.assertLess(time.monotonic() - started, STUCK / 2)
        self.assertEqual(outcome.code, 130)
        self.assertEqual(outcome.err.splitlines()[-1], "stopped")

    def test_stop_between_the_steps_exits_130(self) -> None:
        self.script("split", self.cut())
        with mock.patch.object(cd_job, "run_categorize", side_effect=KeyboardInterrupt):
            outcome = self.job()
        self.assertEqual((outcome.code, outcome.err), (130, "stopped\n"))


class ReapTest(dock_case.JobCase):
    """A child that closes its output but does not exit is killed after the reap wait."""

    def test_reap_kills_a_lingering_child_after_timeout(self) -> None:
        proc = mock.Mock()
        proc.wait.side_effect = [subprocess.TimeoutExpired(["split"], LINGER), 1]
        self.assertEqual(cd_job._reap(proc), 1)
        proc.kill.assert_called_once_with()

    @unittest.skipIf(sys.platform == "win32", "a killed process's code is POSIX's")
    def test_a_lingering_split_is_killed_and_fails(self) -> None:
        self.script("split", {"close_stdout": True, "sleep": STUCK})
        with mock.patch.object(cd_job, "REAP_SECONDS", LINGER):
            outcome = self.job()
        self.assertEqual(outcome.code, 1)
        self.assertEqual(outcome.err, f"split: exited -{KILLED}\n")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
