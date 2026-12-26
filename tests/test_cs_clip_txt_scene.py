"""Tests for the Scene line of cs_clip_txt's text record, and its place among the six."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_clip_txt  # noqa: E402 - import follows the sys.path bootstrap above
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    DateVote,
    Placement,
    Scene,
    TitleRead,
    Transcript,
)

SOURCE = ClipSource(
    Path("clips") / "rec_clip07.mp4", "rec", "rec.mp4", 7, 2472.3, 2822.1, None
)
VOTE = DateVote(date(1997, 6, 14), "15:41", 41 / 44, 44, 41, "JUN 14 1997")
DATED = Placement(PurePosixPath("by_year/1997/x.mp4"), ())
TITLE = TitleRead(("HAPPY BIRTHDAY",), "read")
SPEECH = Transcript("blow out the candles", "made")
MODEL = "qwen2.5vl:3b"


def scene_line(scene: Scene) -> str:
    """The value of the Scene line of a record carrying `scene`."""
    text = cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, scene)
    [line] = [line for line in text.splitlines() if line.startswith("Scene:")]
    return line[cs_clip_txt.LABEL_WIDTH :]


class SceneLineTests(unittest.TestCase):
    def test_the_whole_record_has_six_lines_with_the_scene_fifth(self) -> None:
        scene = Scene("A child blows out candles on a cake.", "made", model=MODEL)
        self.assertEqual(
            cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, scene),
            "Clip:        rec_clip07.mp4  (from rec.mp4 at 00:41:12.300 to 00:47:02.100)\n"
            "Camera date: 1997-06-14 15:41 (camera clock, 41 of 44 readings agree, 0.93;"
            " may be wrong)\n"
            "Flags:       none\n"
            "Title text:  [machine-read] HAPPY BIRTHDAY\n"
            "Scene:       [machine-generated, local Ollama qwen2.5vl:3b] A child blows out"
            " candles on a cake.\n"
            "Transcript:  [machine-generated, local Whisper] blow out the candles\n",
        )

    def test_a_made_caption_is_labeled_with_its_model_and_folded(self) -> None:
        self.assertEqual(
            scene_line(Scene(" People sit\nat a table. ", "made", model="llava:7b")),
            "[machine-generated, local Ollama llava:7b] People sit at a table.",
        )

    def test_a_skipped_or_failed_caption_says_why(self) -> None:
        for scene in (
            Scene("", "skipped", "--no-scene"),
            Scene(
                "",
                "skipped",
                "Ollama is not installed: ollama was not found on PATH or standard install folders",
            ),
            Scene("", "failed", "the model gave an empty answer", MODEL),
        ):
            with self.subTest(detail=scene.detail):
                self.assertEqual(scene_line(scene), f"not made ({scene.detail})")

    def test_control_characters_in_a_caption_or_reason_are_escaped(self) -> None:
        self.assertEqual(
            scene_line(Scene("a\x1bb", "made", model="m\u202e")),
            "[machine-generated, local Ollama m\\u202e] a\\x1bb",
        )
        self.assertEqual(
            scene_line(Scene("", "failed", "x\x07y")), "not made (x\\x07y)"
        )


if __name__ == "__main__":
    unittest.main()
