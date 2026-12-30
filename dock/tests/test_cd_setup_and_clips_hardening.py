"""Regression tests for dock setup-models, clips validation, and NUL-path guards."""

from __future__ import annotations

import errno
import hashlib
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_DOCK_SRC = _HERE.parent / "src"
_CORE_SRC = _HERE.parent.parent / "src"
sys.path[:0] = [str(_DOCK_SRC), str(_CORE_SRC)]

import cd_doctor  # noqa: E402 - import follows sys.path bootstrap above
import cd_job  # noqa: E402 - same bootstrap
import cd_setup_models  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap


def _fake_spec(data: bytes = b"hello model") -> cd_setup_models.ModelSpec:
    """Build a ModelSpec matching *data*."""
    return cd_setup_models.ModelSpec(
        name="model.bin",
        url="https://example.invalid/model.bin",
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def _seams(models_dir: Path) -> cd_setup_models.SetupSeams:
    """Build SetupSeams that fail if download is unexpectedly invoked."""

    def _no_download(_spec: cd_setup_models.ModelSpec, _dest: Path) -> None:
        raise cd_setup_models.DownloadError("download should not be called")

    return cd_setup_models.SetupSeams(
        models_dir=lambda: models_dir,
        download=_no_download,
        which=lambda _name: None,
        ollama_pull=lambda _d, _m: (0, "ok"),
    )


class SetupModelsHardeningTests(unittest.TestCase):
    """TOCTOU OSError handling, hardened _file_sha256, and reparse check."""

    def test_setup_file_model_catches_toctou_oserror_during_inspection(self) -> None:
        data = b"model-bytes"
        spec = _fake_spec(data)
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            dest = models / spec.name
            dest.write_bytes(data)
            with mock.patch.object(
                cd_setup_models,
                "_file_sha256",
                side_effect=OSError(errno.ELOOP, "symlink swap"),
            ):
                result = cd_setup_models._setup_file_model(spec, models, _seams(models))
        self.assertEqual(result.status, "failed")
        self.assertIn("symlink swap", result.detail)

    def test_file_sha256_rejects_oversize_swap_during_read(self) -> None:
        spec = _fake_spec(b"12345")
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / spec.name
            # File has 10 bytes, but fstat lies and reports 5 bytes (simulated growth).
            dest.write_bytes(b"1234567890")
            real_fstat = os.fstat

            def _shrunk_fstat(fd: int) -> object:
                st = real_fstat(fd)
                return mock.Mock(
                    st_mode=st.st_mode,
                    st_dev=st.st_dev,
                    st_ino=st.st_ino,
                    st_size=spec.size,
                )

            with mock.patch.object(os, "fstat", side_effect=_shrunk_fstat):
                digest = cd_setup_models._file_sha256(dest, spec.size)
        self.assertIsNone(digest[0] if isinstance(digest, tuple) else digest)

    def test_file_sha256_rejects_reparse_point_and_non_regular_and_closes_fd(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "m.bin"
            dest.write_bytes(b"abc")
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            fake_reparse = mock.Mock(
                st_mode=stat.S_IFREG | 0o644,
                st_file_attributes=reparse_flag,
            )
            with (
                mock.patch.object(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, create=True
                ),
                mock.patch.object(os, "lstat", return_value=fake_reparse),
                self.assertRaises(OSError) as ctx,
            ):
                cd_setup_models._file_sha256(dest, 3)
            self.assertEqual(ctx.exception.errno, errno.ELOOP)

            fake_fifo = mock.Mock(st_mode=stat.S_IFIFO | 0o600, st_file_attributes=0)
            with (
                mock.patch.object(os, "lstat", return_value=fake_fifo),
                self.assertRaises(OSError) as ctx2,
            ):
                cd_setup_models._file_sha256(dest, 3)
            self.assertEqual(ctx2.exception.errno, errno.EINVAL)

            with (
                mock.patch.object(os, "fdopen", side_effect=OSError("fdopen failed")),
                mock.patch.object(os, "close", wraps=os.close) as close_mock,
                self.assertRaises(OSError),
            ):
                cd_setup_models._file_sha256(dest, 3)
            close_mock.assert_called_once()

            with (
                mock.patch.object(os, "fstat", return_value=fake_fifo),
                self.assertRaises(OSError) as ctx3,
            ):
                cd_setup_models._file_sha256(dest, 3)
            self.assertEqual(ctx3.exception.errno, errno.EINVAL)

            swapped = mock.Mock(
                st_mode=stat.S_IFREG | 0o644, st_dev=999, st_ino=999, st_size=3
            )
            with (
                mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
                mock.patch.object(os, "fstat", return_value=swapped),
                self.assertRaises(OSError) as ctx4,
            ):
                cd_setup_models._file_sha256(dest, 3)
            self.assertEqual(ctx4.exception.errno, errno.ELOOP)

    def test_setup_file_model_refuses_non_regular_file(self) -> None:
        spec = _fake_spec(b"abc")
        download_called = False

        def _track_download(_spec: cd_setup_models.ModelSpec, _dest: Path) -> None:
            nonlocal download_called
            download_called = True

        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_track_download,
                which=lambda _name: None,
                ollama_pull=lambda _d, _m: (0, "ok"),
            )
            fake_fifo = mock.Mock(st_mode=stat.S_IFIFO | 0o600, st_file_attributes=0)
            with mock.patch.object(os, "lstat", return_value=fake_fifo):
                result = cd_setup_models._setup_file_model(spec, models, seams)
        self.assertEqual(result.status, "failed")
        self.assertIn("not a regular file", result.detail)
        self.assertFalse(download_called)

    def test_write_verified_stream_closes_fd_when_fdopen_raises(self) -> None:
        data = b"verified-model"
        spec = _fake_spec(data)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / spec.name
            with (
                mock.patch.object(os, "fdopen", side_effect=OSError("fdopen failed")),
                mock.patch.object(os, "close", wraps=os.close) as close_mock,
                self.assertRaises(OSError),
            ):
                cd_setup_models.write_verified_stream(io.BytesIO(data), spec, dest)
            close_mock.assert_called_once()
            self.assertEqual(list(Path(tmp).glob(".model-*.tmp")), [])

    def test_setup_file_model_custom_model_checks_fstat_size(self) -> None:
        spec = _fake_spec(b"expected-bytes")
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            custom = models / "custom.bin"
            custom.write_bytes(b"")
            real_lstat = os.lstat

            def _nonzero_lstat(path: Path) -> object:
                st = real_lstat(path)
                if Path(path) == custom:
                    return mock.Mock(
                        st_mode=st.st_mode,
                        st_dev=st.st_dev,
                        st_ino=st.st_ino,
                        st_size=999,
                        st_file_attributes=0,
                    )
                return st

            with mock.patch.object(os, "lstat", side_effect=_nonzero_lstat):
                result = cd_setup_models._setup_file_model(
                    spec, models, _seams(models), {spec.name: custom}
                )
        self.assertEqual(result.status, "failed")
        self.assertIn("download should not be called", result.detail)

    def test_setup_file_model_error_detail_hides_full_path(self) -> None:
        spec = _fake_spec(b"abc")
        with tempfile.TemporaryDirectory() as tmp:
            secret_dir = Path(tmp) / "secret-parent-folder"
            secret_dir.mkdir()
            dest = secret_dir / spec.name
            dest.write_bytes(b"abc")
            with mock.patch.object(
                cd_setup_models,
                "_file_sha256",
                side_effect=OSError(errno.EACCES, "Permission denied", str(dest)),
            ):
                result = cd_setup_models._setup_file_model(
                    spec, secret_dir, _seams(secret_dir)
                )
        self.assertEqual(result.status, "failed")
        self.assertNotIn("secret-parent-folder", result.detail)
        self.assertIn(spec.name, result.detail)

    def test_write_verified_stream_rejects_reparse_point_before_replace(self) -> None:
        data = b"verified-model"
        spec = _fake_spec(data)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / spec.name
            calls = 0

            def _lstat_then_reparse(path: Path) -> object:
                nonlocal calls
                if Path(path) == dest:
                    calls += 1
                    if calls == 1:
                        raise FileNotFoundError(str(dest))
                    return mock.Mock(
                        st_mode=stat.S_IFREG | 0o644,
                        st_file_attributes=reparse_flag,
                    )
                return os.lstat(path)

            with (
                mock.patch.object(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, create=True
                ),
                mock.patch.object(
                    cd_setup_models.os, "lstat", side_effect=_lstat_then_reparse
                ),
                self.assertRaisesRegex(cd_setup_models.DownloadError, "symlink"),
            ):
                cd_setup_models.write_verified_stream(io.BytesIO(data), spec, dest)

    def test_round4_setup_models_redaction_sanitization_and_tmpdir_guard(self) -> None:
        import subprocess
        import urllib.request

        spec = _fake_spec(b"abc")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / "secret-dl" / spec.name
            opener = mock.Mock()
            opener.open.side_effect = OSError(errno.EACCES, "denied", str(dest))
            with (
                mock.patch.object(urllib.request, "build_opener", return_value=opener),
                self.assertRaises(cd_setup_models.DownloadError) as dl_ctx,
            ):
                cd_setup_models._default_download(spec, dest)
            self.assertIn(f"'{dest}'", str(dl_ctx.exception))
            ollama_dir = root / "secret-ollama" / "models"
            pull_res = subprocess.CompletedProcess(
                ["ollama"], 1, "", f"open {ollama_dir / 'blobs'}: denied\n"
            )
            code, detail = cd_setup_models.pull_via_private_server(
                ollama_dir, "qwen2.5vl:3b",
                start_server=lambda _d, **_kw: mock.Mock(port=11439),
                run_cmd=lambda _a, **_kw: pull_res,  # type: ignore[arg-type]
                find_tool=lambda _n: "/usr/local/bin/ollama",
            )  # fmt: skip
            self.assertEqual(code, 1)
            self.assertNotIn("secret-ollama", detail)
            err_tmp = OSError(errno.EACCES, "no tmp", str(ollama_dir / "tmp"))
            with mock.patch.object(tempfile, "TemporaryDirectory", side_effect=err_tmp):
                code_t, detail_t = cd_setup_models.pull_via_private_server(
                    ollama_dir, "qwen2.5vl:3b", find_tool=lambda _n: "/usr/bin/ollama"
                )
            self.assertEqual(code_t, 1)
            self.assertIn("could not create Ollama log folder", detail_t)
            self.assertNotIn("secret-ollama", detail_t)
            buf = io.StringIO()
            code_s, _res = cd_setup_models.run_setup_models(
                caption_model="bad\nmodel\x1b[31m",
                manifest=(spec,), seams=_seams(root), stream=buf,
            )  # fmt: skip
            self.assertEqual(code_s, 1)
            self.assertNotIn("\x1b", buf.getvalue())
            self.assertNotIn("bad\nmodel", buf.getvalue())


class LatestClipsAndSplitsTests(unittest.TestCase):
    """_latest_clips_dir validates all listed/planned clips; splits_for filters."""

    def test_latest_clips_dir_skips_partial_clips2_for_complete_clips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tape = root / "tape.mp4"
            tape.write_bytes(b"tape")
            run_dir = root / "run-01"
            run_dir.mkdir()
            plan = cs_plan.Plan(
                tape=cs_plan.tape_id(tape, ProbeFacts(20.0, 30.0, 640, 480, False)),
                slug="tape",
                stamp_box=None,
                settings={},
                boundaries=(),
                rejected=(),
                clips=(
                    cs_plan.PlanClip(1, 0.0, 10.0, (), None),
                    cs_plan.PlanClip(2, 10.0, 20.0, (), None),
                ),
                tool_version="1",
            )
            cs_plan.save_plan(run_dir / cd_job.PLAN_NAME, plan)

            clips1 = run_dir / "clips"
            clips1.mkdir()
            (clips1 / "tape_clip01.mp4").write_bytes(b"c1")
            (clips1 / "tape_clip02.mp4").write_bytes(b"c2")
            (run_dir / "splits.csv").write_text(
                "index,file,start,end\n"
                "1,clips/tape_clip01.mp4,0.0,10.0\n"
                "2,clips/tape_clip02.mp4,10.0,20.0\n",
                encoding="utf-8",
                newline="\n",
            )

            # Partial re-cut: splits-2.csv row 1 names clips-2, but clip02 is missing.
            clips2 = run_dir / "clips-2"
            clips2.mkdir()
            (clips2 / "tape_clip01.mp4").write_bytes(b"c1")
            (run_dir / "splits-2.csv").write_text(
                "index,file,start,end\n1,clips-2/tape_clip01.mp4,0.0,10.0\n",
                encoding="utf-8",
                newline="\n",
            )

            chosen = cd_job._latest_clips_dir(run_dir)
            self.assertEqual(chosen, (clips1, 2))

    def test_splits_for_ignores_symlinked_splits_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            clips = run_dir / "clips"
            clips.mkdir()
            (clips / "a.mp4").write_bytes(b"a")
            bad = run_dir / "splits.csv"
            bad.write_text(
                "index,file,start,end\n1,clips/a.mp4,0.0,1.0\n",
                encoding="utf-8",
                newline="\n",
            )
            with (
                mock.patch.object(Path, "is_symlink", return_value=True),
                self.assertRaises(cd_job.JobFailed),
            ):
                cd_job.splits_for(clips)

    def test_latest_clips_dir_corrupt_plan_unmatched_and_bad_splits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            clips = run_dir / "clips"
            clips.mkdir()
            (run_dir / cd_job.PLAN_NAME).write_text("{", encoding="utf-8", newline="\n")
            self.assertIsNone(cd_job._latest_clips_dir(run_dir))

            (run_dir / cd_job.PLAN_NAME).unlink()
            self.assertIsNone(cd_job._latest_clips_dir(run_dir))

            bad_csv = run_dir / "splits.csv"
            bad_csv.write_bytes(b"\xff\xfe")
            with self.assertRaises(cd_job.JobFailed):
                cd_job.splits_for(clips)

    def test_latest_clips_dir_fails_closed_on_symlinked_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run-01"
            run_dir.mkdir()
            clips2 = run_dir / "clips-2"
            clips2.mkdir()
            (clips2 / "tape_clip01.mp4").write_bytes(b"c1")
            (run_dir / "splits-2.csv").write_text(
                "index,file,start,end\n1,clips-2/tape_clip01.mp4,0.0,10.0\n",
                encoding="utf-8",
                newline="\n",
            )
            outside = root / "outside-plan.json"
            outside.write_text("{}", encoding="utf-8", newline="\n")
            plan_path = run_dir / cd_job.PLAN_NAME
            plan_path.symlink_to(outside)
            self.assertIsNone(cd_job._latest_clips_dir(run_dir))

    def test_splits_for_validates_full_pair_and_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tape = root / "tape.mp4"
            tape.write_bytes(b"tape")
            run_dir = root / "run-01"
            run_dir.mkdir()
            plan = cs_plan.Plan(
                tape=cs_plan.tape_id(tape, ProbeFacts(20.0, 30.0, 640, 480, False)),
                slug="tape",
                stamp_box=None,
                settings={},
                boundaries=(),
                rejected=(),
                clips=(
                    cs_plan.PlanClip(1, 0.0, 10.0, (), None),
                    cs_plan.PlanClip(2, 10.0, 20.0, (), None),
                ),
                tool_version="1",
            )
            plan_path = run_dir / cd_job.PLAN_NAME
            cs_plan.save_plan(plan_path, plan)
            clips = run_dir / "clips"
            clips.mkdir()
            (clips / "tape_clip01.mp4").write_bytes(b"c1")
            # Missing clip02: splits_for must reject partial pair against plan.json.
            (run_dir / "splits.csv").write_text(
                "index,file,start,end\n1,clips/tape_clip01.mp4,0.0,10.0\n",
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaises(cd_job.JobFailed):
                cd_job.splits_for(clips)

            # Corrupt plan.json must fail closed.
            plan_path.unlink()
            plan_path.write_text("{", encoding="utf-8", newline="\n")
            with self.assertRaises(cd_job.JobFailed):
                cd_job.splits_for(clips)

            # Symlinked plan.json must fail closed.
            outside = root / "outside.json"
            outside.write_text("{}", encoding="utf-8", newline="\n")
            plan_path.unlink()
            plan_path.symlink_to(outside)
            with self.assertRaises(cd_job.JobFailed):
                cd_job.splits_for(clips)

    def test_latest_clips_dir_ignores_part_mp4_files_and_handles_glob_oserror(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            clips = run_dir / "clips"
            clips.mkdir()
            (clips / "tape_clip01.mp4").write_bytes(b"c1")
            (clips / "tape_clip02.part.mp4").write_bytes(b"partial")
            (run_dir / "splits.csv").write_text(
                "index,file,start,end\n1,clips/tape_clip01.mp4,0.0,10.0\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(cd_job._latest_clips_dir(run_dir), (clips, 1))

            with mock.patch.object(Path, "glob", side_effect=OSError("perm")):
                self.assertIsNone(cd_job._latest_clips_dir(run_dir))


class DoctorNulPathTests(unittest.TestCase):
    """cd_doctor guards work and models_dir against NUL bytes."""

    def test_run_doctor_handles_nul_work_and_models_dir(self) -> None:
        seams = cd_doctor.DoctorSeams(
            find_spec=lambda _m: object(),
            which=lambda name: "ollama" if name == "ollama" else None,
            models_dir=lambda: Path("bad\x00models"),
            ollama_has_model=lambda _d, _m: False,
        )
        out = io.StringIO()
        code, checks = cd_doctor.run_doctor(
            work=Path("bad\x00work"), seams=seams, stream=out
        )
        self.assertEqual(code, 1)
        by_id = {c.id: c for c in checks}
        for check_id in ("work", "whisper-model", "vad-model", "ollama-models"):
            self.assertEqual(by_id[check_id].status, "fail")
            self.assertIn("invalid", by_id[check_id].detail)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
