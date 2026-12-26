"""Tests for cs_categorize_tools: the programs categorize needs, and the transcript rule.

Every program is a fake on a PATH holding nothing else (`_categorize_fixtures`), and the
two model files are files in the case's own folder.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize_tools  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_types import Need, Transcript  # noqa: E402 - same bootstrap
from cs_errors import MissingToolError  # noqa: E402 - same bootstrap


class RequireToolsTests(fx.CategorizeCase):
    def settings(self, transcript: Need) -> Settings:
        return Settings(
            transcript=transcript, whisper_model=self.model, vad_model=self.vad
        )

    def test_auto_with_everything_installed_makes_the_transcript(self) -> None:
        tools = cs_categorize_tools.require_tools(self.settings("auto"))
        self.assertEqual(
            os.path.normcase(tools.whisper),
            os.path.normcase(str(fx.fake_tool_path(self.bin, "whisper-cli"))),
        )
        self.assertIsNone(tools.transcript_skip)
        self.assertEqual(
            os.path.normcase(tools.ffmpeg),
            os.path.normcase(str(fx.fake_tool_path(self.bin, "ffmpeg"))),
        )
        self.assertEqual(
            os.path.normcase(tools.tesseract),
            os.path.normcase(str(fx.fake_tool_path(self.bin, "tesseract"))),
        )

    def test_auto_without_whisper_cli_skips_saying_so(self) -> None:
        self._remove_fake("whisper-cli")
        tools = cs_categorize_tools.require_tools(self.settings("auto"))
        self.assertEqual(
            (tools.whisper, tools.transcript_skip),
            ("", Transcript("", "skipped", cs_transcribe.NO_WHISPER)),
        )

    def test_auto_without_a_model_skips_naming_it(self) -> None:
        self.vad.unlink()
        tools = cs_categorize_tools.require_tools(self.settings("auto"))
        skip = tools.transcript_skip
        assert skip is not None
        self.assertEqual((tools.whisper, skip.status), ("", "skipped"))
        self.assertEqual(skip.detail, cs_transcribe.missing_model(self.model, self.vad))

    def test_require_with_everything_installed_makes_the_transcript(self) -> None:
        tools = cs_categorize_tools.require_tools(self.settings("require"))
        self.assertIsNone(tools.transcript_skip)
        self.assertTrue(tools.whisper)

    def test_require_without_whisper_cli_exits_2_naming_it(self) -> None:
        self._remove_fake("whisper-cli")
        with self.assertRaises(MissingToolError) as caught:
            cs_categorize_tools.require_tools(self.settings("require"))
        self.assertIn("whisper-cli", str(caught.exception))
        self.assertEqual(caught.exception.exit_code, 2)

    def test_require_without_a_model_exits_2_naming_it(self) -> None:
        self.model.unlink()
        with self.assertRaises(MissingToolError) as caught:
            cs_categorize_tools.require_tools(self.settings("require"))
        self.assertIn("Whisper model", str(caught.exception))

    def test_off_needs_neither_whisper_cli_nor_its_models(self) -> None:
        self._remove_fake("whisper-cli")
        self.model.unlink()
        tools = cs_categorize_tools.require_tools(self.settings("off"))
        self.assertEqual(
            (tools.whisper, tools.transcript_skip),
            ("", cs_categorize_tools.TRANSCRIPT_OFF),
        )
        self.assertEqual(
            cs_categorize_tools.TRANSCRIPT_OFF,
            Transcript("", "skipped", "--no-transcript"),
        )

    def test_ffmpeg_and_tesseract_are_needed_whatever_the_setting(self) -> None:
        for tool in ("ffmpeg", "tesseract"):
            path = fx.fake_tool_path(self.bin, tool)
            body = path.read_bytes()
            path.unlink()
            needs: tuple[Need, ...] = ("auto", "require", "off")
            for need in needs:
                with self.subTest(tool=tool, need=need):
                    with self.assertRaises(MissingToolError) as caught:
                        cs_categorize_tools.require_tools(self.settings(need))
                    self.assertIn(tool, str(caught.exception))
            path.write_bytes(body)
            path.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
