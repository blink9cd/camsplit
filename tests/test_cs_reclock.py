"""Tests for cs_reclock and the `reclock` command: re-running only stamp location and
clock reading on a tape's saved signals.json, preserving junk, cuts, and frame scores."""

from __future__ import annotations

import io
import math
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_analyze  # noqa: E402 - same bootstrap
import cs_clock  # noqa: E402 - same bootstrap
import cs_locate  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_reclock  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError, InputError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ClockReading, ProbeFacts, StampBox  # noqa: E402 - same bootstrap
from test_cs_analyze import (  # noqa: E402 - the shared fake stages, after bootstrap
    CLOCK_STEP,
    DURATION,
    FACTS,
    SETTINGS,
    AnalyzeCase,
    FakeStages,
)

VERSION = camsplit.__version__
NEW_BOX = (60, 410, 200, 50)
NEW_STAMP = StampBox(*NEW_BOX, level=210.0)
NEW_EPOCH = datetime(2003, 8, 12, 9, 0, 0)


class FakeReclockStages:
    """Fake probe, locate, and clock stages recording calls and writing a clock.log."""

    def __init__(
        self,
        *,
        facts: ProbeFacts = FACTS,
        box: StampBox | None = NEW_STAMP,
        write_log: bool = True,
        mutate_tape: bool = False,
    ) -> None:
        self.facts = facts
        self.box = box
        self.write_log = write_log
        self.mutate_tape = mutate_tape
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def probe(self, tape: Path) -> ProbeFacts:
        self.calls.append(("probe", (tape,)))
        return self.facts

    def locate(self, tape: Path, facts: ProbeFacts, scratch: Path) -> StampBox | None:
        self.calls.append(("locate", (tape, facts, scratch)))
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "locate_01.pgm").write_bytes(b"P5\n1 1\n255\n\x00")
        return self.box

    def clock(
        self, tape: Path, facts: ProbeFacts, box: StampBox, scratch: Path
    ) -> Sequence[ClockReading]:
        self.calls.append(("clock", (tape, facts, box, scratch)))
        if self.mutate_tape:
            tape.write_bytes(b"changed mid-run")
        if self.write_log:
            scratch.mkdir(parents=True, exist_ok=True)
            (scratch / cs_clock.LOG_NAME).write_text(
                "crops: 40\nreader: templates\n", encoding="utf-8", newline="\n"
            )
        steps = round(DURATION / CLOCK_STEP)
        return tuple(
            ClockReading(
                round(i * CLOCK_STEP, 6),
                NEW_EPOCH + timedelta(seconds=i * CLOCK_STEP),
                "",
            )
            for i in range(steps)
        )

    def stages(self) -> cs_reclock.ReclockStages:
        """These fakes as the ReclockStages cs_reclock.reclock runs."""
        return cs_reclock.ReclockStages(
            probe=self.probe, locate=self.locate, clock=self.clock
        )


class ReclockCase(AnalyzeCase):
    """AnalyzeCase with one fake analyze run already in its work folder."""

    def setUp(self) -> None:
        super().setUp()
        self.first_run = cs_analyze.analyze_tape(
            self.tape, self.work, SETTINGS, FakeStages().stages(), tool_version=VERSION
        )
        self.signals_path = self.first_run / cs_signals.SIGNALS_NAME
        self.saved = cs_signals.load_signals(self.signals_path)

    def reclock(
        self,
        fakes: FakeReclockStages | None = None,
        *,
        decide: DecideConfig = DecideConfig(),
        keep_clock_scratch: bool = False,
        tape: Path | None = None,
        work: Path | None = None,
    ) -> Path:
        """Run cs_reclock.reclock on the case's tape and signals."""
        used = FakeReclockStages() if fakes is None else fakes
        return cs_reclock.reclock(
            self.tape if tape is None else tape,
            self.signals_path,
            self.work if work is None else work,
            decide,
            used.stages(),
            tool_version=VERSION,
            keep_clock_scratch=keep_clock_scratch,
        )


class ReclockTests(ReclockCase):
    def test_preserves_non_clock_signals_and_replaces_stamp_and_clock(self) -> None:
        run = self.reclock()
        self.assertEqual(run, self.work / "family_tape_1" / "run-02")
        reclocked = cs_signals.load_signals(run / cs_signals.SIGNALS_NAME)
        self.assertEqual(reclocked.tape, self.saved.tape)
        self.assertEqual(reclocked.slug, self.saved.slug)
        self.assertEqual(reclocked.signals.duration, self.saved.signals.duration)
        self.assertEqual(reclocked.signals.step, self.saved.signals.step)
        self.assertEqual(reclocked.signals.junk, self.saved.signals.junk)
        self.assertEqual(reclocked.signals.cuts, self.saved.signals.cuts)
        self.assertEqual(reclocked.signals.frames, self.saved.signals.frames)
        self.assertEqual(reclocked.stamp_box, NEW_BOX)
        self.assertNotEqual(reclocked.signals.clock, self.saved.signals.clock)
        self.assertEqual(reclocked.signals.clock[0].stamp, NEW_EPOCH)

        plan = cs_plan.load_plan(run / cs_analyze.PLAN_NAME)
        self.assertEqual(plan.stamp_box, NEW_BOX)
        self.assertEqual(plan.clips[0].first_stamp, NEW_EPOCH.isoformat())
        self.assertFalse((run / "report.html").exists())

    def test_records_provenance_without_machine_paths_and_keeps_prior_run(self) -> None:
        before_sig = self.signals_path.read_bytes()
        before_plan = (self.first_run / cs_analyze.PLAN_NAME).read_bytes()
        run2 = self.reclock()
        run3 = self.reclock()
        self.assertEqual(run2, self.work / "family_tape_1" / "run-02")
        self.assertEqual(run3, self.work / "family_tape_1" / "run-03")
        self.assertEqual(self.signals_path.read_bytes(), before_sig)
        self.assertEqual(
            (self.first_run / cs_analyze.PLAN_NAME).read_bytes(), before_plan
        )

        reclocked = cs_signals.load_signals(run2 / cs_signals.SIGNALS_NAME)
        plan = cs_plan.load_plan(run2 / cs_analyze.PLAN_NAME)
        for settings in (reclocked.settings, plan.settings):
            self.assertEqual(settings[cs_reclock.RECLOCKED_FROM], "run-01/signals.json")
            self.assertEqual(settings["cut_detector"], SETTINGS.cut_detector)

    def test_no_stamp_found_skips_clock_and_writes_empty_clock(self) -> None:
        fakes = FakeReclockStages(box=None)
        run = self.reclock(fakes)
        self.assertEqual([name for name, _ in fakes.calls], ["probe", "locate"])
        reclocked = cs_signals.load_signals(run / cs_signals.SIGNALS_NAME)
        self.assertIsNone(reclocked.stamp_box)
        self.assertEqual(reclocked.signals.clock, ())
        self.assertFalse((run / cs_analyze.CLOCK_SCRATCH).exists())

    def test_temp_scratch_copies_clock_log_only(self) -> None:
        fakes = FakeReclockStages(write_log=True)
        run = self.reclock(fakes, keep_clock_scratch=False)
        scratch_dir = run / cs_analyze.CLOCK_SCRATCH
        self.assertTrue((scratch_dir / cs_clock.LOG_NAME).is_file())
        self.assertFalse((scratch_dir / "locate_01.pgm").exists())

    def test_temp_scratch_without_log_creates_no_clock_dir(self) -> None:
        fakes = FakeReclockStages(write_log=False)
        run = self.reclock(fakes, keep_clock_scratch=False)
        self.assertFalse((run / cs_analyze.CLOCK_SCRATCH).exists())

    def test_keep_clock_scratch_writes_directly_and_records_cache(self) -> None:
        run = self.reclock(keep_clock_scratch=True)
        scratch_dir = run / cs_analyze.CLOCK_SCRATCH
        self.assertTrue((scratch_dir / "locate_01.pgm").is_file())
        self.assertTrue((scratch_dir / cs_clock.LOG_NAME).is_file())
        caches = (self.work / cs_scratch.CACHES_FILE).read_text(encoding="utf-8")
        self.assertIn("family_tape_1/run-02/.scratch", caches)

    def test_decide_override_reaches_plan(self) -> None:
        decide = replace(DecideConfig(), min_gap_s=5.0)
        run = self.reclock(decide=decide)
        plan = cs_plan.load_plan(run / cs_analyze.PLAN_NAME)
        self.assertNotIn("gap", [b.kind for b in plan.boundaries])

    def test_tape_changed_mid_run_raises_input_changed_error(self) -> None:
        with self.assertRaises(InputChangedError):
            self.reclock(FakeReclockStages(mutate_tape=True))

    def test_wrong_tape_is_refused_before_making_run_folder(self) -> None:
        other_size = self.area / "inputs" / "other_size.mp4"
        other_size.write_bytes(b"different length bytes")
        with self.assertRaises(InputError) as caught:
            self.reclock(tape=other_size)
        self.assertIn("size differs", str(caught.exception))

        other_bytes = self.area / "inputs" / "other_bytes.mp4"
        other_bytes.write_bytes(b"X" * len(self.tape.read_bytes()))
        with self.assertRaises(InputError) as caught:
            self.reclock(tape=other_bytes)
        self.assertIn("opening bytes differ", str(caught.exception))

        with self.assertRaises(InputError) as caught:
            self.reclock(
                FakeReclockStages(facts=replace(FACTS, duration=DURATION + 2.0))
            )
        self.assertIn("duration differs", str(caught.exception))

        with self.assertRaises(InputError):
            self.reclock(FakeReclockStages(facts=replace(FACTS, fps=0.0)))
        with self.assertRaises(InputError):
            self.reclock(FakeReclockStages(facts=replace(FACTS, duration=math.nan)))

        self.assertEqual(
            sorted(p.name for p in (self.work / "family_tape_1").iterdir()), ["run-01"]
        )

    def test_refused_work_folders_make_no_output(self) -> None:
        with self.assertRaises(UsageError):
            self.reclock(work=self.area / "inputs" / "work")
        with self.assertRaises(UsageError):
            self.reclock(work=self.first_run)
        as_file = self.area / "work.txt"
        as_file.write_text("kept", encoding="utf-8", newline="\n")
        with self.assertRaises(UsageError):
            self.reclock(work=as_file)
        self.assertEqual(as_file.read_text(encoding="utf-8"), "kept")

    def test_default_stages_delegate_to_real_modules(self) -> None:
        stages = cs_reclock.default_stages()
        scratch = self.area / "scratch"
        with (
            mock.patch.object(cs_probe, "probe", return_value=FACTS) as m_probe,
            mock.patch.object(
                cs_locate, "locate_stamp", return_value=NEW_STAMP
            ) as m_loc,
            mock.patch.object(cs_clock, "read_clock", return_value=()) as m_clk,
        ):
            self.assertEqual(stages.probe(self.tape), FACTS)
            self.assertEqual(stages.locate(self.tape, FACTS, scratch), NEW_STAMP)
            self.assertEqual(stages.clock(self.tape, FACTS, NEW_STAMP, scratch), ())
        m_probe.assert_called_once_with(self.tape)
        m_loc.assert_called_once_with(self.tape, FACTS, scratch)
        m_clk.assert_called_once_with(self.tape, FACTS, NEW_STAMP, scratch)


class ReclockCliTests(ReclockCase):
    def main(self, *extra: str) -> tuple[int, str, str]:
        """Run `camsplit reclock` on the case's tape, signals, and work folder."""
        argv = [
            "reclock",
            "--input",
            str(self.tape),
            "--signals",
            str(self.signals_path),
            "--work",
            str(self.work),
            *extra,
        ]
        return _cli_case.run_main(argv)

    def test_help_lists_options_and_prerequisites(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            camsplit.main(["reclock", "--help"])
        self.assertEqual(caught.exception.code, 0)
        text = " ".join(out.getvalue().split())
        for token in (
            "--input",
            "--signals",
            "--work",
            "--keep-clock-scratch",
            "--min-gap",
            "ffprobe, and tesseract on PATH",
        ):
            self.assertIn(token, text)
        self.assertNotIn("(default: None)", text)

    def test_required_options_are_enforced(self) -> None:
        for argv in (
            ["reclock", "--signals", str(self.signals_path), "--work", str(self.work)],
            ["reclock", "--input", str(self.tape), "--work", str(self.work)],
            ["reclock", "--input", str(self.tape), "--signals", str(self.signals_path)],
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as caught:
                _cli_case.run_main(argv)
            self.assertEqual(caught.exception.code, 2)

    def test_missing_tool_exits_2_naming_it(self) -> None:
        with (
            mock.patch("shutil.which", return_value=None),
            mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()),
        ):
            code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("ffmpeg", err)

    def test_cli_runs_reclock_and_prints_run_folder(self) -> None:
        fakes = FakeReclockStages()
        with (
            mock.patch("shutil.which", return_value="/usr/bin/tool"),
            mock.patch.object(
                cs_reclock, "default_stages", return_value=fakes.stages()
            ),
        ):
            code, out, err = self.main("--min-gap", "5", "--keep-clock-scratch")
        run = self.work / "family_tape_1" / "run-02"
        self.assertEqual((code, err), (0, ""))
        self.assertIn(str(run), out)
        self.assertTrue((run / cs_analyze.CLOCK_SCRATCH / "locate_01.pgm").is_file())
        plan = cs_plan.load_plan(run / cs_analyze.PLAN_NAME)
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["min_gap_s"], 5.0)

    def test_missing_signals_file_exits_2(self) -> None:
        self.signals_path.unlink()
        with mock.patch("shutil.which", return_value="/usr/bin/tool"):
            code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn(str(self.signals_path), err)


if __name__ == "__main__":
    unittest.main()
