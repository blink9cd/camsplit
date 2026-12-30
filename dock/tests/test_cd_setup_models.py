"""Tests for camsplit's in-app setup-models downloader and Ollama model puller."""

from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dock_case  # noqa: E402, F401 - imported for sys.path side effect

import cd_setup_models  # noqa: E402 - dock/src, on sys.path through dock_case


def _fake_manifest() -> tuple[cd_setup_models.ModelSpec, ...]:
    """Two small deterministic model specs for unit tests."""
    payload_a = b"whisper-bytes-v1"
    payload_b = b"vad-bytes-v1"
    return (
        cd_setup_models.ModelSpec(
            name="ggml-large-v3-turbo.bin",
            url="https://example.invalid/whisper.bin",
            size=len(payload_a),
            sha256=hashlib.sha256(payload_a).hexdigest(),
        ),
        cd_setup_models.ModelSpec(
            name="ggml-silero-v6.2.0.bin",
            url="https://example.invalid/vad.bin",
            size=len(payload_b),
            sha256=hashlib.sha256(payload_b).hexdigest(),
        ),
    )


class SetupModelsTest(unittest.TestCase):
    """Setup models downloads/verifies Whisper + VAD models and pulls Ollama caption model."""

    def test_all_present_skips_downloads_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            specs = _fake_manifest()
            (models / specs[0].name).write_bytes(b"whisper-bytes-v1")
            (models / specs[1].name).write_bytes(b"vad-bytes-v1")
            called: list[str] = []
            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=lambda spec, _dest: called.append(spec.name),
                which=lambda _n: "/usr/bin/ollama",
                ollama_pull=lambda _d, _m: (0, "pulled"),
            )
            buf = io.StringIO()
            code, results = cd_setup_models.run_setup_models(
                manifest=specs, seams=seams, stream=buf
            )
            self.assertEqual(code, 0)
            self.assertEqual(called, [])
            self.assertEqual(len(results), 3)
            self.assertIn("models: 3 ready · 0 failed", buf.getvalue())

    def test_downloads_missing_models_and_verifies_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            specs = _fake_manifest()
            payloads = {
                specs[0].name: b"whisper-bytes-v1",
                specs[1].name: b"vad-bytes-v1",
            }

            def _dl(spec: cd_setup_models.ModelSpec, dest: Path) -> None:
                cd_setup_models.write_verified_stream(
                    io.BytesIO(payloads[spec.name]), spec, dest
                )

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_dl,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, ""),
            )
            buf = io.StringIO()
            code, results = cd_setup_models.run_setup_models(
                manifest=specs, seams=seams, stream=buf
            )
            self.assertEqual(code, 0)
            self.assertEqual((models / specs[0].name).read_bytes(), b"whisper-bytes-v1")
            self.assertEqual((models / specs[1].name).read_bytes(), b"vad-bytes-v1")
            self.assertEqual(results[0].status, "downloaded")
            self.assertEqual(
                results[0].as_dict(),
                {
                    "name": specs[0].name,
                    "status": "downloaded",
                    "detail": "verified SHA-256",
                },
            )
            self.assertEqual(results[2].status, "skipped")
            self.assertIn("models: 2 ready · 0 failed", buf.getvalue())

    def test_download_hash_mismatch_and_oversize_fail_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            spec = _fake_manifest()[0]
            dest = models / spec.name
            with self.assertRaises(cd_setup_models.DownloadError):
                cd_setup_models.write_verified_stream(
                    io.BytesIO(b"wrong-bytes-1234"), spec, dest
                )
            self.assertFalse(dest.exists())
            with self.assertRaises(cd_setup_models.DownloadError):
                cd_setup_models.write_verified_stream(
                    io.BytesIO(b"x" * (spec.size + 5)), spec, dest
                )
            self.assertFalse(dest.exists())
            with self.assertRaises(cd_setup_models.DownloadError):
                cd_setup_models.write_verified_stream(io.BytesIO(b"short"), spec, dest)
            self.assertFalse(dest.exists())

    def test_download_error_and_ollama_failure_report_failed_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            specs = _fake_manifest()

            def _fail_dl(spec: cd_setup_models.ModelSpec, _dest: Path) -> None:
                raise cd_setup_models.DownloadError(f"network error for {spec.name}")

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_fail_dl,
                which=lambda _n: "/usr/bin/ollama",
                ollama_pull=lambda _d, _m: (1, "pull refused"),
            )
            buf = io.StringIO()
            code, results = cd_setup_models.run_setup_models(
                manifest=specs, seams=seams, stream=buf
            )
            self.assertEqual(code, 1)
            self.assertTrue(all(r.status == "failed" for r in results))
            self.assertIn("models: 0 ready · 3 failed", buf.getvalue())

    def test_cloud_caption_model_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            specs = _fake_manifest()
            (models / specs[0].name).write_bytes(b"whisper-bytes-v1")
            (models / specs[1].name).write_bytes(b"vad-bytes-v1")
            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=lambda _s, _d: None,
                which=lambda _n: "/usr/bin/ollama",
                ollama_pull=lambda _d, _m: (0, ""),
            )
            buf = io.StringIO()
            code, results = cd_setup_models.run_setup_models(
                caption_model="qwen:cloud",
                manifest=specs,
                seams=seams,
                stream=buf,
            )
            self.assertEqual(code, 1)
            self.assertEqual(results[-1].status, "failed")
            self.assertIn("models: 2 ready · 1 failed", buf.getvalue())

    def test_https_redirect_handler_refuses_http(self) -> None:
        handler = cd_setup_models.HttpsOnlyRedirectHandler()
        with self.assertRaises(cd_setup_models.DownloadError):
            handler.redirect_request(
                req=None,  # type: ignore[arg-type]
                fp=None,  # type: ignore[arg-type]
                code=302,
                msg="Found",
                headers={},  # type: ignore[arg-type]
                newurl="http://example.invalid/bad.bin",
            )

    def test_validate_download_url_refuses_non_https(self) -> None:
        cd_setup_models.validate_download_url("https://example.invalid/model.bin")
        with self.assertRaises(cd_setup_models.DownloadError):
            cd_setup_models.validate_download_url("http://example.invalid/model.bin")

    def test_truncated_existing_file_is_redownloaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            specs = _fake_manifest()
            # Truncated file should NOT be treated as present.
            (models / specs[0].name).write_bytes(b"short")
            (models / specs[1].name).write_bytes(b"vad-bytes-v1")
            downloaded: list[str] = []

            def _dl(spec: cd_setup_models.ModelSpec, dest: Path) -> None:
                downloaded.append(spec.name)
                cd_setup_models.write_verified_stream(
                    io.BytesIO(b"whisper-bytes-v1"), spec, dest
                )

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_dl,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, ""),
            )
            code, results = cd_setup_models.run_setup_models(
                manifest=specs, seams=seams, stream=io.StringIO()
            )
            self.assertEqual(code, 0)
            self.assertEqual(downloaded, [specs[0].name])
            self.assertEqual(results[0].status, "downloaded")

    def test_custom_whisper_and_vad_model_paths_are_honored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "default-models"
            custom_w = root / "custom" / "my-whisper.bin"
            custom_v = root / "custom" / "my-vad.bin"
            specs = _fake_manifest()
            payloads = {
                specs[0].name: b"whisper-bytes-v1",
                specs[1].name: b"vad-bytes-v1",
            }
            targets: list[Path] = []

            def _dl(spec: cd_setup_models.ModelSpec, dest: Path) -> None:
                targets.append(dest)
                cd_setup_models.write_verified_stream(
                    io.BytesIO(payloads[spec.name]), spec, dest
                )

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_dl,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, ""),
            )
            code, results = cd_setup_models.run_setup_models(
                whisper_model=custom_w,
                vad_model=custom_v,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code, 0)
            self.assertEqual(targets, [custom_w, custom_v])
            self.assertEqual(custom_w.read_bytes(), b"whisper-bytes-v1")
            self.assertEqual(custom_v.read_bytes(), b"vad-bytes-v1")
            self.assertEqual(
                [r.status for r in results[:2]], ["downloaded", "downloaded"]
            )

            # Re-running with differently-named existing custom model preserves it without re-downloading.
            custom_w.write_bytes(b"user-supplied-custom-whisper-model")
            targets.clear()
            code2, results2 = cd_setup_models.run_setup_models(
                whisper_model=custom_w,
                vad_model=custom_v,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code2, 0)
            self.assertEqual(targets, [])
            self.assertEqual([r.status for r in results2[:2]], ["present", "present"])

            # Refuse identical whisper/vad paths, symlinks, directories, and NUL paths.
            code_same, res_same = cd_setup_models.run_setup_models(
                whisper_model=custom_w,
                vad_model=custom_w,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code_same, 1)
            self.assertEqual([r.status for r in res_same[:2]], ["failed", "failed"])

            sym_w = root / "sym-w.bin"
            sym_w.symlink_to(custom_w)
            dir_v = root / "dir-v"
            dir_v.mkdir()
            code_bad, res_bad = cd_setup_models.run_setup_models(
                whisper_model=sym_w,
                vad_model=dir_v,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code_bad, 1)
            self.assertEqual([r.status for r in res_bad[:2]], ["failed", "failed"])
            with self.assertRaises(cd_setup_models.DownloadError):
                cd_setup_models.write_verified_stream(
                    io.BytesIO(b"whisper-bytes-v1"), specs[0], sym_w
                )

            code_nul, res_nul = cd_setup_models.run_setup_models(
                whisper_model=Path("bad\x00path.bin"),
                vad_model=custom_v,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code_nul, 1)
            self.assertEqual(res_nul[0].status, "failed")

    def test_single_custom_default_and_symlinked_parent_collisions_are_refused(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "default-models"
            specs = _fake_manifest()
            downloaded: list[Path] = []

            def _dl(_spec: cd_setup_models.ModelSpec, dest: Path) -> None:
                downloaded.append(dest)

            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models,
                download=_dl,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, ""),
            )
            # Single custom whisper path pointing at the default VAD model path.
            code1, res1 = cd_setup_models.run_setup_models(
                whisper_model=models / specs[1].name,
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code1, 1)
            self.assertEqual([r.status for r in res1[:2]], ["failed", "failed"])
            self.assertEqual(downloaded, [])

            # Symlinked parent directory resolving to the same destination file.
            real_dir = root / "real-dir"
            real_dir.mkdir()
            link_dir = root / "link-dir"
            link_dir.symlink_to(real_dir, target_is_directory=True)
            code2, res2 = cd_setup_models.run_setup_models(
                whisper_model=real_dir / "shared.bin",
                vad_model=link_dir / "shared.bin",
                manifest=specs,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code2, 1)
            self.assertEqual([r.status for r in res2[:2]], ["failed", "failed"])
            self.assertEqual(downloaded, [])

    def test_pull_via_private_server_starts_pulls_with_env_and_stops(self) -> None:
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            ollama_dir = Path(tmp) / "ollama"
            stopped: list[bool] = []
            seen_env: dict[str, str] = {}
            seen_argv: list[str] = []

            class _FakeServer:
                port = 11439

                def stop(self) -> None:
                    stopped.append(True)

            def _fake_run(
                argv: list[str], *, timeout: float, env: dict[str, str]
            ) -> subprocess.CompletedProcess[str]:
                seen_argv.extend(argv)
                seen_env.update(env)
                return subprocess.CompletedProcess(
                    argv, 0, stdout="success\n", stderr=""
                )

            code, detail = cd_setup_models.pull_via_private_server(
                ollama_dir,
                "qwen2.5vl:3b",
                start_server=lambda _d, **_kw: _FakeServer(),  # type: ignore[arg-type, return-value]
                run_cmd=_fake_run,
                find_tool=lambda _name: "/usr/local/bin/ollama",
            )
            self.assertEqual((code, detail), (0, "success"))
            self.assertEqual(stopped, [True])
            self.assertEqual(
                seen_argv, ["/usr/local/bin/ollama", "pull", "qwen2.5vl:3b"]
            )
            self.assertEqual(seen_env["OLLAMA_HOST"], "127.0.0.1:11439")
            self.assertEqual(seen_env["OLLAMA_NO_CLOUD"], "1")
            self.assertEqual(seen_env["OLLAMA_MODELS"], str(ollama_dir))

            def _timeout_run(
                argv: list[str], *, timeout: float, env: dict[str, str]
            ) -> subprocess.CompletedProcess[str]:
                raise subprocess.TimeoutExpired(argv, timeout)

            # Also verify server is stopped even when pull raises TimeoutExpired.
            stopped.clear()
            code2, detail2 = cd_setup_models.pull_via_private_server(
                ollama_dir,
                "qwen2.5vl:3b",
                start_server=lambda _d, **_kw: _FakeServer(),  # type: ignore[arg-type, return-value]
                run_cmd=_timeout_run,
                find_tool=lambda _name: "/usr/local/bin/ollama",
            )
            self.assertEqual(code2, 1)
            self.assertIn("TimeoutExpired", detail2)
            self.assertEqual(stopped, [True])

            from cs_errors import CamsplitError

            code3, detail3 = cd_setup_models.pull_via_private_server(
                ollama_dir,
                "qwen2.5vl:3b",
                start_server=lambda _d, **_kw: (_ for _ in ()).throw(
                    OSError(13, "permission denied", str(ollama_dir / "serve.log"))
                ),
                run_cmd=_fake_run,
                find_tool=lambda _name: "/usr/local/bin/ollama",
            )
            self.assertEqual(code3, 1)
            self.assertIn("could not start private Ollama server", detail3)
            self.assertNotIn(str(ollama_dir.parent), detail3)

            code3b, detail3b = cd_setup_models.pull_via_private_server(
                ollama_dir,
                "qwen2.5vl:3b",
                start_server=lambda _d, **_kw: (_ for _ in ()).throw(
                    CamsplitError("server exited early")
                ),
                run_cmd=_fake_run,
                find_tool=lambda _name: "/usr/local/bin/ollama",
            )
            self.assertEqual(code3b, 1)
            self.assertIn("server exited early", detail3b)

            code4, detail4 = cd_setup_models.pull_via_private_server(
                ollama_dir,
                "qwen2.5vl:3b",
                run_cmd=_fake_run,
                find_tool=lambda _name: None,
            )
            self.assertEqual(code4, 1)
            self.assertIn("not found", detail4)

            with mock.patch.object(
                Path,
                "mkdir",
                side_effect=OSError(30, "ro fs", str(ollama_dir / "blobs")),
            ):
                code5, detail5 = cd_setup_models.pull_via_private_server(
                    ollama_dir,
                    "qwen2.5vl:3b",
                    run_cmd=_fake_run,
                    find_tool=lambda _name: "/usr/local/bin/ollama",
                )
            self.assertEqual(code5, 1)
            self.assertIn("cannot create Ollama models folder", detail5)
            self.assertNotIn(str(ollama_dir.parent), detail5)

    def test_run_setup_models_mkdir_error_sanitizes_and_prints_summary(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            models_dir = root / "models"
            buf = io.StringIO()
            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models_dir,
                download=lambda _s, _p: None,
                which=lambda _n: None,
                ollama_pull=lambda _d, _m: (0, "ok"),
            )
            err = OSError(13, "bad\npath\x1b[31m", str(models_dir / "sub"))
            with mock.patch.object(Path, "mkdir", side_effect=err):
                code, res = cd_setup_models.run_setup_models(seams=seams, stream=buf)
            self.assertEqual(code, 1)
            out = buf.getvalue()
            self.assertNotIn("\x1b", out)
            self.assertNotIn(str(root), out)
            self.assertIn(f"failed {res[0].name}:", out)
            self.assertNotIn(f"FAIL {res[0].name}:", out)
            for item in res:
                self.assertNotIn(str(root), item.detail)
            self.assertIn(f"models: 0 ready · {len(res)} failed", out)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
