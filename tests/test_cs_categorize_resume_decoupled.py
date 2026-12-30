"""Tests for decoupled `--resume`: min_confidence, moved clips, header rewrite, fallback."""

from __future__ import annotations

import contextlib
import sys
import unittest
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_resume  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from cs_categorize import Request, Seams  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    Flag,
    Scene,
    TitleRead,
    Transcript,
)
from cs_types import Signals  # noqa: E402 - same bootstrap


class DecoupledResumeTests(fx.CategorizeCase):
    """Resume reuses descriptions across min_confidence and destination changes."""

    def setUp(self) -> None:
        super().setUp()
        self.title_calls: list[str] = []
        self.scene_calls: list[str] = []
        self.whisper_calls: list[str] = []

    def _seams(self) -> Seams:
        def read_titles(
            source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
        ) -> TitleRead:
            self.title_calls.append(source.path.name)
            return TitleRead(("VACATION",), "read")

        def describe(
            source: ClipSource,
            *,
            ffmpeg: str,
            port: int,
            model: str,
            scratch: Path,
            hidden: Sequence[Path] = (),
        ) -> Scene:
            self.scene_calls.append(source.path.name)
            return Scene("A sunny park.", "made", "", model)

        def transcribe(
            clip: Path,
            *,
            duration: float,
            ffmpeg: str,
            whisper: str,
            model: Path,
            vad_model: Path,
            language: str,
            scratch: Path,
        ) -> Transcript:
            self.whisper_calls.append(clip.name)
            return Transcript("Hello world.", "made")

        return Seams(
            read_titles=read_titles,
            describe=describe,
            transcribe=transcribe,
            open_scene=lambda _s: contextlib.nullcontext(
                SceneJob(port=11434, model="qwen2.5vl:3b", skip=None)
            ),
        )

    def _settings(self, *, min_confidence: float = 0.8) -> Settings:
        return Settings(
            min_confidence=min_confidence,
            whisper_model=self.model,
            vad_model=self.vad,
            language="en",
            caption_model="qwen2.5vl:3b",
            ollama_models=self.models / "ollama",
        )

    def _clear_calls(self) -> None:
        self.title_calls.clear()
        self.scene_calls.clear()
        self.whisper_calls.clear()

    def test_min_confidence_not_in_resume_settings(self) -> None:
        self.assertNotIn(
            "min_confidence", cs_categorize_resume.resume_settings(self._settings())
        )

    def test_resume_reuses_descriptions_when_min_confidence_moves_clip(self) -> None:
        # Clip 1 has 3 of 4 readings for 1997-06-14 (share = 0.75): undated at 0.8,
        # dated at 0.7.
        readings = [
            *fx.dated(date(1997, 6, 14), 15, 41, 1.0, 2.0, 3.0),
            *fx.dated(date(1997, 6, 15), 15, 42, 4.0),
        ]
        tape = self.add_tape("trip", readings)
        first = cs_categorize.categorize(
            Request((tape.clips,), settings=self._settings(min_confidence=0.8)),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(first.records[0].flags, (Flag.LOW_CONFIDENCE,))
        self.assertEqual(
            str(first.records[0].destination),
            "undated/untrusted_date/trip_clip01.mp4",
        )

        self._clear_calls()
        resumed = cs_categorize.categorize(
            Request(
                (tape.clips,),
                settings=self._settings(min_confidence=0.7),
                resume=True,
            ),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        # No reads re-run even though clip01 moved from undated/ to by_year/1997/.
        self.assertEqual(self.title_calls, [])
        self.assertEqual(self.scene_calls, [])
        self.assertEqual(self.whisper_calls, [])
        self.assertEqual(resumed.records[0].flags, ())
        self.assertEqual(
            str(resumed.records[0].destination),
            "by_year/1997/1997-06-14_1541_trip_clip01.mp4",
        )
        txt = (
            (resumed.run_dir / str(resumed.records[0].destination))
            .with_suffix(".txt")
            .read_text(encoding="utf-8")
        )
        self.assertIn("Camera date: 1997-06-14 15:41", txt)
        self.assertIn("Flags:       none\n", txt)
        self.assertIn("Title text:  [machine-read] VACATION\n", txt)
        self.assertIn(
            "Scene:       [machine-generated, local Ollama qwen2.5vl:3b] A sunny park.\n",
            txt,
        )
        self.assertIn(
            "Transcript:  [machine-generated, local Whisper] Hello world.\n", txt
        )

    def test_resume_rewrites_header_when_clip_stays_undated_with_new_flags(
        self,
    ) -> None:
        # Initially clip02 has NO_STAMP; update signals so it has RESET_CLOCK (still undated).
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(first.records[1].flags, (Flag.NO_STAMP,))

        saved = cs_signals.load_signals(self.tape.signals)
        updated = Signals(
            duration=saved.signals.duration,
            step=saved.signals.step,
            junk=(),
            cuts=(),
            clock=(*fx.READINGS, *fx.dated(date(1999, 1, 1), 8, 0, 12.0, 13.0, 14.0)),
        )
        new_file = cs_signals.SignalsFile(
            tape=saved.tape,
            slug=saved.slug,
            stamp_box=saved.stamp_box,
            settings=saved.settings,
            tool_version=saved.tool_version,
            signals=updated,
        )
        self.tape.signals.write_text(
            cs_signals.signals_to_text(new_file), encoding="utf-8", newline="\n"
        )

        self._clear_calls()
        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(), resume=True),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(self.title_calls, [])
        self.assertEqual(resumed.records[1].flags, (Flag.RESET_CLOCK,))
        txt = (
            (resumed.run_dir / str(resumed.records[1].destination))
            .with_suffix(".txt")
            .read_text(encoding="utf-8")
        )
        self.assertIn("reset clock: January 1, 1999", txt)
        self.assertIn("Flags:       reset-clock\n", txt)
        self.assertIn("Title text:  [machine-read] VACATION\n", txt)

    def test_resume_falls_back_to_redescribe_when_prior_txt_corrupt_or_unreadable(
        self,
    ) -> None:
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        # Corrupt clip01's prior .txt; leave clip02 intact.
        txt1 = (first.run_dir / str(first.records[0].destination)).with_suffix(".txt")
        txt1.write_text("corrupt\n", encoding="utf-8", newline="\n")

        self._clear_calls()
        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(), resume=True),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertTrue(all(r.ok for r in resumed.records))
        # clip01 fell back to full re-describe; clip02 was still reused.
        self.assertEqual(self.title_calls, ["family_clip01.mp4"])
        self.assertEqual(self.scene_calls, ["family_clip01.mp4"])
        self.assertEqual(self.whisper_calls, ["family_clip01.mp4"])

        # Also test InputError from read_txt_safe falling back to re-describe.
        self._clear_calls()
        with mock.patch.object(
            cs_categorize_resume,
            "read_txt_safe",
            side_effect=cs_categorize_resume.InputError("gone"),
        ):
            resumed2 = cs_categorize.categorize(
                Request((self.tape.clips,), settings=self._settings(), resume=True),
                tool_version="0.4.0",
                this_year=2026,
                seams=self._seams(),
            )
        self.assertTrue(all(r.ok for r in resumed2.records))
        self.assertEqual(self.title_calls, ["family_clip01.mp4", "family_clip02.mp4"])


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
