"""Tests for cs_compare_audio_page: an audio run's compare.json and compare.html.

Also pins the picture record's `schema` and `mode`, the one constant both records share.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_compare_audio_page  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_page  # noqa: E402 - same bootstrap
from cs_compare import CompareRun, Excerpt  # noqa: E402 - same bootstrap
from cs_compare_audio import (  # noqa: E402 - same bootstrap
    AudioExcerpt,
    AudioResult,
    AudioRun,
    Levels,
)
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap

EXCERPT = AudioExcerpt(start=1.5, seconds=10.0, sample_rate=48000, channels=2)
OK = AudioResult(
    variant=Variant("afftdn", "afftdn=nr=12"),
    reason=None,
    filter_seconds=0.04,
    realtime=250.0,
    audio="audio/afftdn.wav",
    levels=Levels(-33.1, -24.0),
)
FAILED = AudioResult(
    variant=Variant("slow", "atempo=0.5"),
    reason="the filter changed the audio's length",
    filter_seconds=None,
    realtime=None,
    audio=None,
    levels=None,
)
RUN = AudioRun(
    tool_version="0.1.0",
    clip="tape.mp4",
    excerpt=EXCERPT,
    streams=1,
    original_audio="audio/original.wav",
    original_seconds=10.0,
    original_levels=Levels(-30.7, -22.5),
    results=(OK, FAILED),
)
BASED = dataclasses.replace(
    RUN, excerpt=dataclasses.replace(EXCERPT, baseline="highpass=f=80")
)
HOSTILE = '<script>alert(1)</script>" onerror="x'


def _run_with(
    *results: AudioResult,
    clip: str = "tape.mp4",
    streams: int = 1,
    original_levels: Levels | None = RUN.original_levels,
) -> AudioRun:
    """RUN with only `results`, and the clip, stream count, or original levels changed."""
    return dataclasses.replace(
        RUN,
        results=results,
        clip=clip,
        streams=streams,
        original_levels=original_levels,
    )


class DocTests(unittest.TestCase):
    def test_the_doc_holds_the_excerpt_the_original_and_every_variant(self) -> None:
        expected = {
            "schema": 2,
            "mode": "audio",
            "tool_version": "0.1.0",
            "clip": "tape.mp4",
            "start": 1.5,
            "seconds": 10.0,
            "sample_rate": 48000,
            "channels": 2,
            "streams": 1,
            "baseline": None,
            "original": {
                "audio": "audio/original.wav",
                "seconds": 10.0,
                "mean_db": -30.7,
                "peak_db": -22.5,
            },
            "variants": [
                {
                    "name": "afftdn",
                    "filter": "afftdn=nr=12",
                    "status": "OK",
                    "reason": None,
                    "filter_seconds": 0.04,
                    "realtime": 250.0,
                    "audio": "audio/afftdn.wav",
                    "mean_db": -33.1,
                    "peak_db": -24.0,
                },
                {
                    "name": "slow",
                    "filter": "atempo=0.5",
                    "status": "FAIL",
                    "reason": "the filter changed the audio's length",
                    "filter_seconds": None,
                    "realtime": None,
                    "audio": None,
                    "mean_db": None,
                    "peak_db": None,
                },
            ],
        }
        # Compared again through JSON text, so the key order is checked at every level.
        doc = cs_compare_audio_page.audio_doc(RUN)
        self.assertEqual(doc, expected)
        self.assertEqual(json.dumps(doc), json.dumps(expected))

    def test_the_schema_is_the_one_both_records_share(self) -> None:
        doc = cs_compare_audio_page.audio_doc(RUN)
        self.assertEqual(doc["schema"], cs_compare_page.SCHEMA)

    def test_a_baselined_run_names_its_chain(self) -> None:
        self.assertEqual(
            cs_compare_audio_page.audio_doc(BASED)["baseline"], "highpass=f=80"
        )

    def test_unread_levels_are_null_on_the_original_and_a_variant(self) -> None:
        unread = dataclasses.replace(OK, levels=None)
        doc = cs_compare_audio_page.audio_doc(_run_with(unread, original_levels=None))
        original = doc["original"]
        variants = doc["variants"]
        assert isinstance(original, dict) and isinstance(variants, list)
        self.assertEqual((original["mean_db"], original["peak_db"]), (None, None))
        self.assertEqual((variants[0]["mean_db"], variants[0]["peak_db"]), (None, None))
        self.assertEqual(variants[0]["status"], "OK")

    def test_the_json_bytes_are_the_doc_indented_with_one_final_newline(self) -> None:
        payload = cs_compare_audio_page.audio_json(RUN)
        self.assertTrue(payload.endswith(b"}\n"))
        self.assertFalse(payload.endswith(b"\n\n"))
        self.assertIn(b'\n  "mode": "audio",\n', payload)
        self.assertEqual(json.loads(payload), cs_compare_audio_page.audio_doc(RUN))

    def test_a_clip_name_undecodable_as_utf8_is_still_written(self) -> None:
        run = _run_with(OK, clip="\udcff.mp4")
        payload = cs_compare_audio_page.audio_json(run)
        self.assertEqual(json.loads(payload), cs_compare_audio_page.audio_doc(run))
        page = cs_compare_audio_page.audio_html(run)
        self.assertIn(b"\\udcff.mp4", page)
        self.assertIn("<!doctype html>", page.decode("utf-8").lower())

    def test_the_page_bytes_are_the_rendered_page_in_utf8(self) -> None:
        self.assertEqual(
            cs_compare_audio_page.audio_html(RUN),
            cs_compare_audio_page.render_audio_html(RUN).encode("utf-8"),
        )


class PageTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.page = cs_compare_audio_page.render_audio_html(RUN)

    def test_the_title_and_heading_name_the_clip(self) -> None:
        self.assertIn("<title>camsplit compare (audio): tape.mp4</title>", self.page)
        self.assertIn("<h1>camsplit compare (audio): tape.mp4</h1>", self.page)

    def test_the_facts_span_and_level_note_come_before_the_variants(self) -> None:
        facts = self.page.index("48000 Hz, 2 channel(s)")
        span = self.page.index("10.000 s from 1.500 s, camsplit 0.1.0")
        note = self.page.index("compare the levels under each player")
        self.assertLess(facts, span)
        self.assertLess(span, note)
        self.assertLess(note, self.page.index("<section>"))
        self.assertEqual(self.page.count("A louder player tends to sound better"), 1)

    def test_a_passing_variant_has_its_speed_and_two_players(self) -> None:
        self.assertIn("<h2>afftdn</h2>", self.page)
        self.assertIn("<code>afftdn=nr=12</code>", self.page)
        self.assertIn("250.00x real time", self.page)
        self.assertIn(
            '<audio controls preload="metadata" src="audio/original.wav">', self.page
        )
        self.assertIn(
            '<audio controls preload="metadata" src="audio/afftdn.wav">', self.page
        )
        self.assertIn('<a href="audio/afftdn.wav">', self.page)
        self.assertIn('<a href="audio/original.wav">', self.page)

    def test_a_failed_variant_has_its_reason_and_no_player(self) -> None:
        self.assertIn(
            '<p class="fail">FAIL: the filter changed the audio&#x27;s length</p>',
            self.page,
        )
        self.assertEqual(self.page.count("<audio"), 2)
        failed = self.page[self.page.index("<h2>slow</h2>") :]
        self.assertNotIn("<audio", failed)

    def test_two_players_per_passing_variant(self) -> None:
        second = dataclasses.replace(
            OK, variant=Variant("hp", "highpass"), audio="audio/hp.wav"
        )
        page = cs_compare_audio_page.render_audio_html(_run_with(OK, second, FAILED))
        self.assertEqual(page.count("<audio"), 4)
        self.assertEqual(page.count("<figure>"), 4)

    def test_the_left_is_the_original_and_the_right_is_filtered(self) -> None:
        captions = re.findall(r"<figcaption>(\w+)", self.page)
        self.assertEqual(captions, ["original", "filtered"])
        self.assertIn("mean -30.7 dB, peak -22.5 dB", self.page)
        self.assertIn("mean -33.1 dB, peak -24.0 dB", self.page)
        self.assertNotIn("levels not read", self.page)

    def test_the_page_is_local_with_no_script_url_autoplay_or_loop(self) -> None:
        for page in (self.page, cs_compare_audio_page.render_audio_html(BASED)):
            self.assertNotIn("<script", page)
            self.assertNotIn("http://", page)
            self.assertNotIn("https://", page)
            self.assertNotIn("autoplay", page)
            self.assertNotIn("loop", page)
            self.assertIn("<style>", page)

    def test_one_stream_has_no_multi_stream_sentence(self) -> None:
        self.assertNotIn("audio streams", self.page)

    def test_several_streams_say_only_the_first_is_compared(self) -> None:
        page = cs_compare_audio_page.render_audio_html(_run_with(OK, streams=3))
        self.assertIn("The clip has 3 audio streams; only the first is compared.", page)

    def test_unread_levels_say_so(self) -> None:
        unread = dataclasses.replace(OK, levels=None)
        page = cs_compare_audio_page.render_audio_html(
            _run_with(unread, original_levels=None)
        )
        self.assertEqual(page.count("levels not read"), 2)
        self.assertNotIn(" dB", page)

    def test_no_baseline_has_no_baseline_line(self) -> None:
        self.assertNotIn("Baseline", self.page)
        self.assertNotIn("includes the baseline", self.page)


class BaselineTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.page = cs_compare_audio_page.render_audio_html(BASED)

    def test_the_page_names_the_baseline_and_says_the_speed_includes_it(self) -> None:
        self.assertIn(
            "<p>Baseline, under both sides of every comparison: "
            "<code>highpass=f=80</code>. Each variant's speed includes the "
            "baseline.</p>",
            self.page,
        )

    def test_the_left_player_is_labeled_baseline(self) -> None:
        captions = re.findall(r"<figcaption>(\w+)", self.page)
        self.assertEqual(captions, ["baseline", "filtered"])
        self.assertNotIn("<figcaption>original", self.page)


class HostileTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        bad = AudioResult(
            variant=Variant("x", HOSTILE),
            reason=HOSTILE,
            filter_seconds=None,
            realtime=None,
            audio=None,
            levels=None,
        )
        run = AudioRun(
            tool_version="0.1.0",
            clip=HOSTILE,
            excerpt=dataclasses.replace(EXCERPT, baseline=HOSTILE),
            streams=1,
            original_audio="audio/original.wav",
            original_seconds=10.0,
            original_levels=None,
            results=(bad, OK),
        )
        cls.page = cs_compare_audio_page.render_audio_html(run)

    def test_no_hostile_value_appears_unescaped(self) -> None:
        self.assertNotIn("<script", self.page)
        self.assertNotIn("alert(1)</script>", self.page)
        self.assertNotIn('" onerror="', self.page)
        self.assertNotIn('onerror="x', self.page)
        escaped = "&lt;script&gt;alert(1)&lt;/script&gt;&quot; onerror=&quot;x"
        # The clip (title and heading), the baseline, the filter, and the reason.
        self.assertGreaterEqual(self.page.count(escaped), 5)


#: A file name that would close the attribute and open a script, if left unescaped.
_HOSTILE_FILE = 'a"><script>x</script>.wav'
_ESCAPED_FILE = "a&quot;&gt;&lt;script&gt;x&lt;/script&gt;.wav"


class HostileFileTests(unittest.TestCase):
    page: str

    @classmethod
    def setUpClass(cls) -> None:
        passing = dataclasses.replace(
            OK, variant=Variant(HOSTILE, "anull"), audio=f"audio/{_HOSTILE_FILE}"
        )
        run = dataclasses.replace(
            _run_with(passing), original_audio=f"audio/o{_HOSTILE_FILE}"
        )
        cls.page = cs_compare_audio_page.render_audio_html(run)

    def test_no_file_name_appears_raw(self) -> None:
        self.assertNotIn("<script", self.page)
        self.assertNotIn(_HOSTILE_FILE, self.page)
        self.assertNotIn('" onerror="', self.page)

    def test_each_player_and_link_holds_the_escaped_name(self) -> None:
        for name in (_ESCAPED_FILE, f"o{_ESCAPED_FILE}"):
            with self.subTest(name=name):
                self.assertIn(f'src="audio/{name}"', self.page)
                self.assertIn(f'href="audio/{name}"', self.page)


class PictureRecordTests(unittest.TestCase):
    def test_the_picture_record_is_schema_2_with_mode_picture_second(self) -> None:
        excerpt = Excerpt(
            start=0.0, seconds=1.0, fps=25.0, width=4, height=4, frames=25
        )
        run = CompareRun("0.1.0", "t.mp4", excerpt, None, (), (), ())
        doc = cs_compare_page.compare_doc(run)
        self.assertEqual(cs_compare_page.SCHEMA, 2)
        self.assertEqual(list(doc)[:3], ["schema", "mode", "tool_version"])
        self.assertEqual((doc["schema"], doc["mode"]), (2, "picture"))


if __name__ == "__main__":
    unittest.main()
