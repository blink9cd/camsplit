"""Tests for cs_transcribe: the model checks, the helpers, and transcribe with fake tools."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_transcribe  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import FakeToolsCase, fake_tool_path  # noqa: E402 - same bootstrap
from cs_errors import MissingToolError  # noqa: E402 - same bootstrap

# A fake ffmpeg: writes its last argument (the output, after "file:") and records argv.
FFMPEG_WRITES = """
import json, sys
from pathlib import Path
Path(sys.argv[0]).with_name("ffmpeg.argv").write_text(json.dumps(sys.argv[1:]))
Path(sys.argv[-1].removeprefix("file:")).write_bytes(b"RIFF")
"""
# A fake ffmpeg given a clip without audio: ffmpeg's own refusal, word for word.
FFMPEG_NO_AUDIO = """
import sys
sys.stderr.write("[out#0/wav @ 0x1] Output file does not contain any stream\\n")
sys.exit(234)
"""
FFMPEG_FAILS = """
import sys
sys.stderr.write("clip.mp4: Invalid data found when processing input\\n")
sys.exit(1)
"""
# A fake whisper-cli: writes TEXT to the -of prefix plus .txt and records argv.
WHISPER_WRITES = """
import json, sys
from pathlib import Path
Path(sys.argv[0]).with_name("whisper.argv").write_text(json.dumps(sys.argv[1:]))
prefix = sys.argv[sys.argv.index("-of") + 1]
Path(prefix + ".txt").write_text(TEXT, encoding="utf-8")
"""
WHISPER_FAILS = """
import sys
sys.stderr.write("failed to load model\\n")
sys.exit(3)
"""
DURATION = 12.0
LANGUAGE = "en"


class ModelsFolderTests(unittest.TestCase):
    def test_is_the_user_data_folder_s_models(self) -> None:
        with mock.patch.object(
            cs_transcribe.platformdirs, "user_data_dir", return_value="/data/camsplit"
        ) as user_data_dir:
            got = cs_transcribe.models_folder()
        user_data_dir.assert_called_once_with("camsplit")
        self.assertEqual(got, Path("/data/camsplit") / "models")

    def test_names_are_the_shipped_files(self) -> None:
        self.assertEqual(cs_transcribe.MODEL_NAME, "ggml-large-v3-turbo.bin")
        self.assertEqual(cs_transcribe.VAD_MODEL_NAME, "ggml-silero-v6.2.0.bin")


class CheckModelsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = self.tmp / cs_transcribe.MODEL_NAME
        self.vad = self.tmp / cs_transcribe.VAD_MODEL_NAME

    def test_both_present_passes(self) -> None:
        self.model.write_bytes(b"m")
        self.vad.write_bytes(b"v")
        cs_transcribe.check_models(self.model, self.vad)

    def test_whisper_argv_prefixes_leading_dash_paths(self) -> None:
        argv = cs_transcribe.whisper_argv(
            "whisper-cli",
            Path("-model.bin"),
            Path("-vad.bin"),
            "en",
            Path("-out"),
            Path("-audio.wav"),
        )
        self.assertEqual(argv[argv.index("-m") + 1], "./-model.bin")
        self.assertEqual(argv[argv.index("--vad-model") + 1], "./-vad.bin")
        self.assertEqual(argv[argv.index("-of") + 1], "./-out")
        self.assertEqual(argv[argv.index("-f") + 1], "./-audio.wav")

    def test_missing_model_names_file_and_settings(self) -> None:
        self.vad.write_bytes(b"v")
        with self.assertRaises(MissingToolError) as caught:
            cs_transcribe.check_models(self.model, self.vad)
        message = str(caught.exception)
        self.assertIn(str(self.model), message)
        self.assertIn("Whisper model", message)
        self.assertIn("Setup models", message)

    def test_missing_vad_model_names_its_label(self) -> None:
        self.model.write_bytes(b"m")
        with self.assertRaises(MissingToolError) as caught:
            cs_transcribe.check_models(self.model, self.vad)
        message = str(caught.exception)
        self.assertIn(str(self.vad), message)
        self.assertIn("voice-activity model", message)
        self.assertNotIn("Whisper model", message)

    def test_a_folder_is_not_a_model(self) -> None:
        self.model.mkdir()
        self.vad.write_bytes(b"v")
        with self.assertRaises(MissingToolError):
            cs_transcribe.check_models(self.model, self.vad)


class MissingModelTests(unittest.TestCase):
    """Why no transcript can be made for want of a model, in words a record may hold."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = self.tmp / "model.bin"
        self.vad = self.tmp / "vad.bin"
        self.model.write_bytes(b"m")
        self.vad.write_bytes(b"v")

    def test_both_models_present_is_no_reason(self) -> None:
        self.assertIsNone(cs_transcribe.missing_model(self.model, self.vad))

    def test_a_missing_model_is_named_with_where_it_goes(self) -> None:
        self.model.unlink()
        self.assertEqual(
            cs_transcribe.missing_model(self.model, self.vad),
            "no Whisper model: model.bin was not found; run Setup models in Camsplit, "
            "choose the model file in Settings (Models), or pass --whisper-model / "
            "--vad-model (see categorize --help)",
        )

    def test_a_missing_vad_model_names_its_own_kind(self) -> None:
        self.vad.unlink()
        reason = cs_transcribe.missing_model(self.model, self.vad)
        self.assertEqual(
            reason,
            "no voice activity model: vad.bin was not found; run Setup models in "
            "Camsplit, choose the model file in Settings (Models), or pass "
            "--whisper-model / --vad-model (see categorize --help)",
        )

    def test_the_whisper_model_is_named_first(self) -> None:
        self.model.unlink()
        self.vad.unlink()
        reason = cs_transcribe.missing_model(self.model, self.vad)
        self.assertIn("Whisper model", reason or "")
        self.assertNotIn("voice activity model", reason or "")

    def test_a_reason_names_no_folder(self) -> None:
        self.model.unlink()
        reason = cs_transcribe.missing_model(self.model, self.vad)
        self.assertNotIn(str(self.tmp), reason or "")

    def test_no_whisper_cli_says_what_is_missing(self) -> None:
        self.assertEqual(
            cs_transcribe.NO_WHISPER,
            "Whisper is not installed: whisper-cli was not found on PATH or standard "
            "install folders",
        )


class WhisperTimeoutTests(unittest.TestCase):
    def test_zero_length_gets_the_floor(self) -> None:
        self.assertEqual(
            cs_transcribe.whisper_timeout(0.0), cs_transcribe.WHISPER_TIMEOUT_BASE_S
        )

    def test_grows_with_the_duration(self) -> None:
        self.assertEqual(
            cs_transcribe.whisper_timeout(60.0),
            cs_transcribe.WHISPER_TIMEOUT_BASE_S
            + 60.0 * cs_transcribe.WHISPER_TIMEOUT_PER_SECOND,
        )


class TidyTests(unittest.TestCase):
    def test_joins_lines_and_collapses_spaces(self) -> None:
        self.assertEqual(
            cs_transcribe.tidy(" Hello there.\n  Happy\tbirthday!\n\n"),
            "Hello there. Happy birthday!",
        )

    def test_blank_is_empty(self) -> None:
        self.assertEqual(cs_transcribe.tidy(" \n\t\n"), "")


class TranscribeTests(FakeToolsCase):
    def setUp(self) -> None:
        super().setUp()
        self.clip = self.tmp / "clip.mp4"
        self.clip.write_bytes(b"clip")
        self.model = self.tmp / "model.bin"
        self.vad = self.tmp / "vad.bin"
        self.work = self.tmp / "work"
        self.work.mkdir()

    def _whisper(self, text: str) -> None:
        self._fake("whisper-cli", f"TEXT = {text!r}\n{WHISPER_WRITES}")

    def _transcribe(self) -> cs_transcribe.Transcript:
        return cs_transcribe.transcribe(
            self.clip,
            duration=DURATION,
            ffmpeg=str(fake_tool_path(self.bin, "ffmpeg")),
            whisper=str(fake_tool_path(self.bin, "whisper-cli")),
            model=self.model,
            vad_model=self.vad,
            language=LANGUAGE,
            scratch=self.work,
        )

    def _argv(self, name: str) -> list[str]:
        loaded: list[str] = json.loads((self.bin / name).read_text())
        return loaded

    def test_made_is_the_tidied_text(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._whisper(" We went to the lake.\n And the dog swam.\n")
        got = self._transcribe()
        self.assertEqual(got.status, "made")
        self.assertEqual(got.text, "We went to the lake. And the dog swam.")
        self.assertEqual(got.detail, "")

    def test_runs_ffmpeg_then_whisper_with_the_documented_arguments(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._whisper("words")
        self._transcribe()
        ffmpeg = self._argv("ffmpeg.argv")
        wav = self.work / "audio.wav"
        start = ffmpeg.index("-i")
        # -n: the scratch folder is fresh, so a file already at the wav is never ours.
        # -f mp4 under the demuxer whitelist: unforced, ffmpeg sniffs the content, and
        # an ffconcat script would be read as one, pulling in a file never listed.
        self.assertEqual(
            ffmpeg[:start],
            [
                "-v",
                "error",
                "-n",
                "-format_whitelist",
                cs_probe.FORMAT_WHITELIST,
                "-f",
                "mp4",
            ],
        )
        self.assertEqual(
            ffmpeg[start:],
            [
                "-i",
                f"file:{self.clip}",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                f"file:{wav}",
            ],
        )
        self.assertEqual(
            self._argv("whisper.argv"),
            [
                "-m",
                str(self.model),
                "--vad",
                "--vad-model",
                str(self.vad),
                "-l",
                LANGUAGE,
                "-mc",
                "0",
                "-et",
                "2.4",
                "-nt",
                "-otxt",
                "-of",
                str(self.work / "text"),
                "-f",
                str(wav),
            ],
        )

    def test_empty_text_is_no_speech(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._whisper(" \n\n")
        got = self._transcribe()
        self.assertEqual((got.text, got.status, got.detail), ("", "no-speech", ""))

    def test_no_audio_stream_is_no_speech_without_running_whisper(self) -> None:
        self._fake("ffmpeg", FFMPEG_NO_AUDIO)
        self._whisper("never read")
        got = self._transcribe()
        self.assertEqual(
            (got.text, got.status, got.detail), ("", "no-speech", "no audio")
        )
        self.assertFalse((self.bin / "whisper.argv").exists())

    def test_ffmpeg_failure_is_failed_with_its_message(self) -> None:
        self._fake("ffmpeg", FFMPEG_FAILS)
        got = self._transcribe()
        self.assertEqual(got.status, "failed")
        self.assertEqual(got.text, "")
        self.assertIn("Invalid data found", got.detail)

    def test_whisper_failure_is_failed_with_its_message(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._fake("whisper-cli", WHISPER_FAILS)
        got = self._transcribe()
        self.assertEqual(got.status, "failed")
        self.assertIn("failed to load model", got.detail)

    def test_whisper_writing_no_text_file_is_failed(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._fake("whisper-cli", "")
        got = self._transcribe()
        self.assertEqual(got.status, "failed")
        self.assertIn("no text", got.detail)

    def test_whisper_is_bounded_by_the_scaled_timeout(self) -> None:
        self._fake("ffmpeg", FFMPEG_WRITES)
        self._whisper("words")
        real_run = cs_transcribe.cs_proc.run_bounded
        with mock.patch.object(
            cs_transcribe.cs_proc, "run_bounded", side_effect=real_run
        ) as run:
            self._transcribe()
        self.assertEqual(
            run.call_args_list[-1].args[1], cs_transcribe.whisper_timeout(DURATION)
        )


def _live_ready() -> bool:
    """True when say, ffmpeg, whisper-cli, and both models in models_folder() exist."""
    folder = cs_transcribe.models_folder()
    return all(shutil.which(t) for t in ("say", "ffmpeg", "whisper-cli")) and all(
        (folder / name).is_file()
        for name in (cs_transcribe.MODEL_NAME, cs_transcribe.VAD_MODEL_NAME)
    )


@unittest.skipUnless(
    _live_ready(),
    "say, ffmpeg, whisper-cli, and both models in models_folder() are needed live",
)
class TranscribeLiveTests(unittest.TestCase):
    def test_a_spoken_sentence_is_transcribed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            speech, clip = work / "speech.aiff", work / "clip.mp4"
            subprocess.run(
                ["say", "-o", str(speech), "The camcorder is recording now."],
                check=True,
                timeout=60,
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=d=3",
                    "-i",
                    f"file:{speech}",
                    "-t",
                    "3",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    f"file:{clip}",
                ],
                check=True,
                timeout=60,
            )
            folder = cs_transcribe.models_folder()
            got = cs_transcribe.transcribe(
                clip,
                duration=3.0,
                ffmpeg="ffmpeg",
                whisper="whisper-cli",
                model=folder / cs_transcribe.MODEL_NAME,
                vad_model=folder / cs_transcribe.VAD_MODEL_NAME,
                language="en",
                scratch=work,
            )
        self.assertEqual(got.status, "made", got.detail)
        self.assertIn("camcorder", got.text.casefold())


if __name__ == "__main__":
    unittest.main()
