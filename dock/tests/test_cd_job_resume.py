"""Tests for Dock `--resume` reuse of completed `clean*` directories."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - in tests/; puts the dock and camsplit on sys.path
from dock_case import entry  # noqa: E402 - same

import cd_job  # noqa: E402 - on sys.path through dock_case
import cd_route  # noqa: E402 - on sys.path through dock_case
import cs_clean  # noqa: E402 - camsplit src/
import cs_clean_record  # noqa: E402 - camsplit src/


def _write_clean_record(
    clean_dir: Path, *, source: str, audio: bool, clips: list[dict[str, object]]
) -> None:
    """Write a schema-2 clean.json with *source*, *audio* mode, and *clips* rows."""
    doc = cs_clean_record.clean_doc(
        cs_clean_record.CleanRun(
            tool_version="0.4.0",
            source=source,
            settings=cs_clean.CleanSettings(audio=audio),
            results=(),
            skipped=(),
        )
    )
    doc["clips"] = clips
    (clean_dir / cs_clean.RECORD_NAME).write_text(
        json.dumps(doc), encoding="utf-8", newline="\n"
    )


class CleanResumeTest(dock_case.JobCase):
    """`--resume` with Clean clips reuses a matching clean dir and re-encodes otherwise."""

    def test_resume_reuses_matching_clean_dir_and_reencodes_on_mismatch(self) -> None:
        clips = self.split_run / "clips"
        clips.mkdir(parents=True)
        (clips / "a.mp4").write_bytes(b"raw")
        (self.split_run / "splits.csv").write_text(
            "file\nclips/a.mp4\n", encoding="utf-8", newline="\n"
        )
        clean_dir = self.split_run / "clean"
        clean_dir.mkdir()
        (clean_dir / "a.mp4").write_bytes(b"cleaned")
        _write_clean_record(
            clean_dir,
            source="clips",
            audio=False,
            clips=[{"file": "a.mp4", "status": "OK"}],
        )

        self.script(
            "split",
            {"exit": 0, "stdout": [f"SKIP {self.tape} -> {self.split_run}"]},
        )
        self.script("categorize", self.categorized([entry("a.mp4")]))
        routed = cd_route.Routed(self.work, ["--resume"], ["--resume"], clean="video")
        outcome = self.job(routed)
        self.assertEqual(outcome.code, 0, outcome.err)
        calls = self.calls()
        self.assertEqual([c[0] for c in calls], ["split", "categorize"])
        self.assertIn(str(clean_dir), calls[1])

        # Switching mode to video+audio must NOT reuse the video-only clean dir.
        clean_2 = self.split_run / "clean-2"
        self.script(
            "clean",
            {
                "stdout": [f"-> {clean_2}"],
                "files": {str(clean_2 / "a.mp4"): "cleaned2"},
            },
        )
        routed_audio = cd_route.Routed(
            self.work, ["--resume"], ["--resume"], clean="video+audio"
        )
        self.log.unlink()
        outcome2 = self.job(routed_audio)
        self.assertEqual(outcome2.code, 0, outcome2.err)
        calls2 = self.calls()
        self.assertEqual([c[0] for c in calls2], ["split", "clean", "categorize"])
        self.assertIn(str(clean_2), calls2[2])

    def test_reusable_clean_dir_edge_cases(self) -> None:
        # Missing / empty clips dir returns None cleanly.
        self.assertIsNone(
            cd_job._reusable_clean_dir(self.split_run / "missing", "video")
        )
        self.assertEqual(cd_job._clean_candidates(self.split_run / "missing"), [])

        clips = self.split_run / "clips"
        clips.mkdir(parents=True)
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))
        (clips / "a.mp4").write_bytes(b"raw")

        # Symlinks, non-digit clean-* names, corrupt JSON, bad rows, failed rows, traversal, mismatch.
        (self.split_run / "clean-bad").mkdir()
        (self.split_run / "clean-link").symlink_to(clips)
        c1 = self.split_run / "clean"
        c1.mkdir()
        (c1 / cs_clean.RECORD_NAME).write_text(
            "{broken", encoding="utf-8", newline="\n"
        )
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))

        c2 = self.split_run / "clean-2"
        c2.mkdir()
        (c2 / "a.mp4").write_bytes(b"cleaned")
        # Non-list clips
        doc = cs_clean_record.clean_doc(
            cs_clean_record.CleanRun(
                "0.4.0", "clips", cs_clean.CleanSettings(audio=False), (), ()
            )
        )
        doc["clips"] = "bad"
        (c2 / cs_clean.RECORD_NAME).write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))

        # Failed clip row
        _write_clean_record(
            c2, source="clips", audio=False, clips=[{"file": "a.mp4", "status": "FAIL"}]
        )
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))

        # Traversal file name
        _write_clean_record(
            c2,
            source="clips",
            audio=False,
            clips=[{"file": "../a.mp4", "status": "OK"}],
        )
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))

        # Different clip set
        _write_clean_record(
            c2, source="clips", audio=False, clips=[{"file": "b.mp4", "status": "OK"}]
        )
        self.assertIsNone(cd_job._reusable_clean_dir(clips, "video"))

        # Valid clean-2 is picked newest-first over broken clean/.
        _write_clean_record(
            c2, source="clips", audio=False, clips=[{"file": "a.mp4", "status": "OK"}]
        )
        self.assertEqual(cd_job._reusable_clean_dir(clips, "video"), c2)

    def test_unicode_superscript_digit_dirs_are_ignored(self) -> None:
        (self.split_run / "clean-\u00b2").mkdir(parents=True)
        (self.split_run / "clips-\u00b2").mkdir(parents=True)
        self.assertEqual(cd_job._clean_candidates(self.split_run), [])
        self.assertIsNone(cd_job._latest_clips_dir(self.split_run))


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
