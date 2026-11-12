"""Tests for evaluate with a reviewed boundary list: alone, beside hand clips, and its
result document (schema 2) and printed lines."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_evaluate  # noqa: E402 - same bootstrap
import cs_truth  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError, InputError, UsageError  # noqa: E402 - same bootstrap
from cs_evaluate import Evaluation, HandResult, Located, Score  # noqa: E402 - same bootstrap
from cs_truth import Entry, TruthResult, TruthScore  # noqa: E402 - same bootstrap
from test_cs_evaluate import EvaluateCase  # noqa: E402 - same bootstrap


def _never() -> None:
    """A decode hook for a decode the test says must not happen."""
    raise AssertionError("the tape was decoded")


class EvaluateTruthCase(EvaluateCase):
    """EvaluateCase's tape, clips, and plan (one gap at 12-15 s), and a list for the tape."""

    def setUp(self) -> None:
        super().setUp()
        self.truth = self.tmp / "area" / "reviewed" / "tape.boundaries.json"
        self.truth.parent.mkdir()
        tape = cs_area.fingerprint(self.tape)
        self.tape_block: dict[str, object] = {
            "name": "tape.mp4",
            "size": tape.size,
            "sha256": tape.sha256,
        }
        self.write_truth(
            [(12.5, 14.5, "real"), (20.0, 20.0, "not_real"), (30.0, 30.0, "real")]
        )

    def write_truth(self, entries: list[tuple[float, float, str]]) -> None:
        """Write this case's list for the tape with `entries` (start, end, verdict)."""
        doc = {
            "schema": 1,
            "kind": cs_truth.KIND,
            "tape": self.tape_block,
            "entries": [
                {"start": a, "end": b, "verdict": v, "judged_by": "assisted",
                 "evidence": ""}
                for a, b, v in entries
            ],
        }  # fmt: skip
        self.truth.write_text(json.dumps(doc), encoding="utf-8", newline="\n")

    def run_with(self, *, hand: bool) -> Evaluation:
        """Evaluate this case's plan by the list, and by the hand clips when `hand`."""
        return cs_evaluate.evaluate(
            self.tape, self.plan_path, 1.0,
            hand_dir=self.hand if hand else None, truth_path=self.truth,
        )  # fmt: skip


class EvaluateTruthTests(EvaluateTruthCase):
    def test_a_list_alone_scores_the_plan_without_decoding_the_tape(self) -> None:
        self.on_decode["tape.mp4"] = _never
        got = self.run_with(hand=False)
        self.assertIsNone(got.hand)
        assert got.truth is not None
        self.assertEqual(got.truth.file, "tape.boundaries.json")
        self.assertEqual(got.truth.score, TruthScore(0.5, 2, (0,), (2,), 0, 0, 0))
        self.assertEqual(got.recall, 0.5)

    def test_both_score_and_the_list_sets_the_recall(self) -> None:
        got = self.run_with(hand=True)
        assert got.hand is not None and got.truth is not None
        self.assertEqual(got.hand.score.recall, 1.0)
        self.assertEqual(len(got.hand.located), 2)
        self.assertEqual(got.hand.reference, ((12.0, 15.0),))
        self.assertEqual(got.recall, 0.5)

    def test_a_list_for_another_tape_exits_2_before_anything_is_decoded(self) -> None:
        self.on_decode["tape.mp4"] = _never
        self.tape_block["size"] = cs_area.fingerprint(self.tape).size + 1
        self.write_truth([])
        with self.assertRaises(InputError) as caught:
            self.run_with(hand=True)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn(str(self.truth), str(caught.exception))

    def test_a_malformed_list_exits_2_naming_it(self) -> None:
        self.truth.write_text("{}", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError) as caught:
            self.run_with(hand=False)
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertIn(str(self.truth), str(caught.exception))

    def test_a_list_changed_mid_run_exits_1_naming_it(self) -> None:
        self.on_decode["tape.mp4"] = lambda: self.write_truth([])
        with self.assertRaises(InputChangedError) as caught:
            self.run_with(hand=True)
        self.assertEqual(caught.exception.exit_code, 1)
        self.assertIn(str(self.truth), str(caught.exception))

    def test_neither_a_hand_folder_nor_a_list_is_a_usage_error(self) -> None:
        with self.assertRaises(UsageError):
            cs_evaluate.evaluate(self.tape, self.plan_path, 1.0)

    def test_an_evaluation_of_nothing_has_no_recall(self) -> None:
        with self.assertRaises(ValueError):
            _ = Evaluation(None, None).recall


def _hand() -> HandResult:
    """A hand result: two clips, one reference cut, matched, and one extra."""
    located = (Located("1.mp4", 1.5, 12.5, 0.0), Located("2.mp4", 14.5, 20.0, 0.0))
    return HandResult(Score(1.0, (0,), (), 1, 1), located, ((12.5, 14.5),))


def _truth() -> TruthResult:
    """A list result: one real entry missed and one doubtful boundary."""
    entries = (
        Entry(4.0, 4.0, "real", "self", ""),
        Entry(9.0, 9.0, "likely", "assisted", ""),
    )
    return TruthResult(
        "t.boundaries.json", entries, TruthScore(0.0, 1, (1,), (0,), 0, 1, 2)
    )


def _doc(evaluation: Evaluation, min_recall: float = 0.5) -> dict[str, object]:
    """The result document for `evaluation` with fixed run facts."""
    return cs_evaluate.result_doc(
        evaluation, tape=Path("in/tape.mp4"), plan=Path("run/plan.json"),
        tolerance=1.0, min_recall=min_recall, tool_version="9.9",
    )  # fmt: skip


class ResultDocTests(unittest.TestCase):
    def test_both_blocks_are_written_and_the_list_sets_recall_and_passed(self) -> None:
        doc = _doc(Evaluation(_hand(), _truth()))
        self.assertEqual(
            {k: doc[k] for k in ("schema", "tool_version", "tape", "plan")},
            {
                "schema": 2,
                "tool_version": "9.9",
                "tape": "tape.mp4",
                "plan": "plan.json",
            },
        )
        self.assertEqual(
            (doc["tolerance"], doc["min_recall"], doc["recall"], doc["passed"]),
            (1.0, 0.5, 0.0, False),
        )
        self.assertEqual(doc["truth"], cs_truth.truth_doc(_truth()))
        self.assertEqual(doc["hand"], cs_evaluate.hand_doc(_hand()))

    def test_hand_alone_writes_a_null_list_block_and_its_recall(self) -> None:
        doc = _doc(Evaluation(_hand(), None))
        self.assertIsNone(doc["truth"])
        self.assertEqual((doc["recall"], doc["passed"]), (1.0, True))

    def test_a_list_alone_writes_a_null_hand_block(self) -> None:
        doc = _doc(Evaluation(None, _truth()), min_recall=0.0)
        self.assertIsNone(doc["hand"])
        self.assertEqual((doc["recall"], doc["passed"]), (0.0, True))

    def test_the_hand_block_holds_the_hand_fields(self) -> None:
        self.assertEqual(
            cs_evaluate.hand_doc(_hand()),
            {
                "recall": 1.0, "extra": 1, "extra_inside": 1,
                "located": [
                    {"name": "1.mp4", "start": 1.5, "end": 12.5, "error": 0.0, "weak": False},
                    {"name": "2.mp4", "start": 14.5, "end": 20.0, "error": 0.0, "weak": False},
                ],
                "reference_cuts": [{"start": 12.5, "end": 14.5, "matched": True}],
            },
        )  # fmt: skip


class SummaryTests(unittest.TestCase):
    def test_the_hand_lines_come_first_then_the_lists(self) -> None:
        got = cs_evaluate.summary_lines(Evaluation(_hand(), _truth()))
        hand, truth = cs_evaluate.hand_lines(_hand()), cs_truth.truth_lines(_truth())
        self.assertEqual(got, hand + truth)
        self.assertIn("missed real entry at 4.000-4.000 s", got)

    def test_either_alone_prints_only_its_own_lines(self) -> None:
        self.assertEqual(
            cs_evaluate.summary_lines(Evaluation(None, _truth())),
            cs_truth.truth_lines(_truth()),
        )
        self.assertEqual(
            cs_evaluate.summary_lines(Evaluation(_hand(), None)),
            cs_evaluate.hand_lines(_hand()),
        )


if __name__ == "__main__":
    unittest.main()
