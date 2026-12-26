"""Regression tests for core I/O and resume hardening (resume, clean_run, probe, keep, discover, audio_step, names)."""

from __future__ import annotations

import errno
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_audio_step  # noqa: E402 - import follows sys.path bootstrap above
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_discover  # noqa: E402 - same bootstrap
import cs_keep  # noqa: E402 - same bootstrap
import cs_names  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_resume  # noqa: E402 - same bootstrap
from cs_types import CutCandidate, FrameScores  # noqa: E402 - same bootstrap


class CoreIoHardeningTests(unittest.TestCase):
    """Regression tests for minor findings in core camsplit modules."""

    def test_resume_uninert_preserves_quote_on_non_formula_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            clips = run / "'clips"
            clips.mkdir()
            (clips / "tape_clip01.mp4").write_bytes(b"clip")
            splits = run / "splits.csv"
            splits.write_text(
                "index,file,start,end\n1,'clips/tape_clip01.mp4,0.0,1.0\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertTrue(
                cs_resume.splits_matches_pair(
                    splits, {"'clips": clips}, {"tape_clip01.mp4"}
                )
            )
            hidden = run / "splits-hidden.csv"
            hidden.write_text(
                "index,file,start,end\n1,'clips/.hidden.mp4,0.0,1.0\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertFalse(
                cs_resume.splits_matches_pair(hidden, {"'clips": clips}, None)
            )

    def test_resume_splits_matches_pair_rejects_unsafe_chars_and_reparse_points(
        self,
    ) -> None:
        self.assertFalse(hasattr(cs_resume, "_splits_matches_pair"))
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            clips = run / "clips"
            clips.mkdir()
            clip = clips / "tape_clip01.mp4"
            clip.write_bytes(b"clip")
            for bad_cell in (
                "clips/C:evil.mp4",
                "C:clips/tape_clip01.mp4",
                "clips\\tape_clip01.mp4",
                "clips/sub\\evil.mp4",
                "clips/a/b.mp4",
                "../tape_clip01.mp4",
                "./tape_clip01.mp4",
            ):
                splits = run / "splits.csv"
                splits.write_text(
                    f"index,file,start,end\n1,{bad_cell},0.0,1.0\n",
                    encoding="utf-8",
                    newline="\n",
                )
                self.assertFalse(
                    cs_resume.splits_matches_pair(
                        splits, {"clips": clips, ".": clips}, None
                    ),
                    msg=f"expected rejection for {bad_cell!r}",
                )

            good = run / "splits-good.csv"
            good.write_text(
                "index,file,start,end\n1,clips/tape_clip01.mp4,0.0,1.0\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertFalse(
                cs_resume.splits_matches_pair(good, {"clips-2": clips}, None)
            )
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            real_lstat = os.lstat

            def _reparse_clip(path: Path) -> object:
                if Path(path) == clip:
                    return mock.Mock(
                        st_mode=stat.S_IFREG | 0o644,
                        st_file_attributes=reparse_flag,
                    )
                return real_lstat(path)

            with (
                mock.patch.object(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, create=True
                ),
                mock.patch.object(os, "lstat", side_effect=_reparse_clip),
            ):
                self.assertTrue(cs_resume.is_symlink_or_reparse(clip))
                self.assertFalse(
                    cs_resume.splits_matches_pair(
                        good, {"clips": clips}, {"tape_clip01.mp4"}
                    )
                )

    def test_os_error_reason_handles_non_utf8_bytes_filename(self) -> None:
        exc = OSError(errno.ENOENT, "No such file", b"/secret/\xff/clip.mp4")
        reason = cs_clean_run.os_error_reason(exc)
        self.assertEqual(reason, "clip.mp4: No such file")

    def test_stream_duration_rejects_negative_value(self) -> None:
        self.assertIsNone(cs_probe._stream_duration({"duration": "-1.5"}))
        self.assertEqual(cs_probe._stream_duration({"duration": "0.0"}), 0.0)

    def test_keep_copy_file_closes_fd_when_fdopen_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "in.mp4"
            src.write_bytes(b"data")
            item = cs_keep.KeptFile(src, Path("in.mp4"), root / "out.mp4")
            with (
                mock.patch.object(os, "fdopen", side_effect=OSError("fdopen failed")),
                mock.patch.object(os, "close", wraps=os.close) as close_mock,
                self.assertRaises(OSError),
            ):
                cs_keep._copy_one(item)
            close_mock.assert_called_once()

    def test_discover_skips_symlink_pointing_to_hidden_or_output_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hidden = root / ".hidden.mp4"
            hidden.write_bytes(b"h")
            link = root / "visible.mp4"
            real_is_symlink = Path.is_symlink
            real_resolve = Path.resolve

            def fake_is_symlink(self_p: Path) -> bool:
                return True if self_p == link else real_is_symlink(self_p)

            def fake_resolve(self_p: Path, strict: bool = False) -> Path:
                if self_p == link:
                    return real_resolve(hidden, strict=strict)
                return real_resolve(self_p, strict=strict)

            link.write_bytes(b"placeholder")
            with (
                mock.patch.object(Path, "is_symlink", fake_is_symlink),
                mock.patch.object(Path, "resolve", fake_resolve),
            ):
                found = cs_discover.discover_tapes(root, recursive=True)
            self.assertEqual(found, [])

    def test_audio_step_caps_candidate_count(self) -> None:
        n = cs_audio_step.MAX_CANDIDATES + 50
        cuts = [CutCandidate(t=float(i), source="cut") for i in range(1, n + 1)]
        frames = FrameScores(
            seconds=tuple(float(i) for i in range(1, n + 1)),
            scores=tuple(0.1 for _ in range(n)),
            skips=tuple(0.0 for _ in range(n)),
        )
        called: list[float] = []

        def fake_step(_path: Path, t: float, _dur: float) -> float:
            called.append(t)
            return 0.5

        with mock.patch.object(cs_audio_step, "audio_step_at", side_effect=fake_step):
            cs_audio_step.measure_audio_steps(Path("t.mp4"), 5000.0, True, cuts, frames)
        self.assertEqual(len(called), cs_audio_step.MAX_CANDIDATES)

    def test_machine_folders_includes_resolved_forms(self) -> None:
        fake_tmp = Path("/var/folders/tmp")
        resolved_tmp = Path("/private/var/folders/tmp")
        with (
            mock.patch.object(
                cs_names.tempfile, "gettempdir", return_value=str(fake_tmp)
            ),
            mock.patch.object(
                Path,
                "resolve",
                lambda self_p: resolved_tmp if self_p == fake_tmp else self_p,
            ),
        ):
            folders = cs_names.machine_folders()
        self.assertIn(fake_tmp, folders)
        self.assertIn(resolved_tmp, folders)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
