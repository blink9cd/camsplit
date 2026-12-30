"""Edge-case tests for cs_categorize_resume path hygiene, recursion, and fingerprint checks."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize_resume  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap


def _clip_row(source: str, destination: str, **extra: object) -> dict[str, object]:
    """Build a valid recorded clip row pointing at *source* and *destination*."""
    row: dict[str, object] = {
        "ok": True,
        "source": source,
        "destination": destination,
        "title": {"status": "read", "detail": "VACATION"},
        "scene": {"status": "made", "detail": ""},
        "transcript": {"status": "made", "detail": ""},
    }
    row.update(extra)
    return row


class ResumeSecurityAndFingerprintTests(unittest.TestCase):
    """NUL/Windows-path rejection, RecursionError handling, and SHA-256/mtime invalidation."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            whisper_model=self.tmp / "w.bin",
            vad_model=self.tmp / "v.bin",
            ollama_models=self.tmp / "ollama",
        )
        self.cat = self.tmp / "categorized"
        self.cat.mkdir()

    def _seed_run(self, name: str, src: Path, sha: str) -> Path:
        run_dir = self.cat / name
        (run_dir / "undated").mkdir(parents=True)
        (run_dir / "undated" / "clip.mp4").write_bytes(b"mp4")
        (run_dir / "undated" / "clip.txt").write_text(
            "ok\n", encoding="utf-8", newline="\n"
        )
        st = src.stat()
        doc = {
            "settings": cs_categorize_resume.resume_settings(self.settings),
            "inputs": [
                {
                    "files": [
                        {
                            "path": str(src),
                            "size": st.st_size,
                            "mtime_ns": st.st_mtime_ns,
                            "sha256": sha,
                            "changed": False,
                        }
                    ]
                }
            ],
            "clips": [_clip_row(str(src), "undated/clip.mp4")],
        }
        (run_dir / "categorize.json").write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )
        return run_dir

    def test_safe_relpath_rejects_nul_backslash_and_drive_letter(self) -> None:
        for bad in (
            "undated/clip\x00.mp4",
            "undated\\clip.mp4",
            "..\\escape.mp4",
            "C:/outside/clip.mp4",
            "C:clip.mp4",
        ):
            with self.subTest(raw=bad):
                self.assertIsNone(cs_categorize_resume._safe_relpath(bad))

    def test_nul_bytes_and_oserror_in_paths_are_rejected_without_crashing(self) -> None:
        src = self.tmp / "clip.mp4"
        src.write_bytes(b"mp4")
        st = src.stat()
        run1 = self.cat / "run-01"
        (run1 / "undated").mkdir(parents=True)
        (run1 / "undated" / "clip.mp4").write_bytes(b"mp4")
        (run1 / "undated" / "clip.txt").write_text(
            "ok\n", encoding="utf-8", newline="\n"
        )
        doc = {
            "settings": cs_categorize_resume.resume_settings(self.settings),
            "inputs": [
                {
                    "files": [
                        {
                            "path": f"{src}\x00evil",
                            "size": st.st_size,
                            "mtime_ns": st.st_mtime_ns,
                            "sha256": "a" * 64,
                            "changed": False,
                        }
                    ]
                }
            ],
            "clips": [
                _clip_row(f"{src}\x00evil", "undated/clip.mp4"),
                _clip_row(str(src), "undated\\clip.mp4"),
                _clip_row(str(src), "C:/outside/clip.mp4"),
                _clip_row(str(src), "undated/clip\x00.mp4"),
            ],
        }
        (run1 / "categorize.json").write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )
        self.assertEqual(
            cs_categorize_resume.load_reusable(self.cat, self.settings), {}
        )

        # Resolve and symlink-check OSError/ValueError paths are ignored safely.
        self._seed_run("run-02", src, "a" * 64)
        with mock.patch.object(Path, "resolve", side_effect=OSError("bad path")):
            self.assertEqual(
                cs_categorize_resume.load_reusable(self.cat, self.settings), {}
            )
        real_is_symlink = Path.is_symlink

        def _fail_clip_symlink(path: Path) -> bool:
            if path.name == "clip.mp4":
                raise OSError("lstat failed")
            return real_is_symlink(path)

        with mock.patch.object(Path, "is_symlink", _fail_clip_symlink):
            self.assertEqual(
                cs_categorize_resume.load_reusable(self.cat, self.settings), {}
            )

    def test_recursion_error_in_categorize_json_and_progress_jsonl(self) -> None:
        deep = "[" * (sys.getrecursionlimit() + 500) + "]" * (
            sys.getrecursionlimit() + 500
        )
        run1 = self.cat / "run-01"
        run1.mkdir()
        (run1 / "categorize.json").write_text(deep, encoding="utf-8", newline="\n")
        (run1 / "progress.jsonl").write_text(
            deep + "\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(
            cs_categorize_resume.load_reusable(self.cat, self.settings), {}
        )

        # A deeply nested body line in progress.jsonl is skipped while valid rows survive.
        src = self.tmp / "clip.mp4"
        src.write_bytes(b"mp4")
        st = src.stat()
        run2 = self.cat / "run-02"
        (run2 / "undated").mkdir(parents=True)
        (run2 / "undated" / "clip.mp4").write_bytes(b"mp4")
        (run2 / "undated" / "clip.txt").write_text(
            "ok\n", encoding="utf-8", newline="\n"
        )
        header = json.dumps(
            {
                "meta": True,
                "settings": cs_categorize_resume.resume_settings(self.settings),
            }
        )
        valid_row = json.dumps(
            _clip_row(
                str(src),
                "undated/clip.mp4",
                source_size=st.st_size,
                source_mtime_ns=st.st_mtime_ns,
                source_sha256="b" * 64,
            )
        )
        (run2 / "progress.jsonl").write_text(
            f"{header}\n{deep}\n{valid_row}\n", encoding="utf-8", newline="\n"
        )
        loaded = cs_categorize_resume.load_reusable(self.cat, self.settings)
        self.assertIn(src.resolve(), loaded)

    def test_same_size_sha256_mismatch_and_mtime_only_mismatch_invalidate(self) -> None:
        src = self.tmp / "clip.mp4"
        src.write_bytes(b"12345678")
        st = src.stat()
        self._seed_run("run-01", src, "a" * 64)

        # Same size + same mtime_ns + matching sha256 reuses.
        good_print = cs_area.InputPrint(
            size=st.st_size, mtime_ns=st.st_mtime_ns, sha256="a" * 64
        )
        self.assertEqual(
            len(
                cs_categorize_resume.load_reusable(
                    self.cat, self.settings, source_prints={src: good_print}
                )
            ),
            1,
        )

        # Same size + same mtime_ns + different sha256 MUST invalidate.
        bad_sha = cs_area.InputPrint(
            size=st.st_size, mtime_ns=st.st_mtime_ns, sha256="f" * 64
        )
        self.assertEqual(
            cs_categorize_resume.load_reusable(
                self.cat, self.settings, source_prints={src: bad_sha}
            ),
            {},
        )

        # Same size + same sha256 + different mtime_ns MUST invalidate (via prints & disk).
        bad_mtime = cs_area.InputPrint(
            size=st.st_size,
            mtime_ns=st.st_mtime_ns + 1_000_000_000,
            sha256="a" * 64,
        )
        self.assertEqual(
            cs_categorize_resume.load_reusable(
                self.cat, self.settings, source_prints={src: bad_mtime}
            ),
            {},
        )
        os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        self.assertEqual(
            cs_categorize_resume.load_reusable(self.cat, self.settings), {}
        )

    def test_run_dirs_returns_empty_on_iterdir_permission_error(self) -> None:
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            self.assertEqual(cs_categorize_resume._run_dirs(self.cat), [])


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
