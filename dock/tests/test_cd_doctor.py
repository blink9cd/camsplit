"""Tests for camsplit's in-app preflight doctor diagnostics."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dock_case  # noqa: E402, F401 - imported for sys.path side effect

import cd_doctor  # noqa: E402 - dock/src, on sys.path through dock_case


def _healthy_seams(models_dir: Path, ollama_dir: Path) -> cd_doctor.DoctorSeams:
    """DoctorSeams where every dependency, tool, and model is present."""
    return cd_doctor.DoctorSeams(
        find_spec=lambda _name: object(),
        which=lambda name: f"/usr/bin/{name}",
        models_dir=lambda: models_dir,
        ollama_has_model=lambda _dir, _model: True,
    )


class DoctorChecksTest(unittest.TestCase):
    """Preflight checks cover Python deps, binaries, models, Ollama, and work folder."""

    def test_all_healthy_exits_zero_and_prints_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            (models / "ggml-large-v3-turbo.bin").write_bytes(b"w")
            (models / "ggml-silero-v6.2.0.bin").write_bytes(b"v")
            ollama_dir = models / "ollama"
            ollama_dir.mkdir()
            work = root / "work"
            work.mkdir()
            buf = io.StringIO()
            code, checks = cd_doctor.run_doctor(
                work=work,
                seams=_healthy_seams(models, ollama_dir),
                stream=buf,
            )
            self.assertEqual(code, 0)
            self.assertTrue(all(c.status == "ok" for c in checks))
            self.assertIn(f"doctor: {len(checks)} ok · 0 warn · 0 fail", buf.getvalue())

    def test_missing_core_binary_and_package_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            seams = cd_doctor.DoctorSeams(
                find_spec=lambda name: None if name == "cv2" else object(),
                which=lambda name: (
                    None
                    if name in ("ffmpeg", "whisper-cli", "ollama")
                    else f"/bin/{name}"
                ),
                models_dir=lambda: models,
                ollama_has_model=lambda _dir, _model: False,
            )
            buf = io.StringIO()
            code, checks = cd_doctor.run_doctor(seams=seams, stream=buf)
            self.assertEqual(code, 1)
            by_id = {c.id: c for c in checks}
            self.assertEqual(by_id["pkg-cv2"].status, "fail")
            self.assertEqual(by_id["bin-ffmpeg"].status, "fail")
            self.assertEqual(by_id["bin-whisper-cli"].status, "warn")
            self.assertEqual(by_id["whisper-model"].status, "warn")
            self.assertEqual(by_id["whisper-model"].fix_action, "setup-models")
            self.assertEqual(by_id["vad-model"].fix_action, "setup-models")
            self.assertEqual(by_id["bin-ollama"].status, "warn")

    def test_ollama_present_but_missing_folder_or_model_warns_with_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            (models / "ggml-large-v3-turbo.bin").write_bytes(b"w")
            (models / "ggml-silero-v6.2.0.bin").write_bytes(b"v")
            seams = cd_doctor.DoctorSeams(
                find_spec=lambda _n: object(),
                which=lambda n: f"/bin/{n}",
                models_dir=lambda: models,
                ollama_has_model=lambda _d, _m: False,
            )
            code, checks = cd_doctor.run_doctor(seams=seams, stream=io.StringIO())
            self.assertEqual(code, 0)
            by_id = {c.id: c for c in checks}
            self.assertEqual(by_id["ollama-models"].status, "warn")
            self.assertEqual(by_id["ollama-models"].fix_action, "setup-models")

            (models / "ollama").mkdir()
            code2, checks2 = cd_doctor.run_doctor(seams=seams, stream=io.StringIO())
            self.assertEqual(code2, 0)
            by_id2 = {c.id: c for c in checks2}
            self.assertEqual(by_id2["caption-model"].status, "warn")
            self.assertEqual(by_id2["caption-model"].fix_action, "setup-models")

    def test_cloud_caption_model_and_missing_work_folder_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            seams = _healthy_seams(models, models / "ollama")
            code, checks = cd_doctor.run_doctor(
                work=Path(tmp) / "missing-work",
                caption_model="llama3:cloud",
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code, 1)
            by_id = {c.id: c for c in checks}
            self.assertEqual(by_id["work"].status, "fail")
            self.assertEqual(by_id["caption-model"].status, "fail")

    def test_custom_model_paths_are_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            whisper = root / "custom-w.bin"
            vad = root / "custom-v.bin"
            whisper.write_bytes(b"w")
            vad.write_bytes(b"v")
            ollama_dir = root / "custom-ollama"
            ollama_dir.mkdir()
            seams = _healthy_seams(root / "unused", ollama_dir)
            code, checks = cd_doctor.run_doctor(
                whisper_model=whisper,
                vad_model=vad,
                ollama_models=ollama_dir,
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code, 0)
            by_id = {c.id: c for c in checks}
            self.assertEqual(by_id["whisper-model"].status, "ok")
            self.assertEqual(by_id["vad-model"].status, "ok")
            self.assertEqual(by_id["caption-model"].status, "ok")

    def test_as_dict_serializes_check_fields(self) -> None:
        check = cd_doctor.CheckResult("id1", "Label", "warn", "detail", "setup-models")
        self.assertEqual(
            check.as_dict(),
            {
                "id": "id1",
                "label": "Label",
                "status": "warn",
                "detail": "detail",
                "fix_action": "setup-models",
            },
        )

    def test_ollama_manifest_present_checks_library_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(cd_doctor.ollama_manifest_present(root, "qwen2.5vl:3b"))
            manifest = (
                root
                / "manifests"
                / "registry.ollama.ai"
                / "library"
                / "qwen2.5vl"
                / "3b"
            )
            manifest.parent.mkdir(parents=True)
            manifest.write_text("{}", encoding="utf-8", newline="\n")
            self.assertTrue(cd_doctor.ollama_manifest_present(root, "qwen2.5vl:3b"))
            self.assertFalse(cd_doctor.ollama_manifest_present(root, "qwen2.5vl"))

    def test_ollama_manifest_present_supports_namespaced_and_custom_registry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns_manifest = (
                root / "manifests" / "registry.ollama.ai" / "alice" / "vision" / "v2"
            )
            ns_manifest.parent.mkdir(parents=True)
            ns_manifest.write_text("{}", encoding="utf-8", newline="\n")
            self.assertTrue(cd_doctor.ollama_manifest_present(root, "alice/vision:v2"))
            self.assertFalse(cd_doctor.ollama_manifest_present(root, "alice/vision"))

            ns_latest = ns_manifest.parent / "latest"
            ns_latest.write_text("{}", encoding="utf-8", newline="\n")
            self.assertTrue(cd_doctor.ollama_manifest_present(root, "alice/vision"))

            hf_manifest = root / "manifests" / "hf.co" / "org" / "my-model" / "Q4_K_M"
            hf_manifest.parent.mkdir(parents=True)
            hf_manifest.write_text("{}", encoding="utf-8", newline="\n")
            self.assertTrue(
                cd_doctor.ollama_manifest_present(root, "hf.co/org/my-model:Q4_K_M")
            )
            self.assertFalse(
                cd_doctor.ollama_manifest_present(root, "hf.co/org/my-model")
            )

            # Reject overly deep paths, invalid registry ports, and malformed tags/colons.
            for bad in (
                "a/b/c/d:latest",
                "alice:bad/vision:v2",
                "alice/vision:v2:extra",
                "alice/vision:",
                "localhost:abc/alice/vision:v2",
                "../alice/vision:v2",
            ):
                with self.subTest(bad=bad):
                    self.assertFalse(cd_doctor.ollama_manifest_present(root, bad))

            # Valid registry:port syntax passes validation (even when manifest is absent).
            self.assertEqual(
                cd_doctor.validate_local_caption_model(
                    "localhost:5000/alice/vision:v2"
                ),
                "localhost:5000/alice/vision:v2",
            )

            # Symlinked namespace directory escaping manifests/ must be rejected.
            outside = root / "outside"
            outside.mkdir()
            (outside / "v2").write_text("{}", encoding="utf-8", newline="\n")
            escaped = root / "manifests" / "registry.ollama.ai" / "evil" / "vision"
            escaped.parent.mkdir(parents=True)
            escaped.symlink_to(outside)
            self.assertFalse(cd_doctor.ollama_manifest_present(root, "evil/vision:v2"))

    def test_caption_model_validation_rejects_traversal_flags_and_nul(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bad in (
                "../etc/passwd",
                "a/../../etc/passwd",
                "/abs/path",
                "--flag",
                "model\x00name",
                "qwen:cloud",
            ):
                with self.subTest(bad=bad):
                    self.assertFalse(cd_doctor.ollama_manifest_present(root, bad))
                    seams = _healthy_seams(root / "models", root / "models" / "ollama")
                    code, checks = cd_doctor.run_doctor(
                        caption_model=bad, seams=seams, stream=io.StringIO()
                    )
                    self.assertEqual(code, 1)
                    by_id = {c.id: c for c in checks}
                    self.assertEqual(by_id["caption-model"].status, "fail")


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
