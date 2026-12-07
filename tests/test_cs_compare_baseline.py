"""Tests for compare's --baseline in the pure half: its measuring pass and every graph.

A baseline is a filter chain the left side, the unfiltered stills and every variant
start from, so each argv here is checked with one in the excerpt and, where it should
not reach, checked to leave it out.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_compare  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_baseline  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
from cs_compare import Excerpt, IdetCounts  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
EXCERPT = Excerpt(start=1.0, seconds=2.0, fps=FPS, width=720, height=480, frames=59)
BASED = dataclasses.replace(EXCERPT, baseline="bwdif")
CLIP = Path("c.mp4")
WL = ["-format_whitelist", cs_probe.FORMAT_WHITELIST]
SOURCE = ["-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4"]
#: The measuring pass's log over a baseline that halves the width and doubles the rate.
LOG = (
    "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:c.mp4':\n"
    "  Stream #0:0[0x1](und): Video: h264 (High), yuv420p, 720x480, 29.97 fps\n"
    "Output #0, null, to 'pipe:':\n"
    "  Stream #0:0: Video: wrapped_avframe, yuv420p(progressive), 360x480, q=2-31\n"
    "[Parsed_idet_1 @ 0x1] Multi frame detection: TFF: 0 BFF: 3 Progressive: 110 "
    "Undetermined: 5\n"
)


class BaselineArgvTests(unittest.TestCase):
    def test_the_measuring_pass_runs_the_baseline_then_idet_at_info_level(self) -> None:
        self.assertEqual(
            cs_compare_baseline.baseline_argv("ffmpeg", CLIP, EXCERPT, "crop=iw/2:ih"),
            ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", *SOURCE,
             "-an", "-vf", "crop=iw/2:ih,idet", "-f", "null", "-"],
        )  # fmt: skip

    def test_the_interlace_measure_reads_the_source_never_the_baseline(self) -> None:
        self.assertEqual(
            cs_compare.idet_argv("ffmpeg", CLIP, BASED),
            cs_compare.idet_argv("ffmpeg", CLIP, EXCERPT),
        )

    def test_the_timing_and_size_passes_run_the_baseline_then_the_variant(self) -> None:
        variant = Variant("a", "hqdn3d=4")
        timing = cs_compare.timing_argv("ffmpeg", CLIP, BASED, variant)
        size = cs_compare.size_probe_argv("ffmpeg", CLIP, BASED, variant)
        for argv in (timing, size):
            self.assertEqual(argv[argv.index("-vf") + 1], "bwdif,hqdn3d=4")

    def test_the_unfiltered_stills_start_from_the_baseline(self) -> None:
        self.assertEqual(
            cs_compare.original_stills_graph((10, 30), "bwdif"),
            "[0:v]bwdif,split=2[s0][s1];"
            "[s0]select=eq(n\\,10)[p0];[s1]select=eq(n\\,30)[p1]",
        )
        parts = [Path("s") / "original_01.part.png"]
        argv = cs_compare.original_stills_argv("ffmpeg", CLIP, BASED, (10,), parts)
        self.assertEqual(
            argv[argv.index("-filter_complex") + 1],
            cs_compare.original_stills_graph((10,), "bwdif"),
        )

    def test_both_sides_of_the_render_start_from_the_baseline(self) -> None:
        self.assertEqual(
            cs_compare.render_graph("hqdn3d=4", (10,), "bwdif"),
            "[0:v]bwdif,split=2[o][f];[o]format=yuv420p[ov];"
            "[f]hqdn3d=4,split=2[fv][s0];[fv]format=yuv420p[fy];"
            "[ov][fy]hstack[out];[s0]select=eq(n\\,10)[p0]",
        )
        argv = cs_compare.render_argv(
            "ffmpeg", CLIP, BASED, Variant("a", "hqdn3d=4"), (10,),
            Path("v.part.mp4"), [Path("s.part.png")],
        )  # fmt: skip
        self.assertEqual(
            argv[argv.index("-filter_complex") + 1],
            cs_compare.render_graph("hqdn3d=4", (10,), "bwdif"),
        )

    def test_with_no_baseline_every_graph_is_as_before(self) -> None:
        self.assertEqual(
            cs_compare.original_stills_graph((10,)),
            cs_compare.original_stills_graph((10,), None),
        )
        self.assertTrue(cs_compare.render_graph("null", (10,)).startswith("[0:v]split"))


class ApplyBaselineTests(unittest.TestCase):
    def test_the_excerpt_takes_the_baselined_size_and_frames(self) -> None:
        ex, counts = cs_compare_baseline.apply_baseline(EXCERPT, "crop=iw/2:ih", LOG)
        self.assertEqual(
            ex,
            dataclasses.replace(
                EXCERPT, width=360, height=480, frames=118, baseline="crop=iw/2:ih"
            ),
        )
        self.assertEqual(counts, IdetCounts(0, 3, 110, 5))

    def test_a_log_with_no_size_or_no_idet_summary_stops_the_run(self) -> None:
        no_size = LOG.replace("Output #0", "Nothing")
        no_idet = LOG.split("[Parsed_idet")[0]
        for log, what in ((no_size, "size"), (no_idet, "frame count")):
            with (
                self.subTest(what=what),
                self.assertRaisesRegex(ProcessError, f"no {what} .*--baseline"),
            ):
                cs_compare_baseline.apply_baseline(EXCERPT, "bwdif", log)

    def test_a_baseline_leaving_no_frame_is_refused(self) -> None:
        log = LOG.replace("BFF: 3 Progressive: 110 Undetermined: 5", "BFF: 0 "
                          "Progressive: 0 Undetermined: 0")  # fmt: skip
        with self.assertRaisesRegex(UsageError, "--baseline leaves no frame"):
            cs_compare_baseline.apply_baseline(EXCERPT, "fps=1", log)


def _log(width: int, height: int, frames: int) -> str:
    """The measuring pass's log for a picture `width`x`height` decoding to `frames`."""
    return (
        f"Output #0, null:\n  Stream #0:0: Video: raw, {width}x{height} ,\n"
        f"Multi frame detection: TFF: 0 BFF: 0 Progressive: {frames} "
        "Undetermined: 0\n"
    )


class BaselineCapTests(unittest.TestCase):
    """A baseline may grow the picture or its frames to the cap, and not past it."""

    def test_the_caps_are_four_times_the_clip(self) -> None:
        self.assertEqual(
            (
                cs_compare_baseline.MAX_SIZE_FACTOR,
                cs_compare_baseline.MAX_FRAMES_FACTOR,
            ),
            (4, 4),
        )

    def test_a_picture_or_frame_count_at_the_cap_is_taken(self) -> None:
        w, h, n = 4 * EXCERPT.width, 4 * EXCERPT.height, 4 * EXCERPT.frames
        ex, _ = cs_compare_baseline.apply_baseline(EXCERPT, "scale", _log(w, h, n))
        self.assertEqual((ex.width, ex.height, ex.frames), (w, h, n))

    def test_one_past_any_cap_is_refused(self) -> None:
        w, h, n = 4 * EXCERPT.width, 4 * EXCERPT.height, 4 * EXCERPT.frames
        for log, what in ((_log(w + 1, h, n), "wider"), (_log(w, h + 1, n), "taller"),
                          (_log(w, h, n + 1), "frames")):  # fmt: skip
            with (
                self.subTest(what=what),
                self.assertRaisesRegex(UsageError, f"^--baseline .*{what}"),
            ):
                cs_compare_baseline.apply_baseline(EXCERPT, "scale", log)


if __name__ == "__main__":
    unittest.main()
