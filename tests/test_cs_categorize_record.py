"""Tests for cs_categorize_record's input list: the splits files a run read, and no other.

The record fingerprints exactly the splits files the inputs were loaded from, so a file
that appears beside the plan during a run is no input, and one read and then changed is
still reported as changed.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
import cs_transcribe  # noqa: E402 - same bootstrap
from _categorize_run import OrchestratorCase  # noqa: E402 - same bootstrap
from cs_categorize import Request  # noqa: E402 - same bootstrap
from cs_categorize_record import (  # noqa: E402 - same bootstrap
    ClipRecord,
    Settings,
    default_ollama_models,
    record_doc,
    tape_files,
)
from cs_categorize_types import Scene, TapeInputs  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError  # noqa: E402 - same bootstrap

#: A splits file cut might write beside the plan while categorize runs.
LATE_NAME = "splits-9.csv"


class TapeFilesTests(unittest.TestCase):
    def test_the_splits_files_are_those_read_never_a_fresh_look(self) -> None:
        tape = TapeInputs(
            clips_dir=Path("absent") / "clips",
            plan_path=Path("absent") / "plan.json",
            signals_path=Path("absent") / "signals.json",
            splits_path=None,
            splits_read=(Path("absent") / "a.csv", Path("absent") / "b.csv"),
            readings=(),
            clips=(),
            unmatched=(),
        )
        self.assertEqual(
            tape_files(tape),
            [tape.plan_path, tape.signals_path, *tape.splits_read],
        )


class SceneRecordTests(unittest.TestCase):
    def test_the_settings_default_to_the_auto_caption_from_the_models_folder(
        self,
    ) -> None:
        settings = Settings()
        self.assertEqual(
            (settings.scene, settings.caption_model, settings.ollama_models),
            ("auto", "qwen2.5vl:3b", default_ollama_models()),
        )
        self.assertEqual(
            default_ollama_models(), cs_transcribe.models_folder() / "ollama"
        )

    def test_the_record_holds_the_scene_settings_and_each_clips_scene_status(
        self,
    ) -> None:
        settings = Settings(scene="require", ollama_models=Path("o"))
        record = ClipRecord(
            Path("a.mp4"), None, None, None, (), None, None, None,
            Scene("A person waves.", "made", model="qwen2.5vl:3b"),
        )  # fmt: skip
        doc: dict[str, Any] = record_doc("9.9.9", settings, 2026, [], [record])
        self.assertEqual(doc["schema"], 2)
        self.assertEqual(
            {
                k: doc["settings"][k]
                for k in ("scene", "caption_model", "ollama_models")
            },
            {"scene": "require", "caption_model": "qwen2.5vl:3b", "ollama_models": "o"},
        )
        row = doc["clips"][0]
        self.assertEqual(row["scene"], {"status": "made", "detail": ""})
        keys = list(row)
        self.assertEqual(keys.index("scene"), keys.index("title") + 1)
        self.assertEqual(keys.index("transcript"), keys.index("scene") + 1)
        self.assertNotIn("A person waves.", json.dumps(doc))

    def test_an_unmatched_clip_has_no_scene(self) -> None:
        record = ClipRecord(Path("a.mp4"), None, None, None, (), None, None, "x")
        doc: dict[str, Any] = record_doc("9.9.9", Settings(), 2026, [], [record])
        self.assertIsNone(doc["clips"][0]["scene"])


class ByNameRunTests(OrchestratorCase):
    """A cleaned copy of the clips, matched by name across the splits files."""

    def setUp(self) -> None:
        super().setUp()
        self.cleaned = self.tape.run / "cleaned"
        self.cleaned.mkdir()
        for clip in self.tape.clips.iterdir():
            (self.cleaned / clip.name).write_bytes(clip.read_bytes())

    def run_reporting(self, report: cs_categorize.Report) -> cs_categorize.Outcome:
        """Categorize the cleaned copy, handing each clip's record to `report`."""
        request = Request(clips_dirs=(self.cleaned,), settings=self.settings())
        return cs_categorize.categorize(
            request, tool_version="9.9.9", this_year=fx.THIS_YEAR,
            seams=self.reads.seams(), report=report,
        )  # fmt: skip

    def written_record(self) -> dict[str, Any]:
        """The run's categorize.json."""
        path = self.categorized() / "run-01" / cs_categorize.RECORD_NAME
        doc: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return doc

    def test_a_splits_file_appearing_during_the_run_is_no_input(self) -> None:
        late = self.tape.run / LATE_NAME

        def appear(_record: cs_categorize.ClipRecord) -> None:
            if not late.exists():
                late.write_bytes(self.tape.splits.read_bytes())

        outcome = self.run_reporting(appear)
        self.assertTrue(late.is_file())
        self.assertEqual(len(outcome.records), 2)
        files = [f["path"] for f in self.written_record()["inputs"][0]["files"]]
        self.assertNotIn(str(late), files)
        self.assertIn(str(self.tape.splits), files)

    def test_a_splits_file_read_then_changed_is_reported_changed(self) -> None:
        def edit(_record: cs_categorize.ClipRecord) -> None:
            with self.tape.splits.open("ab") as handle:
                handle.write(b"\n")

        with self.assertRaises(InputChangedError) as caught:
            self.run_reporting(edit)
        self.assertIn(str(self.tape.splits), str(caught.exception))
        files = self.written_record()["inputs"][0]["files"]
        changed = {f["path"]: f["changed"] for f in files}
        self.assertTrue(changed.pop(str(self.tape.splits)))
        self.assertFalse(any(changed.values()))


if __name__ == "__main__":
    unittest.main()
