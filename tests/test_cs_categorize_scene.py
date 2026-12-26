"""Tests for the scene caption in a categorize run: its line, its status, and its server.

The reads and the scene service are `_categorize_run.FakeReads`, so no test starts a
server or reaches Ollama.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_categorize  # noqa: E402 - import follows the sys.path bootstrap above
from _categorize_run import DATED, OrchestratorCase  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import Scene  # noqa: E402 - same bootstrap
from cs_errors import MissingToolError, ServiceError  # noqa: E402 - same bootstrap

NOT_INSTALLED = (
    "Ollama is not installed: ollama was not found on PATH or standard install folders"
)
EMPTY = "the model gave an empty answer"


class SceneRunTests(OrchestratorCase):
    def text(self, outcome: cs_categorize.Outcome) -> str:
        path = outcome.run_dir / str(DATED.with_suffix(".txt"))
        return path.read_text(encoding="utf-8")

    def test_each_clip_is_captioned_inside_one_open_service(self) -> None:
        closed_during_reads: list[int] = []
        self.reads.on_call = lambda: closed_during_reads.append(self.reads.closed)
        outcome = self.run_on()
        matched = [r for r in outcome.records if r.clip is not None]
        self.assertEqual(len(self.reads.described), len(matched))
        self.assertEqual((len(self.reads.opened), self.reads.closed), (1, 1))
        self.assertEqual(set(closed_during_reads), {0})
        self.assertIn(
            "Scene:       [machine-generated, local Ollama qwen2.5vl:3b] "
            "A child blows out candles on a cake.\n",
            self.text(outcome),
        )
        row = self.record(outcome)["clips"][0]
        self.assertEqual(row["scene"], {"status": "made", "detail": ""})

    def test_each_caption_hides_the_folders_the_service_names(self) -> None:
        hidden = (Path("/Volumes/card/models"), Path("/Volumes/card/linked"))
        self.reads.scene_job = SceneJob(4242, "qwen2.5vl:3b", None, hidden)
        self.run_on()
        self.assertTrue(self.reads.described_hidden)
        self.assertEqual(set(self.reads.described_hidden), {hidden})

    def test_a_skipped_caption_says_why_and_passes_the_clip(self) -> None:
        skip = Scene("", "skipped", NOT_INSTALLED)
        self.reads.scene_job = SceneJob(0, "qwen2.5vl:3b", skip)
        outcome = self.run_on()
        self.assertEqual(self.reads.described, [])
        self.assertIn(f"Scene:       not made ({NOT_INSTALLED})", self.text(outcome))
        self.assertTrue(outcome.records[0].ok)

    def test_a_failed_caption_fails_its_clip_and_keeps_its_files(self) -> None:
        self.reads.scene = Scene("", "failed", EMPTY, "m")
        outcome = self.run_on()
        self.assertEqual(outcome.records[0].reason, f"scene not made: {EMPTY}")
        self.assertIn(f"Scene:       not made ({EMPTY})", self.text(outcome))

    def test_a_refused_service_exits_before_any_fingerprint_or_read(self) -> None:
        self.reads.refuse = MissingToolError(NOT_INSTALLED)
        with mock.patch.object(
            cs_categorize.cs_area, "fingerprint_input"
        ) as fingerprint:
            message = self.assert_refused(
                MissingToolError, settings=self.settings(scene="require")
            )
        self.assertEqual(message, NOT_INSTALLED)
        fingerprint.assert_not_called()
        self.assertEqual(self.reads.scratches, [])

    def test_the_server_is_stopped_when_a_clip_raises_a_bug(self) -> None:
        def explode() -> None:
            raise RuntimeError("a bug")

        self.reads.on_call = explode
        with self.assertRaises(RuntimeError):
            self.run_on()
        self.assertEqual(self.reads.closed, 1)

    def test_a_server_that_cannot_be_stopped_raises_after_the_record(self) -> None:
        self.reads.stop_error = ServiceError("the Ollama server could not be stopped")
        with self.assertRaises(ServiceError):
            self.run_on()
        run = self.categorized() / "run-01"
        doc = json.loads((run / cs_categorize.RECORD_NAME).read_text("utf-8"))
        self.assertEqual(len(doc["clips"]), 2)
        self.assertTrue((run / str(DATED)).is_file())

    def test_the_reads_go_title_scene_then_transcript(self) -> None:
        order: list[str] = []

        def logged(name: str) -> Any:
            real = getattr(self.reads, name)

            def call(*args: Any, **kwargs: Any) -> Any:
                order.append(name)
                return real(*args, **kwargs)

            return call

        for name in ("read_titles", "describe", "transcribe"):
            setattr(self.reads, name, logged(name))
        self.run_on()
        self.assertEqual(order[:3], ["read_titles", "describe", "transcribe"])


if __name__ == "__main__":
    unittest.main()
