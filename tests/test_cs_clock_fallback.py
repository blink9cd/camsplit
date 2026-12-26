"""Tests for cs_clock_fallback: unreadable-stretch sampling, ScratchOcr, and recovery."""

from __future__ import annotations

import sys
import unittest
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_bootstrap  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock_fallback  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import ProbeFacts, StampBox  # noqa: E402 - same bootstrap


class UnreadableRunsTest(unittest.TestCase):
    def test_finds_contiguous_runs_at_least_min_run(self) -> None:
        decoded: list[list[str | None]] = [
            ["JUN 14 1997"],
            [None],
            [None],  # length 2: below MIN_RUN=3
            ["JUN 14 1997"],
            [None],
            [None],
            [None],  # [4, 7): length 3
            ["JUN 14 1997"],
            [None],
            [None],
            [None],
            [None],  # [8, 12): length 4
        ]
        self.assertEqual(
            cs_clock_fallback.unreadable_runs(decoded, ("date",)),
            [(4, 7), (8, 12)],
        )

    def test_ignores_lines_with_no_kind(self) -> None:
        decoded: list[list[str | None]] = [["JUN 14 1997", None]] * 5
        self.assertEqual(cs_clock_fallback.unreadable_runs(decoded, ("date", None)), [])
        self.assertEqual(
            cs_clock_fallback.unreadable_runs([[None, None]] * 5, (None, None)), []
        )

    def test_contiguous_runs_are_not_broken_by_bootstrap_samples(self) -> None:
        decoded: list[list[str | None]] = [[None]] * 7
        self.assertEqual(
            cs_clock_fallback.unreadable_runs(decoded, ("date",)),
            [(0, 7)],
        )


class SampleUnreadableTest(unittest.TestCase):
    def test_empty_runs_return_empty(self) -> None:
        self.assertEqual(cs_clock_fallback.sample_unreadable([], limit=10), [])

    def test_total_under_limit_returns_all_indices(self) -> None:
        self.assertEqual(
            cs_clock_fallback.sample_unreadable([(2, 5), (10, 13)], limit=10),
            [2, 3, 4, 10, 11, 12],
        )

    def test_budget_spreads_across_every_run(self) -> None:
        runs = [(0, 4), (100, 200)]
        picked = cs_clock_fallback.sample_unreadable(runs, limit=10)
        self.assertEqual(len(picked), 10)
        self.assertEqual(picked, sorted(set(picked)))
        # Even the small 4-frame run gets at least one sample.
        self.assertTrue(any(0 <= k < 4 for k in picked))
        self.assertTrue(any(100 <= k < 200 for k in picked))

    def test_more_runs_than_limit_samples_runs_evenly(self) -> None:
        runs = [(k * 10, k * 10 + 4) for k in range(20)]
        picked = cs_clock_fallback.sample_unreadable(runs, limit=5)
        self.assertEqual(len(picked), 5)
        self.assertEqual(picked, sorted(set(picked)))
        # First and last runs are represented by their midpoints.
        self.assertEqual(picked[0], 2)
        self.assertEqual(picked[-1], 192)

    def test_skip_excludes_bootstrap_indices_without_shattering_runs(self) -> None:
        for n in (3000, 4500):
            with self.subTest(n=n):
                boot_sample = cs_bootstrap.sample_indices(n)
                boot_set = set(boot_sample)
                decoded: list[list[str | None]] = [[None]] * n
                runs = cs_clock_fallback.unreadable_runs(decoded, ("date",))
                self.assertEqual(runs, [(0, n)])
                picked = cs_clock_fallback.sample_unreadable(
                    runs, limit=cs_clock_fallback.FALLBACK_MAX, skip=boot_sample
                )
                self.assertEqual(len(picked), cs_clock_fallback.FALLBACK_MAX)
                self.assertEqual(picked, sorted(set(picked)))
                self.assertTrue(boot_set.isdisjoint(picked))
                # Samples span the entire unreadable stretch, not a tiny shard.
                self.assertLess(picked[0], 10)
                self.assertGreater(picked[-1], n - 10)

    def test_run_fully_covered_by_skip_returns_empty(self) -> None:
        self.assertEqual(
            cs_clock_fallback.sample_unreadable([(0, 5)], limit=10, skip=range(5)), []
        )


class FallbackRecoveryTest(unittest.TestCase):
    def test_unreadable_stretch_recovers_via_direct_ocr_pass(self) -> None:
        # Crops 0..5 show JUN 14 1997 (sampled in bootstrap); crops 6..11 show
        # JUN 16 1997 where '6' was never trained (suppose bootstrap missed them).
        texts = ["JUN 14 1997"] * 6 + ["JUN 16 1997"] * 6
        crops = [fx.render([t]) for t in texts]
        times = [k / cs_clock.READ_FPS for k in range(len(crops))]
        calls: list[int] = []

        def fake_ocr(images: Sequence[np.ndarray]) -> list[str]:
            calls.append(len(images))
            if len(calls) == 1:
                # Bootstrap pass: only first 6 crops parsed, last 6 returned noise.
                return ["JUN 14 1997"] * 6 + ["~"] * 6
            # Fallback pass on unreadable stretch: returns real text!
            return ["JUN 16 1997"] * len(images)

        # Make bootstrap sample only the first 6 so crops 6..11 are outside boot.sample
        # (simulating a long tape where an unreadable clip sits between bootstrap samples).
        with mock.patch.object(
            cs_clock.cs_bootstrap, "sample_indices", return_value=list(range(6))
        ):
            readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, fake_ocr)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], 6)
        self.assertEqual([r.day for r in readings[:6]], [date(1997, 6, 14)] * 6)
        self.assertEqual([r.day for r in readings[6:]], [date(1997, 6, 16)] * 6)
        self.assertIn("unreadable fallback reads: 6", log)

    def test_unparseable_fallback_ocr_leaves_line_none(self) -> None:
        crops = [fx.render(["JUN 16 1997"])] * 3
        decoded: list[list[str | None]] = [[None], [None], [None]]
        sampled = cs_clock_fallback.fill_unreadable(
            decoded, [0, 1, 2], crops, [(0, crops[0].shape[0])], fx.LEVEL,
            ("date",), "mdy", lambda imgs: ["not a date"] * len(imgs),
        )  # fmt: skip
        self.assertEqual(sampled, 3)
        self.assertEqual(decoded, [[None], [None], [None]])

    def test_reuses_bootstrap_reads_and_never_ocrs_bootstrap_crops_twice(self) -> None:
        # Realistic n=3000 and n=4500 tapes: boot.sample is spaced every 2-3 frames,
        # so contiguous unreadable runs must not shatter, valid bootstrap reads inside
        # unreadable runs are reused without OCR, and fallback OCR only hits non-sample
        # indices.
        crop = fx.render(["JUN 16 1997"])
        spans = [(0, crop.shape[0])]
        for n in (3000, 4500):
            with self.subTest(n=n):
                boot_sample = cs_bootstrap.sample_indices(n)
                boot_set = set(boot_sample)
                # First half of bootstrap samples parsed cleanly; second half were noise.
                existing = {
                    k: ("JUN 16 1997",) if k < n // 2 else ("~",) for k in boot_sample
                }
                decoded: list[list[str | None]] = [[None] for _ in range(n)]
                grays = [crop] * n
                ocr_calls: list[int] = []

                def fake_ocr(images: Sequence[np.ndarray]) -> list[str]:
                    ocr_calls.append(len(images))
                    return ["JUN 18 1997"] * len(images)

                sampled = cs_clock_fallback.fill_unreadable(
                    decoded, list(range(n)), grays, spans, fx.LEVEL,
                    ("date",), "mdy", fake_ocr,
                    skip=boot_sample, existing_reads=existing,
                )  # fmt: skip
                self.assertEqual(sampled, cs_clock_fallback.FALLBACK_MAX)
                self.assertEqual(ocr_calls, [cs_clock_fallback.FALLBACK_MAX])
                # Reused bootstrap reads from first half populated without OCR.
                reused_idx = [k for k in boot_sample if k < n // 2]
                self.assertTrue(all(decoded[k] == ["JUN 16 1997"] for k in reused_idx))
                # Unparseable bootstrap reads from second half were NOT re-OCR'd.
                bad_boot_idx = [k for k in boot_sample if k >= n // 2]
                self.assertTrue(all(decoded[k] == [None] for k in bad_boot_idx))
                # Fresh fallback OCR filled exactly FALLBACK_MAX non-bootstrap crops.
                filled_fresh = [
                    k for k, row in enumerate(decoded) if row == ["JUN 18 1997"]
                ]
                self.assertEqual(len(filled_fresh), cs_clock_fallback.FALLBACK_MAX)
                self.assertTrue(boot_set.isdisjoint(filled_fresh))


_TESSERACT_ECHO = """\
import os, sys
with open(sys.argv[1]) as f:
    names = [line.strip() for line in f if line.strip()]
tag = os.path.basename(os.path.dirname(sys.argv[1]))
text = "JUN 16 1997" if tag == "fallback" else "JUN 14 1997"
sys.stdout.write("\\f".join([text] * len(names)))
"""


class ScratchOcrSubdirTest(_fakes.FakeToolsCase):
    def test_second_tesseract_call_uses_fallback_subdir_without_collision(self) -> None:
        self._fake("tesseract", _TESSERACT_ECHO)
        texts = ["JUN 14 1997"] * 6 + ["JUN 16 1997"] * 6
        crops = [fx.render([t]) for t in texts]
        planes = [(k / cs_clock.READ_FPS, g) for k, g in enumerate(crops)]
        facts = ProbeFacts(6.0, 29.97, 720, 480, True)
        box = StampBox(
            29, 391, crops[0].shape[1], crops[0].shape[0], level=float(fx.LEVEL)
        )
        with (
            mock.patch.object(
                cs_clock.cs_frames, "iter_planes", return_value=iter(planes)
            ),
            mock.patch.object(
                cs_clock.cs_bootstrap, "sample_indices", return_value=list(range(6))
            ),
        ):
            readings = cs_clock.read_clock(Path("tape.mp4"), facts, box, self.scratch)
        self.assertTrue((self.scratch / "crop_list.txt").exists())
        self.assertTrue((self.scratch / "fallback" / "crop_list.txt").exists())
        self.assertEqual([r.day for r in readings[:6]], [date(1997, 6, 14)] * 6)
        self.assertEqual([r.day for r in readings[6:]], [date(1997, 6, 16)] * 6)

    def test_scratch_ocr_routes_successive_calls_to_distinct_folders(self) -> None:
        seen: list[Path] = []

        def record(folder: Path, imgs: Sequence[np.ndarray]) -> list[str]:
            seen.append(folder)
            return [""] * len(imgs)

        wrapper = cs_clock_fallback.ScratchOcr(self.scratch, record)
        for _ in range(3):
            wrapper([np.zeros((4, 4), np.uint8)])
        self.assertEqual(
            seen,
            [self.scratch, self.scratch / "fallback", self.scratch / "fallback_2"],
        )


class WindowSteadyTest(unittest.TestCase):
    def test_sparse_tail_stamp_is_detected_by_on_screen_flags(self) -> None:
        blank = np.full((32, 120), 40, dtype=np.uint8)
        stamped = fx.render(["JUN 14 1997"])
        h, w = stamped.shape
        blank = np.full((h, w), 40, dtype=np.uint8)
        # 5 stamped crops at the tail of 42 crops (~12%, well below RECUR_MIN=0.3).
        grays = [blank] * 37 + [stamped] * 5
        flags = cs_clock.on_screen_flags(grays)
        self.assertEqual(flags[:37], [False] * 37)
        self.assertEqual(flags[37:], [True] * 5)

    def test_window_steady_skips_tiny_trailing_remainder(self) -> None:
        empty = np.zeros((4, 4), dtype=bool)
        lit = np.ones((4, 4), dtype=bool)
        # 5 frames: window [0:4] is empty, remainder [4:5] has size 1 < STEADY_WINDOW_MIN.
        steady = cs_clock_fallback.window_steady([empty] * 4 + [lit], min_share=0.5)
        self.assertFalse(steady.any())


if __name__ == "__main__":
    unittest.main()
