"""Tests for the `evaluate` command: its output, its exit codes, and a live evaluation."""

from __future__ import annotations

import dataclasses
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import _fakes  # noqa: E402 - same bootstrap
import camsplit  # noqa: E402 - same bootstrap
import cs_area  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_evaluate  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_synth  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError  # noqa: E402 - same bootstrap
from cs_evaluate import Evaluation, HandResult, Located, Score  # noqa: E402 - same bootstrap
from cs_truth import Entry, TruthResult, TruthScore  # noqa: E402 - same bootstrap

run_main = _cli_case.run_main
#: A live hand clip must be located within this of where it was cut.
LIVE_LOCATE_TOLERANCE_S = 0.25


class EvaluateCliCase(_fakes.FakeToolsCase):
    """A tape and hand clips under inputs/, a plan under work/, evaluate replaced."""

    def setUp(self) -> None:
        super().setUp()
        for tool in ("ffmpeg", "ffprobe"):
            self._fake(tool, "pass\n")
        inputs = self.tmp / "area" / "inputs"
        self.hand = inputs / "hand"
        self.hand.mkdir(parents=True)
        self.tape = inputs / "tape.mp4"
        self.tape.write_bytes(b"tape")
        for name in ("1.mp4", "2.mp4"):
            (self.hand / name).write_bytes(b"clip")
        self.plan = self.tmp / "area" / "work" / "tape" / "run-01" / "plan.json"
        self.plan.parent.mkdir(parents=True)
        self.plan.write_bytes(b"{}")
        self.located = [
            Located("1.mp4", 1.5, 12.5, 0.5),
            Located("2.mp4", 14.5, 20.0, 0.25),
        ]
        self.result = Score(1.0, (0,), (), 1, 1)
        # A reviewed boundary list in a folder beside the inputs folder, never inside it.
        self.truth = self.tmp / "area" / "reviewed" / "tape.boundaries.json"
        self.truth.parent.mkdir()
        self.truth.write_bytes(b"{}")
        entries = (Entry(4.0, 4.0, "real", "self", ""),)
        self.truth_result = TruthResult(
            "tape.boundaries.json", entries, TruthScore(0.0, 1, (), (0,), 1, 0, 2)
        )
        self.calls: list[tuple[Path, Path, float, Path | None, Path | None]] = []
        self.error: Exception | None = None
        self.enterContext(
            mock.patch.object(cs_evaluate, "evaluate", self._fake_evaluate)
        )

    def _fake_evaluate(
        self,
        tape: Path,
        plan: Path,
        tolerance: float,
        *,
        hand_dir: Path | None = None,
        truth_path: Path | None = None,
    ) -> Evaluation:
        """Record the call; raise `self.error` if set, else return the canned result."""
        self.calls.append((tape, plan, tolerance, hand_dir, truth_path))
        if self.error is not None:
            raise self.error
        reference = ((12.5, 14.5),)
        hand = HandResult(self.result, tuple(self.located), reference)
        return Evaluation(
            hand if hand_dir is not None else None,
            self.truth_result if truth_path is not None else None,
        )

    def run_evaluate(self, *extra: str, hand: bool = True) -> tuple[int, str, str]:
        """Run `evaluate` on this case's tape and plan, its hand clips when `hand`."""
        given = ["--hand-dir", str(self.hand)] if hand else []
        return run_main(
            ["evaluate", "--input", str(self.tape), *given, "--plan", str(self.plan),
             *extra]
        )  # fmt: skip

    def written(self, name: str = "evaluate.json") -> dict[str, Any]:
        """The evaluate document `name` beside the plan."""
        doc: dict[str, Any] = json.loads(
            (self.plan.parent / name).read_text(encoding="utf-8")
        )
        return doc


class EvaluateCliTests(EvaluateCliCase):
    def test_a_full_recall_prints_the_result_writes_it_and_exits_0(self) -> None:
        code, out, _ = self.run_evaluate()
        self.assertEqual(code, 0)
        self.assertEqual(self.calls, [(self.tape, self.plan, 1.0, self.hand, None)])
        self.assertIn("located 1.mp4 at 1.500-12.500 s (error 0.50)", out)
        self.assertIn("recall 1.00 (1 of 1 reference cuts matched)", out)
        self.assertIn("extra boundaries: 1 (1 inside the hand-split span)", out)
        self.assertIn(f"wrote {self.plan.parent / 'evaluate.json'}", out)
        doc = self.written()
        self.assertEqual(
            (doc["recall"], doc["passed"], doc["truth"]), (1.0, True, None)
        )
        self.assertEqual((doc["hand"]["extra"], doc["hand"]["extra_inside"]), (1, 1))
        self.assertEqual(doc["tool_version"], camsplit.__version__)

    def test_a_recall_below_the_minimum_exits_1_and_names_the_miss(self) -> None:
        self.result = Score(0.0, (), (0,), 0, 0)
        code, out, _ = self.run_evaluate("--min-recall", "0.5", "--tolerance", "2")
        self.assertEqual(code, 1)
        self.assertEqual(self.calls[0][2], 2.0)
        self.assertIn("missed reference cut at 12.500-14.500 s", out)
        self.assertFalse(self.written()["passed"])

    def test_a_second_run_writes_the_next_free_name(self) -> None:
        self.run_evaluate()
        self.run_evaluate()
        self.assertTrue((self.plan.parent / "evaluate-2.json").is_file())

    def test_a_plan_inside_an_input_folder_exits_2_untouched(self) -> None:
        self.plan = self.tape.parent / "plan.json"
        code, _, err = self.run_evaluate()
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])

    def test_a_plan_inside_the_hand_folder_exits_2_untouched(self) -> None:
        # A hand folder outside any inputs folder is still an input folder, read only.
        self.hand = self.tmp / "hand"
        shutil.copytree(self.tape.parent / "hand", self.hand)
        self.plan = self.hand / "plan.json"
        code, _, err = self.run_evaluate()
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])

    def test_a_missing_ffprobe_exits_2_naming_it(self) -> None:
        self._remove_fake("ffprobe")
        code, _, err = self.run_evaluate()
        self.assertEqual(code, 2)
        self.assertIn("ffprobe", err)
        self.assertEqual(self.calls, [])

    def test_a_changed_input_exits_1_and_writes_nothing(self) -> None:
        self.error = InputChangedError("input changed during the run: x")
        code, _, err = self.run_evaluate()
        self.assertEqual(code, 1)
        self.assertIn("changed", err)
        self.assertFalse((self.plan.parent / "evaluate.json").exists())

    def test_bad_option_values_are_usage_errors(self) -> None:
        for extra in (["--tolerance", "-1"], ["--min-recall", "1.5"]):
            with self.subTest(extra=extra):
                with (
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as caught,
                ):
                    self.run_evaluate(*extra)
                self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.calls, [])

    def test_a_list_alone_prints_its_block_and_gates_on_its_recall(self) -> None:
        code, out, _ = self.run_evaluate(
            "--truth", str(self.truth), "--min-recall", "0.5", hand=False
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, [(self.tape, self.plan, 1.0, None, self.truth)])
        self.assertIn("truth list tape.boundaries.json: recall 0.00", out)
        self.assertIn("missed real entry at 4.000-4.000 s", out)
        self.assertIn("false boundaries: 1, doubtful: 0, unjudged: 2", out)
        self.assertNotIn("located", out)
        doc = self.written()
        self.assertEqual((doc["schema"], doc["hand"]), (2, None))
        self.assertEqual((doc["truth"]["recall"], doc["passed"]), (0.0, False))

    def test_both_report_both_and_the_list_recall_gates(self) -> None:
        # The hand recall is 1.0 and the list's 0.0: the list's decides the exit.
        code, out, _ = self.run_evaluate("--truth", str(self.truth))
        self.assertEqual(code, 1)
        self.assertIn("recall 1.00 (1 of 1 reference cuts matched)", out)
        self.assertIn("truth list tape.boundaries.json: recall 0.00", out)
        doc = self.written()
        self.assertEqual((doc["hand"]["recall"], doc["recall"]), (1.0, 0.0))

    def test_neither_a_hand_folder_nor_a_list_is_a_usage_error(self) -> None:
        with (
            redirect_stderr(io.StringIO()) as err,
            self.assertRaises(SystemExit) as caught,
        ):
            camsplit.main(
                ["evaluate", "--input", str(self.tape), "--plan", str(self.plan)]
            )
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("give --hand-dir, --truth, or both", err.getvalue())
        self.assertEqual(self.calls, [])

    def test_a_plan_inside_the_lists_folder_exits_2_untouched(self) -> None:
        self.plan = self.truth.parent / "plan.json"
        code, _, err = self.run_evaluate("--truth", str(self.truth), hand=False)
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])

    def test_help_shows_each_default(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["evaluate", "--help"])
        text = " ".join(out.getvalue().split())
        for option in ("--input", "--hand-dir", "--truth", "--plan"):
            self.assertIn(option, text)
        self.assertIn(f"(default: {cs_evaluate.DEFAULT_TOLERANCE_S})", text)
        self.assertIn(f"(default: {cs_evaluate.DEFAULT_MIN_RECALL})", text)


def _hand_plan(plan: cs_plan.Plan, truth: dict[str, object]) -> cs_plan.Plan:
    """A coarser hand split: the truth's clips with the first two merged."""
    clips = truth["clips"]
    assert isinstance(clips, list)
    spans = [(clips[0]["start"], clips[1]["end"])]
    spans += [(c["start"], c["end"]) for c in clips[2:]]
    hand = tuple(
        cs_plan.PlanClip(n, start, end, (), None)
        for n, (start, end) in enumerate(spans, start=1)
    )
    return dataclasses.replace(plan, clips=hand)


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in _cli_case.TOOLS),
    "ffmpeg, ffprobe and tesseract are needed for a live evaluate",
)
class EvaluateLiveTests(unittest.TestCase):
    # One synthetic tape, analyzed, hand-cut, and evaluated once, serves every assertion.
    code: int
    doc: dict[str, Any]
    hand_starts: list[float]
    unchanged: bool

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            area = Path(tmp) / "area"
            tape = area / "inputs" / "demo.mp4"
            tape.parent.mkdir(parents=True)
            cs_synth_write.write_tape(
                tape, cs_synth.DEFAULT_RECIPE, width=720, height=480
            )
            with (
                mock.patch.object(cs_scratch, "LIVE_FSTAB", None),
                redirect_stdout(io.StringIO()),
            ):
                camsplit.main(["analyze", "--input", str(tape)])
            plan_path = area / "work" / "demo" / "run-01" / "plan.json"
            hand = cls._cut_by_hand(tape, plan_path, Path(tmp) / "handwork")
            watched = [tape, *sorted(hand.iterdir())]
            before = [cs_area.fingerprint(p) for p in watched]
            with redirect_stdout(io.StringIO()):
                cls.code = camsplit.main(
                    ["evaluate", "--input", str(tape), "--hand-dir", str(hand),
                     "--plan", str(plan_path)]
                )  # fmt: skip
            cls.doc = json.loads(
                (plan_path.parent / "evaluate.json").read_text(encoding="utf-8")
            )
            cls.unchanged = [cs_area.fingerprint(p) for p in watched] == before

    @classmethod
    def _cut_by_hand(cls, tape: Path, plan_path: Path, work: Path) -> Path:
        """Cut the coarse hand plan into `work`, copy the clips into inputs/hand/."""
        plan = _hand_plan(
            cs_plan.load_plan(plan_path), cs_synth.truth_of(cs_synth.DEFAULT_RECIPE)
        )
        cls.hand_starts = [c.start for c in plan.clips]
        work.mkdir()
        cs_plan.save_plan(work / "plan.json", plan)
        clips = cs_cut.cut_tape(tape, work / "plan.json", cs_cut.EncodeSettings())
        hand = tape.parent / "hand"
        hand.mkdir()
        for clip in sorted(clips.glob("*.mp4")):
            shutil.copyfile(clip, hand / clip.name)
        return hand

    def test_the_run_passes_and_leaves_every_input_unchanged(self) -> None:
        self.assertEqual(self.code, 0)
        self.assertTrue(self.unchanged)

    def test_every_hand_cut_is_found_and_the_true_split_is_one_extra(self) -> None:
        self.assertEqual(self.doc["recall"], 1.0)
        self.assertEqual(self.doc["hand"]["extra"], 1)
        self.assertEqual(len(self.doc["hand"]["reference_cuts"]), 2)

    def test_each_hand_clip_is_located_where_it_was_cut(self) -> None:
        located = self.doc["hand"]["located"]
        self.assertEqual(len(located), len(self.hand_starts))
        for got, want in zip(located, self.hand_starts, strict=True):
            self.assertAlmostEqual(got["start"], want, delta=LIVE_LOCATE_TOLERANCE_S)


if __name__ == "__main__":
    unittest.main()
