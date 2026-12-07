"""Tests for cs_bits: pictures kept eight pixels to a byte, and sequences made on read."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_bits  # noqa: E402 - import follows the sys.path bootstrap above


class PackTest(unittest.TestCase):
    def test_a_picture_unpacks_to_itself(self) -> None:
        picture = np.random.default_rng(3).random((7, 13)) > 0.5
        packed = cs_bits.pack(picture)
        self.assertEqual(packed.nbytes, (7 * 13 + 7) // 8)
        back = cs_bits.unpack(packed, picture.shape)
        self.assertEqual(back.dtype, np.bool_)
        np.testing.assert_array_equal(back, picture)

    @given(
        st.integers(1, 12),
        st.integers(1, 12),
        st.integers(0, 2**32 - 1),
    )
    def test_unpack_restores_any_packed_picture(
        self, rows: int, cols: int, seed: int
    ) -> None:
        picture = np.random.default_rng(seed).random((rows, cols)) > 0.5
        back = cs_bits.unpack(cs_bits.pack(picture), (rows, cols))
        np.testing.assert_array_equal(back, picture)


class LazyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.made: list[int] = []

        def make(i: int) -> np.ndarray:
            self.made.append(i)
            return np.full((1,), i)

        self.lazy = cs_bits.Lazy(4, make)

    def test_an_item_is_made_only_when_read(self) -> None:
        self.assertEqual(len(self.lazy), 4)
        self.assertEqual(self.made, [])
        self.assertEqual(int(self.lazy[2][0]), 2)
        self.assertEqual(self.made, [2])

    def test_a_negative_index_counts_from_the_end(self) -> None:
        self.assertEqual(int(self.lazy[-1][0]), 3)

    def test_an_index_past_either_end_raises(self) -> None:
        for index in (4, -5):
            with self.assertRaises(IndexError):
                self.lazy[index]

    def test_iteration_makes_every_item_once_in_order(self) -> None:
        self.assertEqual([int(a[0]) for a in self.lazy], [0, 1, 2, 3])
        self.assertEqual(self.made, [0, 1, 2, 3])

    def test_a_slice_is_a_list_of_the_items(self) -> None:
        self.assertEqual([int(a[0]) for a in self.lazy[1:3]], [1, 2])


class PackedStackTest(unittest.TestCase):
    def test_pictures_read_back_as_they_were_added(self) -> None:
        rng = np.random.default_rng(5)
        pictures = [rng.random((4, 9)) > 0.5 for _ in range(3)]
        stack = cs_bits.packed_stack(pictures)
        self.assertEqual(len(stack), 3)
        for got, want in zip(stack, pictures, strict=True):
            np.testing.assert_array_equal(got, want)

    def test_no_pictures_give_an_empty_stack(self) -> None:
        self.assertEqual(len(cs_bits.packed_stack([])), 0)


if __name__ == "__main__":
    unittest.main()
