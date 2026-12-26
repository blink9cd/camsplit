"""Tests for cs_categorize_resume: per-clip checkpointing and --resume reuse."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_resume  # noqa: E402 - same bootstrap
from cs_categorize import Request, Seams  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    Scene,
    TitleRead,
    Transcript,
)


class CategorizeResumeTests(fx.CategorizeCase):
    def setUp(self) -> None:
        super().setUp()
        self.title_calls: list[str] = []
        self.scene_calls: list[str] = []
        self.whisper_calls: list[str] = []
        self.fail_clip2 = False

    def _seams(self) -> Seams:
        def read_titles(
            source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
        ) -> TitleRead:
            self.title_calls.append(source.path.name)
            if self.fail_clip2 and source.path.name.endswith("clip02.mp4"):
                return TitleRead((), "failed", "ffmpeg wrote no frame")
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

    def _settings(self, *, language: str = "en") -> Settings:
        return Settings(
            whisper_model=self.model,
            vad_model=self.vad,
            language=language,
            caption_model="qwen2.5vl:3b",
            ollama_models=self.models / "ollama",
        )

    def test_resume_reuses_passed_clips_and_retries_only_failed_clips(self) -> None:
        self.fail_clip2 = True
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual([r.ok for r in first.records], [True, False])
        self.assertEqual(len(self.title_calls), 2)

        self.title_calls.clear()
        self.scene_calls.clear()
        self.whisper_calls.clear()
        self.fail_clip2 = False

        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(), resume=True),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual([r.ok for r in resumed.records], [True, True])
        self.assertNotEqual(resumed.run_dir, first.run_dir)
        # Only clip02 ran reads; clip01 was carried over from run-01.
        self.assertEqual(self.title_calls, ["family_clip02.mp4"])
        self.assertEqual(self.scene_calls, ["family_clip02.mp4"])
        self.assertEqual(self.whisper_calls, ["family_clip02.mp4"])
        copied_txt = (
            resumed.run_dir / str(resumed.records[0].destination)
        ).with_suffix(".txt")
        self.assertIn("VACATION", copied_txt.read_text(encoding="utf-8"))

    def test_resume_recovers_from_interrupted_run_using_progress_jsonl(self) -> None:
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        # Simulate crash before categorize.json was written, with a truncated last line.
        (first.run_dir / "categorize.json").unlink()
        cs_categorize_resume.append_meta(first.run_dir, self._settings())
        cs_categorize_resume.append_clip(first.run_dir, first.records[0])
        prog = first.run_dir / cs_categorize_resume.PROGRESS_NAME
        with prog.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write('{"source": "truncated\n')

        self.title_calls.clear()
        self.scene_calls.clear()
        self.whisper_calls.clear()

        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(), resume=True),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual([r.ok for r in resumed.records], [True, True])
        self.assertEqual(self.title_calls, ["family_clip02.mp4"])

    def test_resume_ignores_prior_run_when_settings_differ(self) -> None:
        cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(language="en")),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.title_calls.clear()
        cs_categorize.categorize(
            Request(
                (self.tape.clips,),
                settings=self._settings(language="de"),
                resume=True,
            ),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual(len(self.title_calls), 2)

    def test_resume_invalidates_clip_when_source_changes(self) -> None:
        cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        # Mutate clip01 on disk (size and content change).
        clip1 = self.tape.clips / "family_clip01.mp4"
        clip1.write_bytes(clip1.read_bytes() + b"modified-bytes")

        self.title_calls.clear()
        self.scene_calls.clear()
        self.whisper_calls.clear()

        resumed = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings(), resume=True),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        self.assertEqual([r.ok for r in resumed.records], [True, True])
        # clip01 changed so it MUST be re-read; untouched clip02 is still reused.
        self.assertEqual(self.title_calls, ["family_clip01.mp4"])
        self.assertEqual(self.scene_calls, ["family_clip01.mp4"])
        self.assertEqual(self.whisper_calls, ["family_clip01.mp4"])

    def test_resume_rejects_oversized_and_symlinked_resume_files(self) -> None:
        first = cs_categorize.categorize(
            Request((self.tape.clips,), settings=self._settings()),
            tool_version="0.4.0",
            this_year=2026,
            seams=self._seams(),
        )
        cat_dir = first.run_dir.parent
        with mock.patch.object(cs_categorize_resume, "MAX_RESUME_BYTES", 32):
            self.assertEqual(
                cs_categorize_resume.load_reusable(cat_dir, self._settings()), {}
            )

        # Oversized / symlinked .txt sidecar fails safely via read_txt_safe.
        sample_txt = (first.run_dir / str(first.records[0].destination)).with_suffix(
            ".txt"
        )
        with (
            mock.patch.object(cs_categorize_resume, "MAX_TXT_BYTES", 4),
            self.assertRaises(cs_categorize.CamsplitError),
        ):
            cs_categorize_resume.read_txt_safe(sample_txt)
        sym_txt = first.run_dir / "sym-sidecar.txt"
        sym_txt.symlink_to(sample_txt)
        with self.assertRaises(cs_categorize.CamsplitError):
            cs_categorize_resume.read_txt_safe(sym_txt)

        # Symlinked categorize.json, progress.jsonl, .txt sidecar, and intermediate subdir.
        sym_cat = first.run_dir.parent.parent / "sym-check-cat"
        sym_cat.mkdir()
        outside = first.run_dir.parent.parent / "outside-target"
        outside.mkdir()
        real_json = outside / "categorize.json"
        real_json.write_bytes((first.run_dir / "categorize.json").read_bytes())
        run_j = sym_cat / "run-01"
        run_j.mkdir()
        (run_j / "categorize.json").symlink_to(real_json)
        self.assertEqual(
            cs_categorize_resume.load_reusable(sym_cat, self._settings()), {}
        )
        run_j.joinpath("categorize.json").unlink()
        cs_categorize_resume.append_meta(outside, self._settings())
        cs_categorize_resume.append_clip(outside, first.records[0])
        (run_j / cs_categorize_resume.PROGRESS_NAME).symlink_to(
            outside / cs_categorize_resume.PROGRESS_NAME
        )
        self.assertEqual(
            cs_categorize_resume.load_reusable(sym_cat, self._settings()), {}
        )
        run_j.joinpath(cs_categorize_resume.PROGRESS_NAME).unlink()
        (run_j / "categorize.json").write_bytes(real_json.read_bytes())
        rel = first.records[0].destination
        assert rel is not None
        sub = run_j / rel.parent
        out_sub = outside / "linked-dir"
        out_sub.mkdir()
        (out_sub / rel.name).write_bytes(b"mp4")
        (out_sub / Path(rel.name).with_suffix(".txt")).write_text(
            "ok\n", encoding="utf-8", newline="\n"
        )
        sub.parent.mkdir(parents=True, exist_ok=True)
        sub.symlink_to(out_sub, target_is_directory=True)
        self.assertEqual(
            cs_categorize_resume.load_reusable(sym_cat, self._settings()), {}
        )
        sub.unlink()
        sub.mkdir(parents=True)
        (sub / rel.name).write_bytes(b"mp4")
        (sub / Path(rel.name).with_suffix(".txt")).symlink_to(sample_txt)
        self.assertEqual(
            cs_categorize_resume.load_reusable(sym_cat, self._settings()), {}
        )

        # Standalone load_reusable without source_prints validates live stat on disk.
        loaded = cs_categorize_resume.load_reusable(cat_dir, self._settings())
        self.assertEqual(len(loaded), 2)
        # Missing source file invalidates standalone load_reusable.
        clip1 = self.tape.clips / "family_clip01.mp4"
        clip1.unlink()
        loaded_after = cs_categorize_resume.load_reusable(cat_dir, self._settings())
        self.assertEqual(len(loaded_after), 1)

        # append_clip handles a missing source file gracefully (records no stat fingerprint).
        missing_rec = first.records[0]
        cs_categorize_resume.append_clip(first.run_dir, missing_rec)
        # Also test non-regular source (directory) in append_clip.
        dir_rec = cs_categorize_resume.ClipRecord(
            first.run_dir, None, None, None, (), None, None, None
        )
        cs_categorize_resume.append_clip(first.run_dir, dir_rec)


class ResumeLoaderEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            whisper_model=self.tmp / "w.bin",
            vad_model=self.tmp / "v.bin",
            ollama_models=self.tmp / "ollama",
        )

    def test_missing_or_symlinked_categorized_dir_returns_empty(self) -> None:
        self.assertEqual(
            cs_categorize_resume.load_reusable(self.tmp / "missing", self.settings), {}
        )
        real = self.tmp / "real"
        real.mkdir()
        link = self.tmp / "cat-link"
        link.symlink_to(real)
        self.assertEqual(cs_categorize_resume.load_reusable(link, self.settings), {})

    def test_malformed_and_unsafe_rows_are_ignored(self) -> None:
        cat = self.tmp / "categorized"
        cat.mkdir()
        (cat / "not-a-run").mkdir()
        run1 = cat / "run-01"
        run1.mkdir()
        # Bad categorize.json + bad progress.jsonl
        (run1 / "categorize.json").write_text("{bad", encoding="utf-8", newline="\n")
        (run1 / "progress.jsonl").write_text("{bad\n", encoding="utf-8", newline="\n")
        self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})

        # Non-dict categorize.json
        (run1 / "categorize.json").write_text("[]", encoding="utf-8", newline="\n")
        self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})

        # Valid settings, unsafe/incomplete clip rows
        run2 = cat / "run-02"
        (run2 / "undated").mkdir(parents=True)
        (run2 / "undated" / "clip.mp4").write_bytes(b"mp4")
        (run2 / "undated" / "clip.txt").write_text(
            "ok\n", encoding="utf-8", newline="\n"
        )
        src = self.tmp / "clip.mp4"
        src.write_bytes(b"mp4")
        src_stat = src.stat()
        doc = {
            "settings": cs_categorize_resume.resume_settings(self.settings),
            "inputs": [
                "not-a-tape",
                {"files": "not-a-list"},
                {
                    "files": [
                        "not-a-file",
                        {
                            "path": str(src),
                            "size": src_stat.st_size,
                            "mtime_ns": src_stat.st_mtime_ns,
                            "sha256": "a" * 64,
                            "changed": True,
                        },
                        {
                            "path": str(src),
                            "size": -1,
                            "mtime_ns": src_stat.st_mtime_ns,
                            "sha256": "a" * 64,
                            "changed": False,
                        },
                        {
                            "path": str(src),
                            "size": src_stat.st_size,
                            "mtime_ns": src_stat.st_mtime_ns,
                            "sha256": "a" * 64,
                            "changed": False,
                        },
                    ]
                },
            ],
            "clips": [
                "not-a-dict",
                {"ok": False, "source": str(src), "destination": "undated/clip.mp4"},
                {"ok": True, "source": 123, "destination": "undated/clip.mp4"},
                {"ok": True, "source": str(src), "destination": ""},
                {"ok": True, "source": str(src), "destination": "/etc/passwd"},
                {"ok": True, "source": str(src), "destination": "../escape.mp4"},
                {"ok": True, "source": str(src), "destination": "undated/missing.mp4"},
                {
                    "ok": True,
                    "source": str(src),
                    "destination": "undated/clip.mp4",
                    "title": "not-a-map",
                    "scene": {"status": "made", "detail": ""},
                    "transcript": {"status": "made", "detail": ""},
                },
                {
                    "ok": True,
                    "source": str(src),
                    "destination": "undated/clip.mp4",
                    "title": {"status": "bogus", "detail": ""},
                    "scene": {"status": "made", "detail": ""},
                    "transcript": {"status": "made", "detail": ""},
                },
            ],
        }
        (run2 / "categorize.json").write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )
        self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})

        # Non-list clips and non-list inputs in categorize.json
        run2b = cat / "run-05"
        run2b.mkdir()
        (run2b / "categorize.json").write_text(
            json.dumps(
                {
                    "settings": cs_categorize_resume.resume_settings(self.settings),
                    "clips": "not-a-list",
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        run2c = cat / "run-07"
        run2c.mkdir()
        (run2c / "categorize.json").write_text(
            json.dumps(
                {
                    "settings": cs_categorize_resume.resume_settings(self.settings),
                    "inputs": "not-a-list",
                    "clips": [],
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})

        # Progress.jsonl without meta header, empty progress.jsonl, row missing fingerprint,
        # and OSError on bounded read.
        run3 = cat / "run-03"
        run3.mkdir()
        (run3 / "progress.jsonl").write_text(
            json.dumps({"ok": True}) + "\n", encoding="utf-8", newline="\n"
        )
        run4 = cat / "run-04"
        run4.mkdir()
        (run4 / "progress.jsonl").write_text("", encoding="utf-8", newline="\n")
        run6 = cat / "run-06"
        run6.mkdir()
        (run6 / "progress.jsonl").write_text(
            json.dumps(
                {
                    "meta": True,
                    "settings": cs_categorize_resume.resume_settings(self.settings),
                }
            )
            + "\n"
            + json.dumps(
                {"ok": True, "source": str(src), "destination": "undated/clip.mp4"}
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})
        with mock.patch.object(
            cs_categorize_resume.cs_plan,
            "read_regular_bytes",
            side_effect=OSError("io"),
        ):
            self.assertEqual(cs_categorize_resume.load_reusable(cat, self.settings), {})


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
