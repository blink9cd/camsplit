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
import json
import os
import sys
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

import cd_job
import cs_categorize_cli
import cs_categorize_record
import cs_ollama_server
import cs_proc
import cs_transcribe
from cs_errors import UsageError

Status = Literal["ok", "warn", "fail"]
OptionalMode = Literal["auto", "require", "off"]
#: Stdout line prefix carrying a schema-1 global-action record for the Dock app.
GLOBAL_RECORD_PREFIX: Final = "dock-record: "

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
#: Categories refused in single-line global-action record text.
_REFUSED_ONE_LINE: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
#: Maximum encoded UTF-8 byte size for one ``dock-record:`` JSON payload.
MAX_GLOBAL_RECORD_BYTES: Final = 512 * 1024
#: Default Ollama manifest coordinates when registry, namespace, or tag is omitted.
_DEFAULT_REGISTRY: Final = "registry.ollama.ai"
_DEFAULT_NAMESPACE: Final = "library"
_DEFAULT_TAG: Final = "latest"


def sanitize_line(text: str) -> str:
    """Replace control, format, line/paragraph separator, and surrogate chars with spaces."""
    return "".join(
        " " if unicodedata.category(ch) in _REFUSED_ONE_LINE else ch for ch in text
    ).strip()


def _parse_ollama_model(model: str) -> tuple[str, str, str, str]:
    """Parse and validate *model* into ``(registry, namespace, repo, tag)``."""
    if not cs_categorize_cli.CAPTION_MODEL.fullmatch(model):
        raise UsageError(f"invalid caption model name: {sanitize_line(model)!r}")
    slash_parts = model.split("/")
    if len(slash_parts) > 3:
        raise UsageError(f"invalid caption model path depth: {sanitize_line(model)!r}")
    repo_tag = slash_parts[-1]
    if ":" in repo_tag:
        repo, tag = repo_tag.split(":", 1)
    else:
        repo, tag = repo_tag, _DEFAULT_TAG
    if ":" in tag:
        raise UsageError(f"invalid caption model tag: {sanitize_line(model)!r}")
    if len(slash_parts) == 1:
        registry, namespace = _DEFAULT_REGISTRY, _DEFAULT_NAMESPACE
    elif len(slash_parts) == 2:
        registry, namespace = _DEFAULT_REGISTRY, slash_parts[0]
    else:
        registry, namespace = slash_parts[0], slash_parts[1]
    if ":" in namespace:
        raise UsageError(f"invalid caption model namespace: {sanitize_line(model)!r}")
    if ":" in registry:
        host, port = registry.split(":", 1)
        if host in ("", ".", "..") or not (port.isascii() and port.isdigit()):
            raise UsageError(
                f"invalid caption model registry: {sanitize_line(model)!r}"
            )
    if any(seg in ("", ".", "..") for seg in (registry, namespace, repo, tag)):
        raise UsageError(
            f"invalid caption model path segment: {sanitize_line(model)!r}"
        )
    cs_ollama_server.refuse_cloud(model)
    return registry, namespace, repo, tag


def validate_local_caption_model(model: str) -> str:
    """Validate *model* as a safe local Ollama model name; raise UsageError otherwise."""
    _parse_ollama_model(model)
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
        registry, namespace, repo, tag = _parse_ollama_model(model)
    except UsageError:
        return False
    manifests = ollama_models / "manifests"
    target = manifests / registry / namespace / repo / tag
    real_root = Path(os.path.realpath(manifests))
    real_target = Path(os.path.realpath(target))
    if not real_target.is_relative_to(real_root):
        return False
    return not target.is_symlink() and target.is_file()


def real_seams() -> DoctorSeams:  # pragma: no cover - live host seam
    """Return DoctorSeams wired to the live Python environment and filesystem."""
    return DoctorSeams(
        find_spec=importlib.util.find_spec,
        which=cs_proc.find_tool,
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
    """Verify ffmpeg, ffprobe, and tesseract are on PATH or standard install folders."""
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
                    f"not found (checked PATH and standard install folders; required for {purpose})",
                )
            )
    return results


def _check_transcript(
    seams: DoctorSeams,
    models_dir: Path,
    whisper_model: Path | None,
    vad_model: Path | None,
    mode: OptionalMode = "auto",
) -> list[CheckResult]:
    """Check whisper-cli and Whisper/VAD models according to *mode*."""
    if mode == "off":
        return [CheckResult("transcript", "Transcript", "ok", "turned off in Settings")]
    missing_status: Status = "fail" if mode == "require" else "warn"
    results: list[CheckResult] = []
    whisper_bin = seams.which("whisper-cli")
    if whisper_bin:
        results.append(CheckResult("bin-whisper-cli", "whisper-cli", "ok", whisper_bin))
    else:
        note = "required" if mode == "require" else "optional"
        results.append(
            CheckResult(
                "bin-whisper-cli",
                "whisper-cli",
                missing_status,
                f"not found (checked PATH and standard install folders; {note}; "
                "install whisper-cpp for transcripts)",
            )
        )
    w_path = (
        whisper_model
        if whisper_model is not None
        else models_dir / cs_transcribe.MODEL_NAME
    )
    if "\x00" in str(w_path):
        results.append(
            CheckResult(
                "whisper-model",
                "Whisper model",
                "fail",
                "invalid model path",
                "open-settings:whisper_model",
            )
        )
    elif w_path.is_file():
        results.append(CheckResult("whisper-model", "Whisper model", "ok", w_path.name))
    else:
        results.append(
            CheckResult(
                "whisper-model",
                "Whisper model",
                missing_status,
                f"{w_path.name} missing (click Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    v_path = (
        vad_model
        if vad_model is not None
        else models_dir / cs_transcribe.VAD_MODEL_NAME
    )
    if "\x00" in str(v_path):
        results.append(
            CheckResult(
                "vad-model",
                "Voice-activity model",
                "fail",
                "invalid model path",
                "open-settings:vad_model",
            )
        )
    elif v_path.is_file():
        results.append(
            CheckResult("vad-model", "Voice-activity model", "ok", v_path.name)
        )
    else:
        results.append(
            CheckResult(
                "vad-model",
                "Voice-activity model",
                missing_status,
                f"{v_path.name} missing (click Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    return results


def _check_scene_caption(
    seams: DoctorSeams,
    models_dir: Path,
    ollama_models: Path | None,
    caption_model: str,
    mode: OptionalMode = "auto",
) -> list[CheckResult]:
    """Check Ollama binary, local models folder, and caption model for *mode*."""
    if mode == "off":
        return [
            CheckResult(
                "scene-caption", "Scene caption", "ok", "turned off in Settings"
            )
        ]
    missing_status: Status = "fail" if mode == "require" else "warn"
    results: list[CheckResult] = []
    try:
        validate_local_caption_model(caption_model)
    except UsageError as error:
        results.append(
            CheckResult(
                "caption-model",
                "Scene caption model",
                "fail",
                str(error),
                "open-settings:caption_model",
            )
        )
        return results
    ollama_bin = seams.which("ollama")
    if not ollama_bin:
        note = "required" if mode == "require" else "optional"
        results.append(
            CheckResult(
                "bin-ollama",
                "ollama",
                missing_status,
                f"not found (checked PATH and standard install folders; {note}; "
                "install Ollama for scene captions)",
            )
        )
        return results
    results.append(CheckResult("bin-ollama", "ollama", "ok", ollama_bin))
    o_dir = ollama_models if ollama_models is not None else models_dir / "ollama"
    if "\x00" in str(o_dir):
        results.append(
            CheckResult(
                "ollama-models",
                "Ollama models folder",
                "fail",
                "invalid folder path",
                "open-settings:ollama_models",
            )
        )
        return results
    if not o_dir.is_dir():
        results.append(
            CheckResult(
                "ollama-models",
                "Ollama models folder",
                missing_status,
                "folder not found (click Setup models to initialize and pull)",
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
                missing_status,
                f"{caption_model} not pulled (click Setup models)",
                FIX_SETUP_MODELS,
            )
        )
    return results


def _record_action(fix_action: str | None) -> dict[str, str] | None:
    """Translate a CheckResult *fix_action* token into a schema-1 inline Dock action."""
    if fix_action == FIX_SETUP_MODELS:
        return {
            "label": "Setup models",
            "kind": "run-global",
            "target": FIX_SETUP_MODELS,
        }
    if fix_action and fix_action.startswith("open-settings:"):
        key = fix_action.removeprefix("open-settings:")
        if key:
            return {"label": "Open Settings", "kind": "open-settings", "target": key}
    return None


def encode_global_record(
    title: str, summary: str, items: Sequence[dict[str, object]]
) -> str:
    """Serialize a schema-1 ``dock-record:`` line bounded to 500 items and 512 KiB UTF-8."""
    bounded = list(items[:500])
    record: dict[str, object] = {
        "schema": 1,
        "title": sanitize_line(title)[:120],
        "summary": sanitize_line(summary)[:400],
        "items": bounded,
    }
    encoded = json.dumps(record, ensure_ascii=True, allow_nan=False)
    while len(encoded.encode("utf-8")) > MAX_GLOBAL_RECORD_BYTES and bounded:
        bounded.pop()
        overflow = len(items) - len(bounded)
        note: dict[str, object] = {
            "name": "Output truncated",
            "status": "info",
            "badge": "truncated",
            "detail": f"{overflow} additional item(s) omitted to fit size limit",
        }
        record["items"] = [*bounded, note]
        encoded = json.dumps(record, ensure_ascii=True, allow_nan=False)
    return GLOBAL_RECORD_PREFIX + encoded


def format_global_record(checks: Sequence[CheckResult]) -> str:
    """Format *checks* as a single-line schema-1 ``dock-record:`` JSON string."""
    ok_n = sum(1 for c in checks if c.status == "ok")
    warn_n = sum(1 for c in checks if c.status == "warn")
    fail_n = sum(1 for c in checks if c.status == "fail")
    items: list[dict[str, object]] = []
    for item in checks:
        name = (
            sanitize_line(item.label)[:200] or sanitize_line(item.id)[:200] or "check"
        )
        row: dict[str, object] = {
            "name": name,
            "status": item.status,
            "badge": item.status,
            "detail": sanitize_line(item.detail)[:1000],
        }
        action = _record_action(item.fix_action)
        if action is not None:
            row["action"] = action
        items.append(row)
    return encode_global_record(
        "Preflight Diagnostics",
        f"{ok_n} ok, {warn_n} warnings, {fail_n} failures",
        items,
    )


def run_doctor(
    *,
    work: Path | None = None,
    whisper_model: Path | None = None,
    vad_model: Path | None = None,
    ollama_models: Path | None = None,
    caption_model: str = DEFAULT_CAPTION_MODEL,
    transcript_mode: OptionalMode = "auto",
    scene_mode: OptionalMode = "auto",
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
    checks.extend(
        _check_transcript(active, models_dir, whisper_model, vad_model, transcript_mode)
    )
    checks.extend(
        _check_scene_caption(
            active, models_dir, ollama_models, caption_model, scene_mode
        )
    )

    if work is not None:
        problem = cd_job.work_problem(work)
        if problem is None:
            checks.append(CheckResult("work", "Work folder", "ok", "writable"))
        else:
            checks.append(
                CheckResult(
                    "work", "Work folder", "fail", problem, "open-settings:work"
                )
            )

    for item in checks:
        detail = sanitize_line(item.detail)
        print(f"[{item.status.upper()}] {item.label}: {detail}", file=out, flush=True)

    ok_n = sum(1 for c in checks if c.status == "ok")
    warn_n = sum(1 for c in checks if c.status == "warn")
    fail_n = sum(1 for c in checks if c.status == "fail")
    print(f"doctor: {ok_n} ok · {warn_n} warn · {fail_n} fail", file=out, flush=True)
    return (1 if fail_n else 0), checks
