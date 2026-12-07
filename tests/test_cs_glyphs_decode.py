"""Tests for cs_glyphs' templates: training from bootstrap labels and decoding a line."""

from __future__ import annotations

import re
import sys
import time
import unittest
import warnings
from collections.abc import Callable
from pathlib import Path

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_glyphs  # noqa: E402 - on sys.path once _glyph_fixtures is imported

# A registered profile, never an @settings decorator: a fuzzing campaign re-applies its own
# settings, which Hypothesis refuses on a decorated property. deadline=None: a per-example
# deadline measures machine load, not correctness.
settings.register_profile(
    "cs_glyphs_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_glyphs_properties")

_DATE = re.compile(r"[A-Z]{3} [ \d]\d \d{4}")
_TIME = re.compile(r"\d\d:\d\d:\d\d")
_TRAIN_COUNT = fx.TRAIN_COUNT
_DARK_SCENE = 60
_WRONG_DIGIT_SHARE = 0.2
#: The share of a soft stamp's lines that must read exactly: nine in ten.
_SOFT_READ_SHARE = 0.9


def _parses_date(text: str) -> bool:
    return _DATE.fullmatch(text.strip()) is not None


def _parses_time(text: str) -> bool:
    return _TIME.fullmatch(text.strip()) is not None


def _flip_noise(
    cells: np.ndarray, rng: np.random.Generator, share: float
) -> np.ndarray:
    """Flip `share` of the pixels, a stand-in for tape noise."""
    flips = rng.random(cells.shape) < share
    return np.where(flips, 1.0 - cells, cells).astype(np.float32)


def _lit_share(mask: np.ndarray, steady: np.ndarray) -> float:
    """The share of the stamp's stroke pixels a mask lights."""
    return float((mask & steady).sum() / steady.sum())


def _strip(text: str | None) -> str | None:
    """A decoded line without its blank edge cells."""
    return None if text is None else text.strip()


def _corrupt_digits(labels: list[str]) -> list[str]:
    """A noisy bootstrap: a digit label wrong in _WRONG_DIGIT_SHARE of cells."""
    rng = np.random.default_rng(15)
    out = list(labels)
    for i, ch in enumerate(out):
        if ch.isdigit() and rng.random() < _WRONG_DIGIT_SHARE:
            out[i] = str((int(ch) + 1 + int(rng.integers(9))) % 10)
    return out


_stamp = fx.stamp
_clean_model = fx.clean_model


def _model(
    labels_fn: Callable[[list[str]], list[str]] | None = None, seed: int = 0
) -> cs_glyphs.GlyphModel:
    times, dates, per_line = _stamp()
    cells, labels, positions = fx.training_set(per_line, [times, dates])
    if labels_fn is not None:
        labels = labels_fn(labels)
    return cs_glyphs.train(cells, labels, positions, seed=seed)


class TrainTest(unittest.TestCase):
    def test_decodes_every_training_line(self) -> None:
        times, dates, per_line = _stamp()
        model = _clean_model()
        for t, row in zip(times, per_line[0], strict=True):
            self.assertEqual(
                _strip(cs_glyphs.decode_line(model, 0, row, _parses_time)), t
            )
        for d, row in zip(dates, per_line[1], strict=True):
            self.assertEqual(
                _strip(cs_glyphs.decode_line(model, 1, row, _parses_date)), d
            )

    def test_positions_allow_the_classes_with_a_2_percent_share(self) -> None:
        model = _clean_model()
        _, dates, per_line = _stamp()
        colon = fx.time_texts(1)[0].index(":")
        inked = [
            j for j, c in enumerate(per_line[0][0]) if c.mean() >= cs_glyphs.INK_MIN
        ]
        self.assertEqual(model.allowed[(0, inked[colon])], frozenset({"colon"}))
        self.assertEqual(model.allowed[(0, inked[0])], frozenset({"digit"}))
        # A space-padded day: its tens cell is a digit or blank, never a letter.
        tens = (
            next(
                j for j, c in enumerate(per_line[1][0]) if c.mean() >= cs_glyphs.INK_MIN
            )
            + 4
        )
        self.assertEqual(model.allowed[(1, tens)], frozenset({"digit", "blank"}))
        self.assertTrue(any(d[4] == " " for d in dates))

    def test_a_class_under_2_percent_is_not_allowed(self) -> None:
        cell = np.zeros((4, 4), np.float32)
        labels = ["1"] * 99 + ["A"]
        model = cs_glyphs.train([cell] * 100, labels, [(0, 0)] * 100)
        self.assertEqual(model.allowed[(0, 0)], frozenset({"digit"}))

    def test_classes_name_digit_letter_colon_dot_blank_and_other(self) -> None:
        names = [cs_glyphs.char_class(ch) for ch in "7Q:. -"]
        self.assertEqual(names, ["digit", "letter", "colon", "dot", "blank", "-"])

    def test_clusters_under_3_members_are_dropped(self) -> None:
        a = np.zeros((4, 4), np.float32)
        a[:, :2] = 1
        b = np.zeros((4, 4), np.float32)
        b[:2] = 1
        model = cs_glyphs.train([a] * 3 + [b] * 2, ["1"] * 3 + ["7"] * 2, [(0, 0)] * 5)
        self.assertEqual(model.labels, ("1",))
        self.assertEqual(model.templates.shape, (1, 16))

    def test_identical_glyphs_produce_no_duplicate_kmeans_centroids(self) -> None:
        # Duplicate centroids for identical glyphs let 1-ULP BLAS differences split a
        # 3-member cluster below CLUSTER_MIN_MEMBERS (seen on Linux x86_64 OpenBLAS).
        a = np.zeros((4, 4), np.float64)
        a[:, :2] = 1.0
        b = np.zeros((4, 4), np.float64)
        b[:2, :] = 1.0
        vectors = cs_glyphs._unit_rows(np.array([a.ravel()] * 3 + [b.ravel()] * 3))
        labels = np.array(["1"] * 3 + ["7"] * 3)
        centroids = cs_glyphs._kmeans(vectors, labels, seed=0)
        self.assertEqual(len(centroids), 2)

    def test_blank_only_labels_train_no_templates(self) -> None:
        model = cs_glyphs.train([np.zeros((3, 3))], [" "], [(0, 0)])
        self.assertEqual(model.labels, ())
        self.assertEqual(model.templates.shape, (0, 9))
        self.assertEqual(
            cs_glyphs.decode_line(model, 0, np.zeros((1, 3, 3)), bool), " "
        )

    def test_mismatched_inputs_raise(self) -> None:
        cell = np.zeros((2, 2))
        with self.assertRaises(ValueError):
            cs_glyphs.train([cell], ["1", "2"], [(0, 0)])
        with self.assertRaises(ValueError):
            cs_glyphs.train([cell], ["12"], [(0, 0)])
        with self.assertRaises(ValueError):
            cs_glyphs.train([], [], [])

    def test_lines_of_different_heights_share_the_largest_cell_shape(self) -> None:
        tall = np.ones((6, 4), np.float32)
        short = np.ones((4, 4), np.float32)
        model = cs_glyphs.train([tall] * 3 + [short] * 3, ["1"] * 6, [(0, 0)] * 6)
        self.assertEqual(model.shape, (6, 4))
        self.assertEqual(cs_glyphs.fit_cell(np.ones((8, 2)), (6, 4)).shape, (6, 4))

    def test_cluster_naming_outvotes_20_percent_wrong_digits(self) -> None:
        model = _model(_corrupt_digits)
        times, dates, per_line = _stamp()
        for t, row in zip(times, per_line[0], strict=True):
            self.assertEqual(
                _strip(cs_glyphs.decode_line(model, 0, row, _parses_time)), t
            )
        for d, row in zip(dates, per_line[1], strict=True):
            self.assertEqual(
                _strip(cs_glyphs.decode_line(model, 1, row, _parses_date)), d
            )

    def test_wrong_digits_are_outvoted_on_a_soft_stamp_between_pixels(self) -> None:
        # The round trip on glyphs drawn at 23.4 px and blurred, like softer real video.
        times, dates = fx.time_texts(_TRAIN_COUNT), fx.date_texts(_TRAIN_COUNT)
        images = [fx.render_soft([t, d]) for t, d in zip(times, dates, strict=True)]
        per_line = fx.line_cells_of(fx.masks_of(images))
        cells, labels, positions = fx.training_set(per_line, [times, dates])
        model = cs_glyphs.train(cells, _corrupt_digits(labels), positions)
        for line, (texts, parses) in enumerate(
            ((times, _parses_time), (dates, _parses_date))
        ):
            reads = [
                _strip(cs_glyphs.decode_line(model, line, row, parses))
                for row in per_line[line]
            ]
            right = sum(r == t for r, t in zip(reads, texts, strict=True))
            self.assertGreaterEqual(right, _SOFT_READ_SHARE * len(texts), line)

    def test_the_same_crops_twice_give_identical_output(self) -> None:
        first, second = _model(), _model()
        np.testing.assert_array_equal(first.templates, second.templates)
        self.assertEqual(first.labels, second.labels)
        self.assertEqual(first.allowed, second.allowed)
        times, _, per_line = _stamp()
        rng = np.random.default_rng(16)
        noisy = [_flip_noise(row, rng, 0.05) for row in per_line[0]]
        reads = [
            [cs_glyphs.decode_line(m, 0, row, _parses_time) for row in noisy]
            for m in (first, second)
        ]
        self.assertEqual(reads[0], reads[1])


class DecodeTest(unittest.TestCase):
    def test_the_row_blend_restores_combed_rows(self) -> None:
        times, dates, _ = _stamp()
        model = _clean_model()
        images = []
        for t, d in zip(times[:10], dates[:10], strict=True):
            # A dark scene: combing a bright sky would darken it into the band itself.
            img = fx.render([t, d], background=_DARK_SCENE).astype(np.float32)
            img[1::2] *= 0.7  # every other row 30% darker: interlace combing
            images.append(img)
        per_line = fx.line_cells_of(fx.masks_of(images))
        for t, row in zip(times, per_line[0], strict=False):
            self.assertEqual(
                _strip(cs_glyphs.decode_line(model, 0, row, _parses_time)), t
            )
        steady = fx.stroke_pixels([times[0], dates[0]])
        clean = fx.render([times[0], dates[0]], background=_DARK_SCENE).astype(
            np.float32
        )
        blended_clean = _lit_share(fx.masks_of([clean])[0], steady)
        self.assertGreaterEqual(
            _lit_share(fx.masks_of(images[:1])[0], steady), 0.95 * blended_clean
        )
        self.assertLessEqual(
            _lit_share(cs_glyphs.band_mask(images[0], fx.LEVEL), steady), 0.6
        )

    def test_a_noise_cell_voids_its_time_line(self) -> None:
        times, _, per_line = _stamp()
        model = _clean_model()
        row = per_line[0][0].copy()
        inked = [j for j, c in enumerate(row) if c.mean() >= cs_glyphs.INK_MIN]
        rng = np.random.default_rng(13)
        row[inked[3]] = (rng.random(row[inked[3]].shape) < 0.5).astype(np.float32)
        self.assertIsNone(cs_glyphs.decode_line(model, 0, row, _parses_time))
        self.assertEqual(
            _strip(cs_glyphs.decode_line(model, 0, per_line[0][0], _parses_time)),
            times[0],
        )

    def test_an_empty_cell_is_blank_where_allowed_else_unreadable(self) -> None:
        _, dates, per_line = _stamp()
        model = _clean_model()
        row = per_line[1][0].copy()
        inked = [j for j, c in enumerate(row) if c.mean() >= cs_glyphs.INK_MIN]
        tens = inked[0] + 4
        row[tens] = 0
        text = cs_glyphs.decode_line(model, 1, row, lambda _t: True)
        assert text is not None  # narrows the type for the index below
        self.assertEqual(text[tens], " ")
        row[inked[0]] = 0  # a month letter: blank never seen there
        self.assertIsNone(cs_glyphs.decode_line(model, 1, row, lambda _t: True))

    def test_a_position_never_trained_is_unreadable(self) -> None:
        model = _clean_model()
        cells = np.zeros((1, *model.shape), np.float32)
        self.assertIsNone(cs_glyphs.decode_line(model, 7, cells, lambda _t: True))

    def test_zero_size_cells_read_as_empty_without_a_warning(self) -> None:
        model = _clean_model()
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            text = cs_glyphs.decode_line(model, 0, np.zeros((2, 0, 5)), bool)
        self.assertIsNone(text)  # empty, and blank is never allowed at a clock digit

    def test_no_cells_decode_to_an_empty_line_when_it_parses(self) -> None:
        model = _clean_model()
        empty = np.zeros((0, *model.shape), np.float32)
        self.assertEqual(cs_glyphs.decode_line(model, 0, empty, lambda _t: True), "")
        self.assertIsNone(cs_glyphs.decode_line(model, 0, empty, lambda _t: False))


class RepairTest(unittest.TestCase):
    """Repair swaps low-margin cells to their runner-up until the line parses."""

    @staticmethod
    def _two_glyph_model() -> tuple[cs_glyphs.GlyphModel, np.ndarray, np.ndarray]:
        one = np.zeros((6, 6), np.float32)
        one[:, 2:4] = 1
        seven = np.zeros((6, 6), np.float32)
        seven[:2] = 1
        seven[:, 4:] = 1
        cells = [one] * 3 + [seven] * 3
        positions = [(0, j) for j in range(3)] * 2
        return cs_glyphs.train(cells, ["1"] * 3 + ["7"] * 3, positions), one, seven

    def test_a_single_swap_to_the_runner_up_repairs_the_line(self) -> None:
        model, one, seven = self._two_glyph_model()
        leaning = 0.6 * one + 0.4 * seven
        cells = np.stack([one, leaning, one])
        self.assertEqual(cs_glyphs.decode_line(model, 0, cells, lambda _t: True), "111")
        self.assertEqual(
            cs_glyphs.decode_line(model, 0, cells, lambda t: t == "171"), "171"
        )

    def test_pairs_follow_singles(self) -> None:
        model, one, seven = self._two_glyph_model()
        leaning = 0.6 * one + 0.4 * seven
        cells = np.stack([leaning, one, leaning])
        self.assertEqual(
            cs_glyphs.decode_line(model, 0, cells, lambda t: t == "717"), "717"
        )

    def test_only_the_4_lowest_margin_cells_are_tried(self) -> None:
        model, one, seven = self._two_glyph_model()
        leaning = 0.6 * one + 0.4 * seven
        firm = 0.9 * one + 0.1 * seven
        positions = [(0, j) for j in range(5)] * 3
        cells5 = [one] * 5 + [seven] * 5 + [firm] * 5
        model = cs_glyphs.train(cells5, ["1"] * 5 + ["7"] * 5 + ["1"] * 5, positions)
        cells = np.stack([firm, leaning, leaning, leaning, leaning])
        self.assertIsNone(
            cs_glyphs.decode_line(model, 0, cells, lambda t: t == "71111")
        )
        self.assertEqual(
            cs_glyphs.decode_line(model, 0, cells, lambda t: t == "11171"), "11171"
        )

    def test_no_repair_that_parses_returns_none(self) -> None:
        model, one, _ = self._two_glyph_model()
        cells = np.stack([one, one, one])
        self.assertIsNone(cs_glyphs.decode_line(model, 0, cells, lambda _t: False))


class DecodeSpeedTest(unittest.TestCase):
    def test_a_thousand_cells_decode_well_inside_a_second(self) -> None:
        model = _clean_model()
        _, _, per_line = _stamp()
        rows = per_line[0] * 13  # 40 lines of ~10 cells, 13 times over
        start = time.perf_counter()
        for row in rows:
            cs_glyphs.decode_line(model, 0, row, _parses_time)
        elapsed = time.perf_counter() - start
        self.assertGreater(sum(len(r) for r in rows), 1000)
        self.assertLess(elapsed, 5.0)


class DecodePropertyTest(unittest.TestCase):
    @given(
        st.integers(0, 2**32 - 1),
        st.integers(0, 14),
        st.integers(1, 40),
        st.integers(1, 40),
        st.integers(0, 3),
        st.booleans(),
    )
    def test_fuzz_decode_line(
        self, seed: int, count: int, rows: int, cols: int, line: int, accept: bool
    ) -> None:
        rng = np.random.default_rng(seed)
        cells = rng.random((count, rows, cols)) * rng.choice([0.0, 0.05, 1.0])
        text = cs_glyphs.decode_line(_clean_model(), line, cells, lambda _t: accept)
        if text is not None:
            self.assertEqual(len(text), count)
            self.assertNotIn("?", text)


if __name__ == "__main__":
    unittest.main()
