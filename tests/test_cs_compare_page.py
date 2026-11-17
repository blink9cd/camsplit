"""Tests for cs_compare_page: compare.json's contents and compare.html's escaping and shape."""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_compare_page  # noqa: E402 - import follows the sys.path bootstrap above
from cs_compare import (  # noqa: E402 - same bootstrap
    CompareRun,
    Excerpt,
    IdetCounts,
    VariantResult,
)
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
EXCERPT = Excerpt(start=1.5, seconds=2.0, fps=FPS, width=720, height=480, frames=59)
OK = VariantResult(
    variant=Variant("hqdn3d", "hqdn3d=4:3:6:4.5"),
    reason=None,
    filter_seconds=0.5,
    realtime=4.0,
    stills=("stills/hqdn3d_01.png", "stills/hqdn3d_02.png"),
    video="videos/hqdn3d.mp4",
)
FAILED = VariantResult(
    variant=Variant("wide", "crop=iw/2:ih"),
    reason="the filter changed the picture's size",
    filter_seconds=None,
    realtime=None,
    stills=(),
    video=None,
)
RUN = CompareRun(
    tool_version="0.1.0",
    clip="tape.mp4",
    excerpt=EXCERPT,
    idet=IdetCounts(35, 16, 9, 0),
    picks=(15, 44),
    original_stills=("stills/original_01.png", "stills/original_02.png"),
    results=(OK, FAILED),
)


class DocTests(unittest.TestCase):
    def test_the_doc_holds_the_excerpt_idet_and_every_variant(self) -> None:
        self.assertEqual(
            cs_compare_page.compare_doc(RUN),
            {
                "schema": 2,
                "mode": "picture",
                "tool_version": "0.1.0",
                "clip": "tape.mp4",
                "start": 1.5,
                "seconds": 2.0,
                "fps": FPS,
                "width": 720,
                "height": 480,
                "frames": 59,
                "picks": [15, 44],
                "idet": {
                    "tff": 35,
                    "bff": 16,
                    "progressive": 9,
                    "undetermined": 0,
                    "verdict": "interlaced",
                },
                "baseline": None,
                "original_stills": ["stills/original_01.png", "stills/original_02.png"],
                "variants": [
                    {
                        "name": "hqdn3d",
                        "filter": "hqdn3d=4:3:6:4.5",
                        "status": "OK",
                        "reason": None,
                        "filter_seconds": 0.5,
                        "realtime": 4.0,
                        "stills": ["stills/hqdn3d_01.png", "stills/hqdn3d_02.png"],
                        "video": "videos/hqdn3d.mp4",
                    },
                    {
                        "name": "wide",
                        "filter": "crop=iw/2:ih",
                        "status": "FAIL",
                        "reason": "the filter changed the picture's size",
                        "filter_seconds": None,
                        "realtime": None,
                        "stills": [],
                        "video": None,
                    },
                ],
            },
        )

    def test_an_unread_idet_keeps_its_counts_null_and_says_unknown(self) -> None:
        run = CompareRun("0.1.0", "t.mp4", EXCERPT, None, (15,), (), ())
        self.assertEqual(
            cs_compare_page.compare_doc(run)["idet"],
            {
                "tff": None,
                "bff": None,
                "progressive": None,
                "undetermined": None,
                "verdict": "unknown",
            },
        )

    def test_the_json_bytes_are_the_doc_indented_with_a_final_newline(self) -> None:
        payload = cs_compare_page.compare_json(RUN)
        self.assertTrue(payload.endswith(b"}\n"))
        self.assertEqual(json.loads(payload), cs_compare_page.compare_doc(RUN))

    def test_a_clip_name_undecodable_as_utf8_is_still_written(self) -> None:
        run = CompareRun("0.1.0", "tape\udc80.mp4", EXCERPT, None, (15,), (), ())
        payload = cs_compare_page.compare_json(run)
        self.assertEqual(json.loads(payload), cs_compare_page.compare_doc(run))

    def test_the_page_of_a_clip_name_undecodable_as_utf8_is_still_written(self) -> None:
        run = CompareRun("0.1.0", "tape\udc80.mp4", EXCERPT, None, (15,), (), ())
        payload = cs_compare_page.compare_html(run)
        # The lone surrogate is shown as its escape; the rest stays UTF-8.
        self.assertIn(b"tape\\udc80.mp4", payload)
        self.assertIn("<!doctype html>", payload.decode("utf-8").lower())  # valid UTF-8

    def test_the_page_bytes_are_the_rendered_page_in_utf8(self) -> None:
        self.assertEqual(
            cs_compare_page.compare_html(RUN),
            cs_compare_page.render_html(RUN).encode("utf-8"),
        )


class PageTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.page = cs_compare_page.render_html(RUN)

    def test_the_idet_verdict_and_counts_come_first(self) -> None:
        verdict = self.page.index("interlaced")
        self.assertLess(verdict, self.page.index("hqdn3d"))
        for count in ("TFF 35", "BFF 16", "progressive 9", "undetermined 0"):
            self.assertIn(count, self.page)

    def test_each_variant_shows_its_name_filter_and_speed_or_failure(self) -> None:
        self.assertLess(self.page.index("hqdn3d=4:3:6:4.5"), self.page.index("wide"))
        self.assertIn("4.00x real time", self.page)
        self.assertIn("FAIL: the filter changed the picture&#x27;s size", self.page)

    def test_each_still_sits_beside_the_originals_linked_at_native_size(self) -> None:
        for n in ("01", "02"):
            pair = re.search(
                rf'<a href="stills/original_{n}.png"><img src="stills/original_{n}.png"'
                rf'[^>]*width="720" height="480"[^>]*></a>\s*'
                rf'<a href="stills/hqdn3d_{n}.png"><img src="stills/hqdn3d_{n}.png"'
                rf'[^>]*width="720" height="480"[^>]*></a>',
                self.page,
            )
            self.assertIsNotNone(pair, n)
        self.assertIn("image-rendering: pixelated", self.page)
        self.assertIn("frame 15", self.page)

    def test_an_ok_variant_has_its_looping_muted_video(self) -> None:
        self.assertIn('<video controls loop muted src="videos/hqdn3d.mp4"', self.page)
        self.assertEqual(self.page.count("<video"), 1)

    def test_the_page_is_local_with_no_script_or_external_url(self) -> None:
        self.assertNotIn("<script", self.page)
        self.assertNotRegex(self.page, r"(?i)https?:|//[a-z]")
        self.assertIn("<style>", self.page)

    def test_a_failure_lists_what_it_published_before_it_failed(self) -> None:
        partial = VariantResult(
            variant=Variant("soft", "hqdn3d"),
            reason="stills/soft_02.png already exists",
            filter_seconds=0.5,
            realtime=4.0,
            stills=("stills/soft_01.png",),
            video=None,
        )
        run = CompareRun("0.1.0", "t.mp4", EXCERPT, None, (15,), (), (partial,))
        page = cs_compare_page.render_html(run)
        self.assertIn("FAIL: stills/soft_02.png already exists", page)
        self.assertIn(
            'published before it failed: <a href="stills/soft_01.png">'
            "stills/soft_01.png</a>",
            page,
        )
        self.assertNotIn("published before", self.page)

    def test_a_hostile_filter_string_renders_inert(self) -> None:
        hostile = VariantResult(
            variant=Variant("x", '<script>alert("x")</script>'),
            reason='bad "<b>" & more',
            filter_seconds=None,
            realtime=None,
            stills=(),
            video=None,
        )
        run = CompareRun("0.1.0", '<i>t".mp4', EXCERPT, None, (), (), (hostile,))
        page = cs_compare_page.render_html(run)
        self.assertNotIn("<script", page)
        self.assertNotIn("<b>", page)
        self.assertNotIn("<i>", page)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", page)
        self.assertIn("unknown", page)


BASED = dataclasses.replace(
    RUN,
    excerpt=dataclasses.replace(EXCERPT, baseline="bwdif,crop=iw/2:ih", width=360),
    baseline_idet=IdetCounts(0, 0, 59, 0),
)


class BaselineTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.page = cs_compare_page.render_html(BASED)

    def test_the_doc_names_the_baseline_and_its_idet(self) -> None:
        doc = cs_compare_page.compare_doc(BASED)
        self.assertEqual(
            doc["baseline"],
            {"filter": "bwdif,crop=iw/2:ih",
             "idet": {"tff": 0, "bff": 0, "progressive": 59, "undetermined": 0,
                      "verdict": "progressive"}},
        )  # fmt: skip
        self.assertEqual(doc["width"], 360)

    def test_the_page_names_the_baseline_after_the_sources_idet(self) -> None:
        line = re.search(r"<p>Baseline[^\n]*?</p>", self.page)
        assert line is not None
        self.assertLess(self.page.index("Interlace (idet)"), line.start())
        self.assertIn("<code>bwdif,crop=iw/2:ih</code>", line.group())
        self.assertIn("progressive", line.group())
        self.assertIn("TFF 0, BFF 0, progressive 59", line.group())

    def test_the_baseline_line_says_the_speeds_include_the_baseline(self) -> None:
        line = re.search(r"<p>Baseline[^\n]*?</p>", self.page)
        assert line is not None
        self.assertIn("speed includes the baseline", line.group())

    def test_the_stills_and_video_say_baseline_not_original(self) -> None:
        self.assertIn("frame 15: baseline, then filtered", self.page)
        self.assertIn('alt="baseline"', self.page)
        self.assertIn("baseline on the left", self.page)
        self.assertNotIn("original on the left", self.page)
        self.assertIn('width="360"', self.page)

    def test_a_baseline_is_escaped_like_every_value(self) -> None:
        hostile = dataclasses.replace(
            BASED, excerpt=dataclasses.replace(EXCERPT, baseline="<b>x</b>")
        )
        self.assertNotIn("<b>", cs_compare_page.render_html(hostile))

    def test_with_no_baseline_the_page_has_no_baseline_line(self) -> None:
        page = cs_compare_page.render_html(RUN)
        self.assertNotIn("Baseline", page)
        self.assertNotIn("includes the baseline", page)
        self.assertIn("original on the left", page)


if __name__ == "__main__":
    unittest.main()
