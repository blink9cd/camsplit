"""Regression tests: resume auto-loads prior overrides and preserves clean-name summaries."""

from __future__ import annotations

import contextlib
import json
import sys
import unittest
from collections.abc import Sequence
from datetime import date
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows sys.path bootstrap
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_resume  # noqa: E402 - same bootstrap
import cs_clip_txt  # noqa: E402 - same bootstrap
import cs_recategorize  # noqa: E402 - same bootstrap
from cs_categorize import Request, Seams  # noqa: E402 - same bootstrap
from cs_categorize_overrides import DateOverride  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    Scene,
    TitleRead,
    Transcript,
)


class ResumeOverridesAndSummariesTests(fx.CategorizeCase):
    """`--resume` preserves `notes/overrides.json` and `--clean-names` summaries."""

    def setUp(self) -> None:
        super().setUp()
        self.scene_calls: list[str] = []

    def _seams(self) -> Seams:
        def read_titles(
            source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
        ) -> TitleRead:
            if source.index == 2:
                return TitleRead(("BEACH TRIP",), "read")
            return TitleRead((), "none")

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
            if source.index == 1:
                return Scene(
                    "A child is blowing out birthday candles.", "made", "", model
                )
            return Scene("", "skipped", "none", model)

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
            return Transcript("Happy birthday!", "made")

        return Seams(
            read_titles=read_titles,
            describe=describe,
            transcribe=transcribe,
            open_scene=lambda _s: contextlib.nullcontext(
                SceneJob(port=11434, model="qwen2.5vl:3b", skip=None)
            ),
        )

    def _settings(
        self, *, clean_names: bool = True, separate_notes: bool = True
    ) -> Settings:
        return Settings(
            whisper_model=self.model,
            vad_model=self.vad,
            language="en",
            caption_model="qwen2.5vl:3b",
            ollama_models=self.models / "ollama",
            clean_names=clean_names,
            separate_notes=separate_notes,
        )

    def test_resume_clean_names_preserves_scene_and_title_summaries(self) -> None:
        settings = self._settings(clean_names=True, separate_notes=True)
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=settings),
            tool_version="0.5.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(
            first.records[0].destination,
            PurePosixPath(
                "by_year/1997/1997-06-14 15-41 - Child blowing out birthday candles (family c01).mp4"
            ),
        )
        self.assertEqual(
            first.records[1].destination,
            PurePosixPath("undated/no_date/family c02 - BEACH TRIP.mp4"),
        )

        self.scene_calls.clear()
        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=settings, resume=True),
            tool_version="0.5.0",
            this_year=2026,
            seams=self._seams(),
        )
        # Clip 1 reused without calling describe; clean filename keeps scene summary!
        self.assertEqual(
            resumed.records[0].destination,
            PurePosixPath(
                "by_year/1997/1997-06-14 15-41 - Child blowing out birthday candles (family c01).mp4"
            ),
        )
        self.assertNotIn("family_clip01.mp4", self.scene_calls)

    def test_resume_auto_loads_prior_recategorize_overrides(self) -> None:
        settings = self._settings(clean_names=True, separate_notes=True)
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=settings),
            tool_version="0.5.0",
            this_year=2026,
            seams=self._seams(),
        )
        # User recategorizes clip 1 to 2001-07-04, which persists notes/overrides.json
        cs_recategorize.recategorize(
            first.run_dir,
            overrides={"family c01": DateOverride(date(2001, 7, 4), "12:00")},
        )
        # Re-running categorize --resume without --date-overrides must keep 2001-07-04!
        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=settings, resume=True),
            tool_version="0.5.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(
            resumed.records[0].destination,
            PurePosixPath(
                "by_year/2001/2001-07-04 12-00 - Child blowing out birthday candles (family c01).mp4"
            ),
        )

    def test_load_prior_overrides_ignores_symlinked_notes_or_file(self) -> None:
        self.assertEqual(
            cs_categorize_resume.load_prior_overrides(self.tmp / "absent"), {}
        )
        cat_dir = self.tmp / "cat"
        run1 = cat_dir / "run-01"
        run1.mkdir(parents=True)
        outside = self.tmp / "outside.json"
        outside.write_text(
            json.dumps({"a.mp4": {"day": "2000-01-02"}}),
            encoding="utf-8",
            newline="\n",
        )
        notes = run1 / "notes"
        notes.mkdir()
        (notes / "overrides.json").symlink_to(outside)
        self.assertEqual(cs_categorize_resume.load_prior_overrides(cat_dir), {})

    def test_parse_descriptions_handles_no_speech_marker(self) -> None:
        txt = (
            "Clip:        a.mp4  (from tape.mp4 at 00:00:00.000 to 00:00:05.000)\n"
            "Camera date: 1997-06-14 (verified override)\n"
            "Flags:       none\n"
            "Title text:  none read\n"
            "Scene:       not made (off)\n"
            "Transcript:  [machine-generated, local Whisper] (no speech detected)\n"
        )
        self.assertEqual(cs_clip_txt.parse_descriptions(txt), ((), "", ""))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
