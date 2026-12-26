"""Regression tests for Wave 2A dock hardening (CAM-04, CAM-10, CAM-11, CAM-12)."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_DOCK_SRC = _HERE.parent / "src"
_CORE_SRC = _HERE.parents[1] / "src"
sys.path[:0] = [str(_DOCK_SRC), str(_CORE_SRC)]

import cd_doctor  # noqa: E402 - import follows the sys.path bootstrap above
import cd_job  # noqa: E402 - same bootstrap
import cd_review_server  # noqa: E402 - same bootstrap
import cd_setup_models  # noqa: E402 - same bootstrap


class Cam04DockLatestClipsTests(unittest.TestCase):
    """CAM-04 (dock): _latest_clips_dir skips partial clips-2 with no matching splits CSV."""

    def test_skips_unpaired_clips_2_and_picks_paired_clips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run-01"
            clips1 = run / "clips"
            clips2 = run / "clips-2"
            clips1.mkdir(parents=True)
            clips2.mkdir(parents=True)
            (clips1 / "tape_clip01.mp4").write_bytes(b"c1")
            (clips2 / "tape_clip01.mp4").write_bytes(b"partial")
            # No splits.csv at all -> returns None even when clips* dirs exist.
            self.assertIsNone(cd_job._latest_clips_dir(run))
            (run / "splits.csv").write_text(
                "clip,file,start,end,duration,flags,first_stamp\n"
                "1,clips/tape_clip01.mp4,0.000,10.000,10.000,,\n",
                encoding="utf-8",
                newline="\n",
            )
            found = cd_job._latest_clips_dir(run)
            self.assertEqual(found, (clips1, 1))


class Cam10SetupModelsIntegrityTests(unittest.TestCase):
    """CAM-10: _setup_file_model verifies SHA-256 and write_verified_stream re-checks symlink."""

    def test_existing_file_with_same_size_but_wrong_sha_is_redownloaded(self) -> None:
        good = b"good-model-bytes"
        bad = b"evil-model-bytes"
        spec = cd_setup_models.ModelSpec(
            name="m.bin",
            url="https://example.invalid/m.bin",
            size=len(good),
            sha256=hashlib.sha256(good).hexdigest(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp)
            dest = models_dir / spec.name
            dest.write_bytes(bad)
            downloaded: list[Path] = []

            def fake_download(s: cd_setup_models.ModelSpec, d: Path) -> None:
                downloaded.append(d)
                d.write_bytes(good)

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models_dir,
                download=fake_download,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, "ok"),
            )
            result = cd_setup_models._setup_file_model(spec, models_dir, seams)
            self.assertEqual(result.status, "downloaded")
            self.assertEqual(downloaded, [dest])

    def test_write_verified_stream_rechecks_symlink_before_replace(self) -> None:
        payload = b"verified-bytes"
        spec = cd_setup_models.ModelSpec(
            name="m.bin",
            url="https://example.invalid/m.bin",
            size=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / spec.name
            checks = 0

            def fake_lstat(path: Path) -> object:
                nonlocal checks
                if Path(path) == dest:
                    checks += 1
                    if checks >= 2:
                        return mock.Mock(
                            st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0
                        )
                    raise FileNotFoundError(str(dest))
                return os.lstat(path)

            with (
                mock.patch.object(cd_setup_models.os, "lstat", side_effect=fake_lstat),
                self.assertRaises(cd_setup_models.DownloadError),
            ):
                cd_setup_models.write_verified_stream(io.BytesIO(payload), spec, dest)
            self.assertGreaterEqual(checks, 2)


class Cam11DockArrowSplitTests(unittest.TestCase):
    """CAM-11 (dock): _clips_folder splits from the right when tape name holds ' -> '."""

    def test_ok_line_with_arrow_in_tape_name(self) -> None:
        tape = Path("/tapes/a -> b.mp4")
        line = "OK /other/a -> b.mp4 -> /work/run-01/clips (3 clips)"
        finished = cd_job.Finished(code=0, lines=[line], errors=[])
        self.assertEqual(
            cd_job._clips_folder(tape, finished), (Path("/work/run-01/clips"), 3)
        )


class Cam12DockHardeningTests(unittest.TestCase):
    """CAM-12 (dock): NUL check in cd_doctor, asset cap and NaN rejection in cd_review_server."""

    def test_doctor_rejects_nul_in_model_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seams = cd_doctor.DoctorSeams(
                find_spec=lambda _n: object(),
                which=lambda n: f"/usr/bin/{n}",
                models_dir=lambda: Path(tmp),
                ollama_has_model=lambda _d, _m: True,
            )
            buf = io.StringIO()
            code, checks = cd_doctor.run_doctor(
                whisper_model=Path("bad\x00w.bin"),
                vad_model=Path("bad\x00v.bin"),
                ollama_models=Path("bad\x00o"),
                seams=seams,
                stream=buf,
            )
            self.assertEqual(code, 1)
            by_id = {c.id: c for c in checks}
            self.assertEqual(by_id["whisper-model"].status, "fail")
            self.assertEqual(by_id["vad-model"].status, "fail")
            self.assertEqual(by_id["ollama-models"].status, "fail")

    def test_review_server_caps_asset_size_and_rejects_nan_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            big = root / "big.js"
            big.write_bytes(b"a" * (cd_review_server.MAX_ASSET_BYTES + 1))
            self.assertIsNone(cd_review_server._read_regular_bytes(big))

            token = "tok-123"
            handler_cls = cd_review_server.make_handler(
                token=token,
                port=0,
                index_bytes=b"<html></html>",
                web_root=root,
                run_dir=root,
                tape=root / "t.mp4",
                dispatcher=lambda _a, _b: {"exit": 0, "bad": float("nan")},
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = server.server_address[1]
            # Rebind handler with actual port.
            server.RequestHandlerClass = cd_review_server.make_handler(
                token=token,
                port=port,
                index_bytes=b"<html></html>",
                web_root=root,
                run_dir=root,
                tape=root / "t.mp4",
                dispatcher=lambda _a, _b: {"exit": 0, "bad": float("nan")},
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/action",
                    data=b'{"id":"1","action":"doctor","request":{"x":NaN}}',
                    headers={
                        "Host": f"127.0.0.1:{port}",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Sec-Fetch-Site": "same-origin",
                        cd_review_server.TOKEN_HEADER: token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(caught.exception.code, 400)
                caught.exception.close()

                # Also verify allow_nan=False rejects NaN in backend reply with 500.
                req_ok = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/action",
                    data=b'{"id":"2","action":"doctor","request":{}}',
                    headers={
                        "Host": f"127.0.0.1:{port}",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Sec-Fetch-Site": "same-origin",
                        cd_review_server.TOKEN_HEADER: token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as caught2:
                    urllib.request.urlopen(req_ok, timeout=5)
                self.assertEqual(caught2.exception.code, 500)
                caught2.exception.close()
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
