"""Tests for cs_scene: the frame times, the frames, the answer's cleaning, and describe.

The frames come from a fake ffmpeg on a PATH holding nothing else, which writes a white
720 by 480 PNG wherever one is asked for; the request to Ollama is replaced at
cs_ollama_api.generate, so no test reaches a server.
"""

from __future__ import annotations

import math
import os
import sys
import unicodedata
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import cv2
import numpy as np
from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_scene  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import FakeToolsCase, fake_tool_path  # noqa: E402 - same bootstrap
from _ollama_double import OllamaDouble  # noqa: E402 - same bootstrap
from cs_categorize_types import ClipSource, Scene  # noqa: E402 - same bootstrap
from cs_errors import ServiceError  # noqa: E402 - same bootstrap

#: A white frame the size of a tape's, encoded once so the fake ffmpeg needs no library.
WHITE_PNG = cv2.imencode(".png", np.full((480, 720, 3), 255, np.uint8))[1].tobytes()
FFMPEG = f"""import sys
with open(sys.argv[-1].removeprefix("file:"), "xb") as handle:
    handle.write({WHITE_PNG!r})
"""
FFMPEG_FAILS = """import sys
sys.stderr.write(sys.argv[sys.argv.index("-i") + 1] + ": Invalid data found\\n")
sys.exit(1)
"""
#: The stamp box of the clips below, in the frame's own pixels: the lower right corner.
BOX = (480, 400, 200, 60)
MODEL = "qwen2.5vl:3b"
#: A models folder outside both the home and the temporary folder, as on a memory card.
CARD_MODELS = Path(os.path.abspath("/Volumes/camsplit-test-card/models/ollama"))
#: The start of Ollama's error answer, which a caption's reason keeps.
REFUSED = 'Ollama answered /api/generate with HTTP 500: {"error": "open '
#: Any text, lone surrogates included, which st.text() leaves out by default.
TEXT = st.text(st.characters(exclude_categories=()))


def _decode(png: bytes) -> np.ndarray:
    """The color image `png` holds; a PNG that does not decode fails the test."""
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    assert image is not None, "the frame is not a PNG"
    return image


class SceneTimesTests(unittest.TestCase):
    def test_five_times_spread_evenly_inside_the_edges(self) -> None:
        self.assertEqual(cs_scene.scene_times(10.0), (1.4, 3.2, 5.0, 6.8, 8.6))

    def test_a_clip_just_over_a_second_keeps_its_edges(self) -> None:
        times = cs_scene.scene_times(1.2)
        self.assertEqual(len(times), 5)
        self.assertTrue(all(0.5 <= t <= 0.7 for t in times), times)

    def test_a_clip_of_a_second_or_less_spreads_over_its_whole_length(self) -> None:
        self.assertEqual(cs_scene.scene_times(1.0), (0.1, 0.3, 0.5, 0.7, 0.9))

    def test_a_very_short_clip_gets_fewer_frames_each_inside_it(self) -> None:
        times = cs_scene.scene_times(0.003)
        self.assertLess(len(times), 5)
        self.assertEqual(list(times), sorted(set(times)))
        self.assertTrue(all(0.0 <= t < 0.003 for t in times), times)

    def test_no_clip_length_gives_no_times(self) -> None:
        for duration in (0.0, -1.0, math.nan, math.inf):
            with self.subTest(duration=duration):
                self.assertEqual(cs_scene.scene_times(duration), ())


class FramePngTests(unittest.TestCase):
    def test_the_frame_is_masked_then_scaled_to_the_caption_width(self) -> None:
        frame = np.full((480, 720, 3), 255, np.uint8)
        png = cs_scene.frame_png(frame, BOX)
        image = _decode(png)
        self.assertEqual(image.shape, (427, 640, 3))
        scale = 640 / 720
        inside = (round(430 * scale), round(580 * scale))
        self.assertTrue((image[inside] == 0).all())
        self.assertTrue((image[10, 10] == 255).all())

    def test_no_box_leaves_the_frame_whole(self) -> None:
        png = cs_scene.frame_png(np.full((48, 72, 3), 255, np.uint8), None)
        image = _decode(png)
        self.assertEqual(image.shape, (427, 640, 3))
        self.assertTrue((image == 255).all())


class CleanCaptionTests(unittest.TestCase):
    def test_lines_are_joined_and_spaces_folded(self) -> None:
        self.assertEqual(
            cs_scene.clean_caption(" A child\nplays\r\n in a  yard. "),
            "A child plays in a yard.",
        )

    def test_control_and_format_characters_are_removed(self) -> None:
        self.assertEqual(
            cs_scene.clean_caption("a\x1b[2Jb\x7fc\u202ed\ud800e"), "a[2Jbcde"
        )

    def test_a_long_answer_is_capped_with_no_trailing_space(self) -> None:
        got = cs_scene.clean_caption("word " * 100)
        self.assertLessEqual(len(got), cs_scene.MAX_CAPTION_CHARS)
        self.assertEqual(got, got.strip())

    def test_an_answer_of_nothing_is_empty(self) -> None:
        for text in ("", " \n\t", "\x00\x1b"):
            with self.subTest(text=text):
                self.assertEqual(cs_scene.clean_caption(text), "")

    @given(text=TEXT)
    def test_fuzz_clean_caption(self, text: str) -> None:
        got = cs_scene.clean_caption(text)
        self.assertLessEqual(len(got), cs_scene.MAX_CAPTION_CHARS)
        self.assertLessEqual(len(got.splitlines()), 1)
        self.assertEqual(got, got.strip())
        self.assertNotIn("  ", got)
        self.assertFalse(
            any(unicodedata.category(c) in cs_scene.DROPPED_CATEGORIES for c in got)
        )
        got.encode("utf-8")
        self.assertEqual(cs_scene.clean_caption(got), got)


class PromptTests(unittest.TestCase):
    def test_the_prompt_asks_for_one_sentence_with_broad_age_words_only(self) -> None:
        for words in (
            '"a person"',
            '"people"',
            '"a child"',
            '"an adult"',
            "one plain sentence",
        ):
            with self.subTest(words=words):
                self.assertIn(words, cs_scene.PROMPT)

    def test_the_prompt_rules_out_who_people_are_and_on_screen_text(self) -> None:
        for words in ("gender", "name", "relationship", "text", "dates"):
            with self.subTest(words=words):
                self.assertIn(words, cs_scene.PROMPT)


class DescribeTests(FakeToolsCase):
    def setUp(self) -> None:
        super().setUp()
        self._fake("ffmpeg", FFMPEG)
        self.clip = self.tmp / "clips" / "family_clip01.mp4"
        self.clip.parent.mkdir()
        self.clip.write_bytes(b"clip")
        self.work = self.tmp / "scratch"
        self.work.mkdir()
        self.generate = self.enterContext(
            mock.patch.object(cs_scene.cs_ollama_api, "generate")
        )
        self.generate.return_value = " A person walks a dog\n on a beach. "

    def describe(self, duration: float = 10.0) -> Scene:
        source = ClipSource(self.clip, "family", "family.mp4", 1, 0.0, duration, BOX)
        return cs_scene.describe(
            source, ffmpeg=str(fake_tool_path(self.bin, "ffmpeg")), port=4242,
            model=MODEL, scratch=self.work,
        )  # fmt: skip

    def sent(self) -> dict[str, Any]:
        [call] = self.generate.call_args_list
        return {"port": call.args[0], **call.kwargs}

    def test_five_masked_frames_go_in_one_request_and_the_answer_is_cleaned(
        self,
    ) -> None:
        self.assertEqual(
            self.describe(),
            Scene("A person walks a dog on a beach.", "made", "", MODEL),
        )
        sent = self.sent()
        self.assertEqual(
            (sent["port"], sent["model"], sent["prompt"], sent["timeout"]),
            (4242, MODEL, cs_scene.PROMPT, cs_scene.GENERATE_TIMEOUT_S),
        )
        self.assertEqual(len(sent["images"]), cs_scene.FRAME_COUNT)
        inside = (round(430 * 640 / 720), round(580 * 640 / 720))
        for png in sent["images"]:
            image = _decode(png)
            self.assertEqual(image.shape[1], cs_scene.CAPTION_WIDTH)
            self.assertTrue((image[inside] == 0).all())
        self.assertEqual(len(list(self.work.glob("scene_*.png"))), cs_scene.FRAME_COUNT)

    def test_an_empty_answer_is_a_failed_caption(self) -> None:
        self.generate.return_value = " \n\x1b "
        self.assertEqual(
            self.describe(), Scene("", "failed", cs_scene.EMPTY_ANSWER, MODEL)
        )

    def test_a_failed_request_is_a_failed_caption_with_its_reason(self) -> None:
        self.generate.side_effect = ServiceError(
            "Ollama did not answer /api/generate: timed out"
        )
        self.assertEqual(
            self.describe(),
            Scene(
                "", "failed", "Ollama did not answer /api/generate: timed out", MODEL
            ),
        )

    def test_a_failed_grab_names_the_program_and_file_but_no_folder(self) -> None:
        self._fake("ffmpeg", FFMPEG_FAILS)
        scene = self.describe()
        self.assertEqual(scene.status, "failed")
        ffmpeg_name = fake_tool_path(self.bin, "ffmpeg").name
        self.assertTrue(
            scene.detail.startswith(f"{ffmpeg_name} exited 1"), scene.detail
        )
        self.assertIn("family_clip01.mp4", scene.detail)
        self.assertNotIn(str(self.tmp), scene.detail)
        self.generate.assert_not_called()

    def test_a_clip_with_no_frame_to_caption_fails_without_asking(self) -> None:
        self.assertEqual(
            self.describe(duration=0.0), Scene("", "failed", cs_scene.NO_FRAMES, MODEL)
        )
        self.generate.assert_not_called()


class DescribeErrorTextTests(FakeToolsCase):
    """Ollama's own error text, which can quote a model's file, names no models folder.

    The request goes to the loopback double, not a stand-in for generate, so the text
    is the one the real request reads back.
    """

    def setUp(self) -> None:
        super().setUp()
        self._fake("ffmpeg", FFMPEG)
        self.clip = self.tmp / "clips" / "family_clip01.mp4"
        self.clip.parent.mkdir()
        self.clip.write_bytes(b"clip")
        self.work = self.tmp / "scratch"
        self.work.mkdir()
        self.double = self.enterContext(OllamaDouble())

    def detail(self, quoted: Path, hidden: tuple[Path, ...]) -> str:
        """The failed caption's reason when Ollama's error answer quotes `quoted`."""
        blob = quoted / "blobs" / "sha256-ab"
        self.double.answer(
            "/api/generate", {"error": f"open {blob}: no such file"}, status=500
        )
        source = ClipSource(self.clip, "family", "family.mp4", 1, 0.0, 10.0, BOX)
        scene = cs_scene.describe(
            source, ffmpeg=str(fake_tool_path(self.bin, "ffmpeg")),
            port=self.double.port, model=MODEL, scratch=self.work, hidden=hidden,
        )  # fmt: skip
        self.assertEqual(scene.status, "failed")
        return scene.detail

    def test_a_models_folder_off_home_and_tmp_is_cut_from_the_reason(self) -> None:
        detail = self.detail(CARD_MODELS, (CARD_MODELS, CARD_MODELS.resolve()))
        self.assertNotIn(str(CARD_MODELS), detail)
        blob = str(Path("blobs") / "sha256-ab").replace("\\", "\\\\")
        self.assertEqual(detail, f'{REFUSED}{blob}: no such file"}}')

    def test_a_linked_models_folder_is_cut_as_resolved_too(self) -> None:
        link = self.tmp / "models"
        link.symlink_to(CARD_MODELS, target_is_directory=True)
        detail = self.detail(CARD_MODELS, (link, link.resolve()))
        self.assertNotIn(str(CARD_MODELS), detail)
        blob = str(Path("blobs") / "sha256-ab").replace("\\", "\\\\")
        self.assertEqual(detail, f'{REFUSED}{blob}: no such file"}}')


if __name__ == "__main__":
    unittest.main()
