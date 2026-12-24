"""In-app preflight doctor diagnostics for camsplit.

Checks required Python packages, core binaries (``ffmpeg``, ``ffprobe``, ``tesseract``),
optional transcript tools and models (``whisper-cli``, Whisper and VAD models), optional
Ollama scene-caption availability and model presence, and the configured work folder.
Prints one status line per check and closes with a summary line matching
``camsplit.dock.json``'s ``doctor`` rule:

    doctor: <ok> ok · <warn> warn · <fail> fail
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

import cd_job
import cs_categorize_cli
import cs_categorize_record
import cs_ollama_server
import cs_transcribe
from cs_errors import UsageError

Status = Literal["ok", "warn", "fail"]

#: Python modules required by camsplit's core pipeline.
CORE_PACKAGES: Final[tuple[str, ...]] = (
    "scenedetect",
    "cv2",
    "numpy",
    "platformdirs",
)
#: Binaries required for analyze, cut, and categorize.
CORE_BINARIES: Final[tuple[tuple[str, str], ...]] = (
    ("ffmpeg", "frame extraction and clip encoding"),
    ("ffprobe", "tape probing and clip verification"),
    ("tesseract", "burned-in date stamp OCR"),
)
#: Default Ollama caption model name matching camsplit categorize.
DEFAULT_CAPTION_MODEL: Final = cs_categorize_record.DEFAULT_CAPTION_MODEL
#: Fix action token offered when local models are missing.
FIX_SETUP_MODELS: Final = "setup-models"


def sanitize_line(text: str) -> str:
    """Replace control and format characters so terminal/log output stays single-line."""
    return "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in text
    ).strip()


def validate_local_caption_model(model: str) -> str:
    """Validate *model* as a safe local Ollama model name; raise UsageError otherwise."""
    if not cs_categorize_cli.CAPTION_MODEL.fullmatch(model):
        raise UsageError(f"invalid caption model name: {sanitize_line(model)!r}")
    parts = [seg for piece in model.split(":") for seg in piece.split("/")]
    if any(seg in ("", ".", "..") for seg in parts):
        raise UsageError(
            f"invalid caption model path segment: {sanitize_line(model)!r}"
        )
    cs_ollama_server.refuse_cloud(model)
    return model


@dataclass(frozen=True)
class CheckResult:
    """One preflight diagnostic check outcome."""

    id: str
    label: str
    status: Status
    detail: str
    fix_action: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        """Serialize this check for JSON replies in the interactive app."""
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
            "fix_action": self.fix_action,
        }


@dataclass(frozen=True)
class DoctorSeams:
    """Injectable probe seams so tests exercise every branch without touching the host."""

    find_spec: Callable[[str], object | None]
    which: Callable[[str], str | None]
    models_dir: Callable[[], Path]
    ollama_has_model: Callable[[Path, str], bool]


def ollama_manifest_present(ollama_models: Path, model: str) -> bool:
    """Check whether *ollama_models*' manifest tree contains *model* without starting a server."""
    try:
        validate_local_caption_model(model)
    except UsageError:
        return False
    name, tag = model.split(":", 1) if ":" in model else (model, "latest")
    manifests = ollama_models / "manifests" / "registry.ollama.ai" / "library"
    target = manifests / name / tag
    real_root = Path(os.path.realpath(manifests))
    real_target = Path(os.path.realpath(target))
    if not real_target.is_relative_to(real_root):  # pragma: no cover - defense in depth
        return False
    return target.is_file()


def real_seams() -> DoctorSeams:  # pragma: no cover - live host seam
    """Return DoctorSeams wired to the live Python environment and filesystem."""
    return DoctorSeams(
        find_spec=importlib.util.find_spec,
        which=shutil.which,
        models_dir=cs_transcribe.models_folder,
        ollama_has_model=ollama_manifest_present,
    )


def _check_packages(seams: DoctorSeams) -> list[CheckResult]:
    """Verify every required Python package is importable."""
    results: list[CheckResult] = []
    for pkg in CORE_PACKAGES:
        if seams.find_spec(pkg) is not None:
            results.append(
                CheckResult(f"pkg-{pkg}", f"Package {pkg}", "ok", "installed")
            )
        else:
            results.append(
                CheckResult(
                    f"pkg-{pkg}",
                    f"Package {pkg}",
                    "fail",
                    "missing from this Python environment",
                )
            )
    return results


def _check_core_binaries(seams: DoctorSeams) -> list[CheckResult]:
    """Verify ffmpeg, ffprobe, and tesseract are on PATH."""
    results: list[CheckResult] = []
    for binary, purpose in CORE_BINARIES:
        found = seams.which(binary)
        if found:
            results.append(CheckResult(f"bin-{binary}", binary, "ok", found))
        else:
            results.append(
                CheckResult(
                    f"bin-{binary}",
                    binary,
                    "fail",
                    f"not found on PATH (required for {purpose})",
                )
            )
    return results


def _check_transcript(
    seams: DoctorSeams,
    models_dir: Path,
    whisper_model: Path | None,
    vad_model: Path | None,
) -> list[CheckResult]:
    """Check optional whisper-cli binary and Whisper/VAD model files."""
    results: list[CheckResult] = []
    whisper_bin = seams.which("whisper-cli")
    if whisper_bin:
        results.append(CheckResult("bin-whisper-cli", "whisper-cli", "ok", whisper_bin))
    else:
        results.append(
            CheckResult(
                "bin-whisper-cli",
                "whisper-cli",
                "warn",
                "not found on PATH (optional; install whisper-cpp for transcripts)",
            )
        )
    w_path = (
        whisper_model
        if whisper_model is not None
        else models_dir / cs_transcribe.MODEL_NAME
    )
    if w_path.is_file():
        results.append(CheckResult("whisper-model", "Whisper model", "ok", w_path.name))
    else:
        results.append(
            CheckResult(
                "whisper-model",
                "Whisper model",
                "warn",
                f"{w_path.name} missing (run Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    v_path = (
        vad_model
        if vad_model is not None
        else models_dir / cs_transcribe.VAD_MODEL_NAME
    )
    if v_path.is_file():
        results.append(
            CheckResult("vad-model", "Voice-activity model", "ok", v_path.name)
        )
    else:
        results.append(
            CheckResult(
                "vad-model",
                "Voice-activity model",
                "warn",
                f"{v_path.name} missing (run Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    return results


def _check_scene_caption(
    seams: DoctorSeams,
    models_dir: Path,
    ollama_models: Path | None,
    caption_model: str,
) -> list[CheckResult]:
    """Check optional Ollama binary, local models folder, and caption model."""
    results: list[CheckResult] = []
    try:
        validate_local_caption_model(caption_model)
    except UsageError as error:
        results.append(
            CheckResult("caption-model", "Scene caption model", "fail", str(error))
        )
        return results
    ollama_bin = seams.which("ollama")
    if not ollama_bin:
        results.append(
            CheckResult(
                "bin-ollama",
                "ollama",
                "warn",
                "not found on PATH (optional; install Ollama for scene captions)",
            )
        )
        return results
    results.append(CheckResult("bin-ollama", "ollama", "ok", ollama_bin))
    o_dir = ollama_models if ollama_models is not None else models_dir / "ollama"
    if not o_dir.is_dir():
        results.append(
            CheckResult(
                "ollama-models",
                "Ollama models folder",
                "warn",
                "folder not found (run Setup models to initialize and pull)",
                FIX_SETUP_MODELS,
            )
        )
        return results
    results.append(
        CheckResult("ollama-models", "Ollama models folder", "ok", "present")
    )
    if seams.ollama_has_model(o_dir, caption_model):
        results.append(
            CheckResult("caption-model", "Scene caption model", "ok", caption_model)
        )
    else:
        results.append(
            CheckResult(
                "caption-model",
                "Scene caption model",
                "warn",
                f"{caption_model} not pulled (run Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    return results


def run_doctor(
    *,
    work: Path | None = None,
    whisper_model: Path | None = None,
    vad_model: Path | None = None,
    ollama_models: Path | None = None,
    caption_model: str = DEFAULT_CAPTION_MODEL,
    seams: DoctorSeams | None = None,
    stream: TextIO | None = None,
) -> tuple[int, list[CheckResult]]:
    """Run all preflight checks, print status + summary lines, and return ``(exit_code, checks)``."""
    active = real_seams() if seams is None else seams
    out = sys.stdout if stream is None else stream
    models_dir = active.models_dir()

    checks: list[CheckResult] = []
    checks.extend(_check_packages(active))
    checks.extend(_check_core_binaries(active))
    checks.extend(_check_transcript(active, models_dir, whisper_model, vad_model))
    checks.extend(
        _check_scene_caption(active, models_dir, ollama_models, caption_model)
    )

    if work is not None:
        problem = cd_job.work_problem(work)
        if problem is None:
            checks.append(CheckResult("work", "Work folder", "ok", "writable"))
        else:
            checks.append(CheckResult("work", "Work folder", "fail", problem))

    for item in checks:
        detail = sanitize_line(item.detail)
        print(f"[{item.status.upper()}] {item.label}: {detail}", file=out, flush=True)

    ok_n = sum(1 for c in checks if c.status == "ok")
    warn_n = sum(1 for c in checks if c.status == "warn")
    fail_n = sum(1 for c in checks if c.status == "fail")
    print(f"doctor: {ok_n} ok · {warn_n} warn · {fail_n} fail", file=out, flush=True)
    return (1 if fail_n else 0), checks
