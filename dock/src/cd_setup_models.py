"""In-app setup-models action for camsplit.

Downloads and SHA-256 verifies the pinned Whisper and voice-activity models into
``cs_transcribe.models_folder()`` using HTTPS-only redirects, bounded reads, and atomic
``os.replace``. When Ollama is installed, starts a private isolated ``ollama serve``
pointing at the Ollama models folder with ``OLLAMA_NO_CLOUD=1``, runs ``ollama pull``
against that private server, and always stops it in ``finally``. Prints one line per
model and closes with a summary line matching ``camsplit.dock.json``'s ``setup-models``
rule:

    models: <ready> ready · <failed> failed
"""

from __future__ import annotations

import hashlib
import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, Protocol, TextIO

import cd_doctor
import cs_categorize_record
import cs_ollama_server
import cs_transcribe
from cs_errors import CamsplitError

ModelStatus = Literal["present", "downloaded", "pulled", "skipped", "failed"]

#: Download read chunk size (1 MiB).
_CHUNK_BYTES: Final = 1024 * 1024
#: Per-request socket timeout for HTTPS model downloads (seconds).
DOWNLOAD_TIMEOUT_S: Final = 60.0
#: Maximum time allowed for an ``ollama pull`` command (seconds).
OLLAMA_PULL_TIMEOUT_S: Final = 1800.0
#: Default Ollama caption model matching camsplit categorize.
DEFAULT_CAPTION_MODEL: Final = cs_categorize_record.DEFAULT_CAPTION_MODEL


class DownloadError(RuntimeError):
    """A model download failed verification, size bounds, or transport rules."""


@dataclass(frozen=True)
class ModelSpec:
    """One pinned downloadable model file with exact byte size and SHA-256."""

    name: str
    url: str
    size: int
    sha256: str


#: Pinned Whisper and Silero VAD models with published LFS sizes and SHA-256 digests.
DEFAULT_MANIFEST: Final[tuple[ModelSpec, ...]] = (
    ModelSpec(
        name=cs_transcribe.MODEL_NAME,
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin",
        size=1624555275,
        sha256="1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69",
    ),
    ModelSpec(
        name=cs_transcribe.VAD_MODEL_NAME,
        url="https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v6.2.0.bin",
        size=885098,
        sha256="2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987",
    ),
)


@dataclass(frozen=True)
class SetupResult:
    """Outcome for one model during ``setup-models``."""

    name: str
    status: ModelStatus
    detail: str

    def as_dict(self) -> dict[str, str]:
        """Serialize this outcome for JSON replies."""
        return {"name": self.name, "status": self.status, "detail": self.detail}


class CommandRunner(Protocol):
    """Callable running one bounded command with timeout and environment."""

    def __call__(
        self, argv: list[str], *, timeout: float, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        """Run *argv* with *timeout* and *env* and return the completed process."""
        ...  # pragma: no cover - protocol signature only


@dataclass(frozen=True)
class SetupSeams:
    """Injectable seams so tests exercise every branch without network or host calls."""

    models_dir: Callable[[], Path]
    download: Callable[[ModelSpec, Path], object]
    which: Callable[[str], str | None]
    ollama_pull: Callable[[Path, str], tuple[int, str]]


def validate_download_url(url: str) -> None:
    """Raise DownloadError unless *url* uses the HTTPS scheme."""
    scheme = urllib.parse.urlparse(url).scheme.lower()
    if scheme != "https":
        raise DownloadError(f"refused non-HTTPS URL scheme: {scheme or 'unknown'}")


class HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse any redirect whose target URL is not HTTPS."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Refuse any redirect target whose URL scheme is not HTTPS."""
        validate_download_url(newurl)
        return super().redirect_request(  # pragma: no cover - stdlib redirect handoff
            req, fp, code, msg, headers, newurl
        )


def write_verified_stream(stream: IO[bytes], spec: ModelSpec, dest: Path) -> None:
    """Stream *stream* to a temp file beside *dest*, verify size and SHA-256, and replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".model-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with os.fdopen(fd, "wb") as handle:
            while True:
                chunk = stream.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > spec.size:
                    raise DownloadError(
                        f"{spec.name} exceeded expected size {spec.size}"
                    )
                digest.update(chunk)
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if total != spec.size:
            raise DownloadError(
                f"{spec.name} truncated: got {total} bytes, expected {spec.size}"
            )
        actual = digest.hexdigest()
        if actual != spec.sha256:
            raise DownloadError(f"{spec.name} SHA-256 mismatch")
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _default_download(
    spec: ModelSpec, dest: Path
) -> None:  # pragma: no cover - live HTTPS download seam
    """Download *spec* over HTTPS with verified size and SHA-256."""
    validate_download_url(spec.url)
    opener = urllib.request.build_opener(HttpsOnlyRedirectHandler)
    try:
        with opener.open(spec.url, timeout=DOWNLOAD_TIMEOUT_S) as response:
            write_verified_stream(response, spec, dest)
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
        ValueError,
    ) as error:
        raise DownloadError(f"{spec.name}: {error}") from error


def _bounded_run_cmd(
    argv: list[str], *, timeout: float, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - live subprocess seam
    """Run *argv* through bounded_run with *timeout* and *env*."""
    import bounded_run

    return bounded_run.run_bounded(argv, timeout=timeout, env=env)


def pull_via_private_server(
    ollama_models: Path,
    model: str,
    *,
    start_server: Callable[..., cs_ollama_server.Server] = cs_ollama_server.start,
    run_cmd: CommandRunner = _bounded_run_cmd,
) -> tuple[int, str]:
    """Start a private isolated ``ollama serve``, pull *model* into *ollama_models*, and stop it."""
    ollama_models.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="camsplit-pull-") as logs:
        try:
            server = start_server(ollama_models, log_dir=Path(logs))
        except (CamsplitError, OSError) as error:
            return 1, f"could not start private Ollama server: {error}"
        try:
            env = cs_ollama_server.server_env(os.environ, server.port, ollama_models)
            try:
                done = run_cmd(
                    [cs_ollama_server.OLLAMA, "pull", model],
                    timeout=OLLAMA_PULL_TIMEOUT_S,
                    env=env,
                )
            except (subprocess.TimeoutExpired, OSError) as error:
                return 1, f"ollama pull failed ({type(error).__name__})"
            lines = (done.stderr or done.stdout).strip().splitlines()
            return done.returncode, (
                lines[-1] if lines else f"exited {done.returncode}"
            )
        finally:
            server.stop()


def real_seams() -> SetupSeams:  # pragma: no cover - live host seam
    """Return SetupSeams wired to live HTTPS downloads and private local Ollama."""
    return SetupSeams(
        models_dir=cs_transcribe.models_folder,
        download=_default_download,
        which=shutil.which,
        ollama_pull=pull_via_private_server,
    )


def _setup_file_model(
    spec: ModelSpec, models_dir: Path, seams: SetupSeams
) -> SetupResult:
    """Ensure one pinned file model is present with expected size in *models_dir*."""
    dest = models_dir / spec.name
    if dest.is_file() and not dest.is_symlink() and dest.stat().st_size == spec.size:
        return SetupResult(spec.name, "present", "already installed")
    try:
        seams.download(spec, dest)
    except DownloadError as error:
        return SetupResult(spec.name, "failed", str(error))
    return SetupResult(spec.name, "downloaded", "verified SHA-256")


def _setup_ollama_model(
    ollama_models: Path, caption_model: str, seams: SetupSeams
) -> SetupResult:
    """Pull *caption_model* into *ollama_models* when Ollama is installed."""
    try:
        cd_doctor.validate_local_caption_model(caption_model)
    except CamsplitError as error:
        return SetupResult(caption_model, "failed", str(error))
    if seams.which(cs_ollama_server.OLLAMA) is None:
        return SetupResult(caption_model, "skipped", "ollama not installed on PATH")
    code, detail = seams.ollama_pull(ollama_models, caption_model)
    if code == 0:
        return SetupResult(caption_model, "pulled", detail or "ready")
    return SetupResult(caption_model, "failed", detail or f"exited {code}")


def run_setup_models(
    *,
    ollama_models: Path | None = None,
    caption_model: str = DEFAULT_CAPTION_MODEL,
    manifest: Sequence[ModelSpec] = DEFAULT_MANIFEST,
    seams: SetupSeams | None = None,
    stream: TextIO | None = None,
) -> tuple[int, list[SetupResult]]:
    """Download missing Whisper/VAD models and pull Ollama caption model; return ``(code, results)``."""
    active = real_seams() if seams is None else seams
    out = sys.stdout if stream is None else stream
    models_dir = active.models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)
    o_dir = ollama_models if ollama_models is not None else models_dir / "ollama"

    results = [_setup_file_model(spec, models_dir, active) for spec in manifest]
    results.append(_setup_ollama_model(o_dir, caption_model, active))

    for item in results:
        detail = cd_doctor.sanitize_line(item.detail)
        print(f"{item.status} {item.name}: {detail}", file=out, flush=True)

    ready = sum(1 for r in results if r.status in ("present", "downloaded", "pulled"))
    failed = sum(1 for r in results if r.status == "failed")
    print(f"models: {ready} ready · {failed} failed", file=out, flush=True)
    return (1 if failed else 0), results
