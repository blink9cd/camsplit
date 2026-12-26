"""Tests for cs_glyphs_verify and cs_glyphs purity, margin gating, and anchor checks."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_bootstrap  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_glyphs  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_glyphs_verify  # noqa: E402 - on sys.path once _glyph_fixtures is imported


def _two_glyphs() -> tuple[np.ndarray, np.ndarray]:
    """Two distinct 6x6 glyphs ('1' and '7')."""
    one = np.zeros((6, 6), np.float32)
    one[:, 2:4] = 1
    seven = np.zeros((6, 6), np.float32)
    seven[:2] = 1
    seven[:, 4:] = 1
    return one, seven


class ClusterPurityTest(unittest.TestCase):
    def test_impure_cluster_is_dropped(self) -> None:
        one, _ = _two_glyphs()
        # 3 labeled '1' and 2 labeled '7' on identical vectors -> 60% purity < 70%.
        cells = [one] * 5
        labels = ["1", "1", "1", "7", "7"]
        model = cs_glyphs.train(cells, labels, [(0, 0)] * 5)
        self.assertEqual(model.labels, ())
        self.assertEqual(model.templates.shape, (0, 36))

    def test_pure_cluster_is_kept(self) -> None:
        one, _ = _two_glyphs()
        # 4 labeled '1' and 1 labeled '7' -> 80% purity >= 70%.
        cells = [one] * 5
        labels = ["1", "1", "1", "1", "7"]
        model = cs_glyphs.train(cells, labels, [(0, 0)] * 5)
        self.assertEqual(model.labels, ("1",))


class ScoreAndMarginGatingTest(unittest.TestCase):
    def test_low_correlation_below_score_min_is_rejected(self) -> None:
        one, seven = _two_glyphs()
        model = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["1"] * 3 + ["7"] * 3, [(0, 0)] * 6
        )
        # Weakly correlated blob (above 0.30, below 0.45) must be rejected.
        weak = np.zeros((6, 6), np.float32)
        weak[2:, 0:3] = 1
        # Verify its max correlation is strictly below SCORE_MIN.
        ranked = cs_glyphs._ranked(model, frozenset({"digit"}), weak)
        self.assertLess(ranked[0][0], cs_glyphs.SCORE_MIN)
        self.assertIsNone(
            cs_glyphs.decode_line(model, 0, np.stack([weak]), lambda _t: True)
        )

    def test_ambiguous_cell_with_small_margin_is_rejected(self) -> None:
        one, seven = _two_glyphs()
        model = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["1"] * 3 + ["7"] * 3, [(0, 0)] * 6
        )
        # Equal blend has ~0.63 correlation to both '1' and '7', margin ~0 < MARGIN_MIN.
        ambiguous = 0.52 * one + 0.48 * seven
        ranked = cs_glyphs._ranked(model, frozenset({"digit"}), ambiguous)
        self.assertGreaterEqual(ranked[0][0], cs_glyphs.SCORE_MIN)
        self.assertLess(ranked[0][0], cs_glyphs.SCORE_CLEAR)
        self.assertLess(ranked[0][0] - ranked[1][0], cs_glyphs.MARGIN_MIN)
        self.assertIsNone(
            cs_glyphs.decode_line(model, 0, np.stack([ambiguous]), lambda _t: True)
        )

    def test_high_score_clear_match_with_small_margin_is_accepted(self) -> None:
        # Two very similar templates ('0' and '8') where a true '0' matches '0' at ~1.0
        # and '8' at ~0.95 (margin 0.05 < MARGIN_MIN, but score >= SCORE_CLEAR).
        zero = np.zeros((6, 6), np.float32)
        zero[0, :] = zero[5, :] = zero[:, 0] = zero[:, 5] = 1
        eight = zero.copy()
        eight[3, 2:4] = 1
        model = cs_glyphs.train(
            [zero] * 3 + [eight] * 3, ["0"] * 3 + ["8"] * 3, [(0, 0)] * 6
        )
        self.assertEqual(
            cs_glyphs.decode_line(model, 0, np.stack([zero]), lambda _t: True), "0"
        )


class AnchorVerificationTest(unittest.TestCase):
    def test_identical_model_is_anchored(self) -> None:
        model = fx.clean_model()
        self.assertTrue(cs_glyphs_verify.templates_anchored(model, model))

    def test_template_matching_wrong_bootstrap_label_is_rejected(self) -> None:
        one, seven = _two_glyphs()
        boot = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["1"] * 3 + ["7"] * 3, [(0, 0)] * 6
        )
        swapped = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["7"] * 3 + ["1"] * 3, [(0, 0)] * 6
        )
        self.assertFalse(cs_glyphs_verify.templates_anchored(swapped, boot))

    def test_template_for_unknown_label_is_rejected(self) -> None:
        one, seven = _two_glyphs()
        boot = cs_glyphs.train([one] * 3, ["1"] * 3, [(0, 0)] * 3)
        extra = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["1"] * 3 + ["7"] * 3, [(0, 0)] * 6
        )
        self.assertFalse(cs_glyphs_verify.templates_anchored(extra, boot))

    def test_drifted_template_below_anchor_sim_is_rejected(self) -> None:
        one, _ = _two_glyphs()
        boot = cs_glyphs.train([one] * 3, ["1"] * 3, [(0, 0)] * 3)
        other = np.zeros((6, 6), np.float32)
        other[0, :] = 1
        drifted = cs_glyphs.train([other] * 3, ["1"] * 3, [(0, 0)] * 3)
        self.assertFalse(cs_glyphs_verify.templates_anchored(drifted, boot))

    def test_empty_candidate_or_boot_templates_rejected(self) -> None:
        one, _ = _two_glyphs()
        boot = cs_glyphs.train([one] * 3, ["1"] * 3, [(0, 0)] * 3)
        empty = cs_glyphs.train([np.zeros((6, 6), np.float32)], [" "], [(0, 0)])
        self.assertFalse(cs_glyphs_verify.templates_anchored(empty, boot))
        self.assertFalse(cs_glyphs_verify.templates_anchored(boot, empty))

    def test_bootstrap_verified_rejects_accuracy_regression(self) -> None:
        one, seven = _two_glyphs()
        cells = [one] * 4 + [seven] * 4
        labels = ["1"] * 4 + ["7"] * 4
        positions = [(0, 0)] * 8
        boot = cs_glyphs.train(cells, labels, positions)
        swapped = cs_glyphs.train(cells, ["7"] * 4 + ["1"] * 4, positions)
        self.assertTrue(
            cs_glyphs_verify.bootstrap_verified(boot, boot, cells, labels, positions)
        )
        self.assertFalse(
            cs_glyphs_verify.bootstrap_verified(swapped, boot, cells, labels, positions)
        )

    def test_bootstrap_verified_ignores_blank_and_untrained_cells(self) -> None:
        one, seven = _two_glyphs()
        cells = [np.zeros((6, 6), np.float32), one, seven]
        labels = [" ", "9", "1"]
        positions = [(0, 0), (0, 0), (0, 0)]
        boot = cs_glyphs.train(
            [one] * 3 + [seven] * 3, ["1"] * 3 + ["7"] * 3, [(0, 0)] * 6
        )
        # seven labeled "1" is misclassified by boot itself, so checked == 0 -> True.
        self.assertTrue(
            cs_glyphs_verify.bootstrap_verified(boot, boot, cells, labels, positions)
        )
        empty = cs_glyphs.train([np.zeros((6, 6), np.float32)], [" "], [(0, 0)])
        self.assertFalse(
            cs_glyphs_verify.bootstrap_verified(empty, boot, [one], ["1"], [(0, 0)])
        )

    def test_retrain_anchored_rejects_lost_label_and_bootstrap_regression(self) -> None:
        one, seven = _two_glyphs()
        boot_set = cs_bootstrap.TrainingSet(
            tuple([one] * 3 + [seven] * 3),
            ("1",) * 3 + ("7",) * 3,
            ((0, 0),) * 6,
        )
        boot = cs_glyphs.train(boot_set.cells, boot_set.labels, boot_set.positions)
        empty = cs_glyphs.train([np.zeros((6, 6), np.float32)], [" "], [(0, 0)])
        with mock.patch.object(cs_glyphs, "train", return_value=empty):
            self.assertIsNone(
                cs_glyphs_verify.retrain_anchored(boot_set, boot_set, boot, boot)
            )
        with mock.patch.object(
            cs_glyphs_verify, "bootstrap_verified", return_value=False
        ):
            self.assertIsNone(
                cs_glyphs_verify.retrain_anchored(boot_set, boot_set, boot, boot)
            )


if __name__ == "__main__":
    unittest.main()
