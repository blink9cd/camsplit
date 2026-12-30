"""In-app setup-models action for camsplit.

Downloads and SHA-256 verifies pinned Whisper and VAD models into
``cs_transcribe.models_folder()`` (HTTPS-only, bounded reads, atomic ``os.replace``).
When Ollama is installed, starts a private isolated ``ollama serve`` with
``OLLAMA_NO_CLOUD=1``, runs ``ollama pull``, and always stops it in ``finally``.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import http.client
import os
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, Protocol, TextIO

import cd_doctor
import cs_categorize_record
import cs_names
import cs_ollama_server
import cs_proc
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
    fix_action: str | None = None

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


def _is_symlink_or_reparse_stat(info: os.stat_result) -> bool:
    """True when `info` describes a symbolic link or Windows reparse point."""
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)  # fmt: skip
    return stat.S_ISLNK(info.st_mode) or bool(reparse)


def _is_symlink_or_reparse(path: Path) -> bool:
    """True when `path` exists as a symlink or Windows reparse point (via lstat)."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    return _is_symlink_or_reparse_stat(info)


def write_verified_stream(stream: IO[bytes], spec: ModelSpec, dest: Path) -> None:
    """Stream *stream* to a temp file beside *dest*, verify size and SHA-256, and replace."""
    if _is_symlink_or_reparse(dest):
        raise DownloadError(f"{dest.name} is a symlink; refusing to overwrite")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".model-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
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
        if _is_symlink_or_reparse(dest):
            raise DownloadError(f"{dest.name} is a symlink; refusing to overwrite")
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
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as error:  # fmt: skip
        raise DownloadError(f"{spec.name}: {cs_names.error_text(error)}") from error


def _bounded_run_cmd(
    argv: list[str], *, timeout: float, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - live subprocess seam
    """Run *argv* through bounded_run with *timeout* and *env*."""
    import bounded_run

    return bounded_run.run_bounded(argv, timeout=timeout, env=env)


def _redact_error(error: BaseException, folders: Sequence[Path]) -> str:
    """Return *error* text with *folders* and machine roots stripped."""
    return cs_names.hide_folders(
        cs_names.error_text(error), [*folders, *cs_names.machine_folders()]
    )


def pull_via_private_server(
    ollama_models: Path,
    model: str,
    *,
    start_server: Callable[..., cs_ollama_server.Server] = cs_ollama_server.start,
    run_cmd: CommandRunner = _bounded_run_cmd,
    find_tool: Callable[[str], str | None] = cs_proc.find_tool,
) -> tuple[int, str]:
    """Start a private isolated ``ollama serve``, pull *model* into *ollama_models*, and stop it."""
    ollama_bin = find_tool(cs_ollama_server.OLLAMA)
    if ollama_bin is None:
        return 1, f"{cs_ollama_server.OLLAMA} not found on PATH or standard folders"
    hidden = cs_ollama_server.models_hidden
    ollama_roots = list(
        dict.fromkeys((*hidden(ollama_models), *hidden(ollama_models.parent)))
    )
    try:
        ollama_models.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        msg = _redact_error(error, ollama_roots)
        return 1, f"cannot create Ollama models folder: {msg}"
    try:
        log_tmp = tempfile.TemporaryDirectory(prefix="camsplit-pull-")
    except OSError as error:
        msg = _redact_error(error, ollama_roots)
        return 1, f"could not create Ollama log folder: {msg}"
    try:
        logs = Path(log_tmp.name)
        try:
            server = start_server(ollama_models, log_dir=logs)
        except (CamsplitError, OSError) as error:
            detail = (
                _redact_error(error, [*ollama_roots, logs])
                if isinstance(error, OSError)
                else str(error)
            )
            return 1, f"could not start private Ollama server: {detail}"
        try:
            env = cs_ollama_server.server_env(os.environ, server.port, ollama_models)
            try:
                done = run_cmd(
                    [ollama_bin, "pull", model], timeout=OLLAMA_PULL_TIMEOUT_S, env=env
                )
            except (subprocess.TimeoutExpired, OSError) as error:
                return 1, f"ollama pull failed ({type(error).__name__})"
            lines = (done.stderr or done.stdout).strip().splitlines()
            detail = (
                cs_names.hide_machine(lines[-1], ollama_roots)
                if lines
                else f"exited {done.returncode}"
            )
            return done.returncode, detail
        finally:
            server.stop()
    finally:
        with contextlib.suppress(OSError):
            log_tmp.cleanup()


def real_seams() -> SetupSeams:  # pragma: no cover - live host seam
    """Return SetupSeams wired to live HTTPS downloads and private local Ollama."""
    return SetupSeams(
        models_dir=cs_transcribe.models_folder,
        download=_default_download,
        which=cs_proc.find_tool,
        ollama_pull=pull_via_private_server,
    )


def _file_sha256(path: Path, expected_size: int) -> tuple[str | None, int]:
    """Compute SHA-256 and `fstat` byte size of regular *path* bounded to *expected_size*."""
    linfo = os.lstat(path)
    if _is_symlink_or_reparse_stat(linfo):
        raise OSError(errno.ELOOP, "symbolic link not followed", path.name)
    if not stat.S_ISREG(linfo.st_mode):
        raise OSError(errno.EINVAL, "not a regular file", path.name)
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    flags = os.O_RDONLY | no_follow | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)  # fmt: skip
    fd = os.open(path, flags)
    try:
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", path.name)
        same_ino = linfo.st_ino != 0 and (linfo.st_dev, linfo.st_ino) == (
            info.st_dev,
            info.st_ino,
        )
        if not no_follow and not same_ino:
            raise OSError(errno.ELOOP, "file changed during open", path.name)
        if info.st_size != expected_size:
            return None, info.st_size
        digest = hashlib.sha256()
        total = 0
        while True:
            remaining = expected_size - total
            chunk = handle.read(min(_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > expected_size:
                return None, total
            digest.update(chunk)
        return (digest.hexdigest() if total == expected_size else None), total


def _setup_file_model(
    spec: ModelSpec,
    models_dir: Path,
    seams: SetupSeams,
    custom_paths: Mapping[str, Path] | None = None,
) -> SetupResult:
    """Ensure one pinned file model is present at its target path, downloading if needed."""
    custom = custom_paths or {}
    is_custom = spec.name in custom
    dest = custom[spec.name] if is_custom else models_dir / spec.name
    if "\x00" in str(dest):
        return SetupResult(spec.name, "failed", "invalid model path")
    try:
        try:
            linfo = os.lstat(dest)
        except FileNotFoundError:
            linfo = None
        if linfo is not None:
            if _is_symlink_or_reparse_stat(linfo):
                return SetupResult(spec.name, "failed", f"{dest.name} is a symlink")
            if stat.S_ISDIR(linfo.st_mode):
                return SetupResult(spec.name, "failed", f"{dest.name} is a directory")
            if not stat.S_ISREG(linfo.st_mode):
                return SetupResult(
                    spec.name, "failed", f"{dest.name} is not a regular file"
                )
            digest, fsize = _file_sha256(dest, spec.size)
            if digest == spec.sha256:
                return SetupResult(spec.name, "present", "already installed")
            if is_custom and dest.name != spec.name and fsize > 0:
                return SetupResult(spec.name, "present", "custom model already present")
        seams.download(spec, dest)
    except (DownloadError, OSError) as error:
        return SetupResult(
            spec.name, "failed", _redact_error(error, [dest.parent, models_dir])
        )
    return SetupResult(spec.name, "downloaded", "verified SHA-256")


def _setup_ollama_model(
    ollama_models: Path, caption_model: str, seams: SetupSeams
) -> SetupResult:
    """Pull *caption_model* into *ollama_models* when Ollama is installed."""
    if "\x00" in str(ollama_models):
        return SetupResult(caption_model, "failed", "invalid Ollama models path", "open-settings:ollama_models")  # fmt: skip
    try:
        cd_doctor.validate_local_caption_model(caption_model)
    except CamsplitError as error:
        return SetupResult(caption_model, "failed", str(error), "open-settings:caption_model")  # fmt: skip
    if seams.which(cs_ollama_server.OLLAMA) is None:
        return SetupResult(
            caption_model,
            "skipped",
            "ollama not found (checked PATH and standard install folders)",
        )
    code, detail = seams.ollama_pull(ollama_models, caption_model)
    if code == 0:
        return SetupResult(caption_model, "pulled", detail or "ready")
    return SetupResult(caption_model, "failed", detail or f"exited {code}")


def _has_model_path_collision(
    manifest: Sequence[ModelSpec],
    models_dir: Path,
    custom_paths: Mapping[str, Path],
) -> bool:
    """True when two manifest models resolve to the same destination path."""
    seen: set[Path] = set()
    for spec in manifest:
        dest = custom_paths.get(spec.name, models_dir / spec.name)
        if "\x00" in str(dest):
            continue
        resolved = Path(os.path.realpath(dest))
        if resolved in seen:
            return True
        seen.add(resolved)
    return False


def format_global_record(results: Sequence[SetupResult]) -> str:
    """Format *results* as a single-line schema-1 ``dock-record:`` JSON string."""
    ready = sum(1 for r in results if r.status in ("present", "downloaded", "pulled"))
    failed = sum(1 for r in results if r.status == "failed")
    items: list[dict[str, object]] = []
    for item in results:
        status = (
            "ok"
            if item.status in ("present", "downloaded", "pulled")
            else ("info" if item.status == "skipped" else "fail")
        )
        row: dict[str, object] = {
            "name": cd_doctor.sanitize_line(item.name)[:200] or "model",
            "status": status,
            "badge": item.status,
            "detail": cd_doctor.sanitize_line(item.detail)[:1000],
        }
        if item.status == "failed":
            row["action"] = cd_doctor._record_action(item.fix_action) or {
                "label": "Retry setup",
                "kind": "run-global",
                "target": "setup-models",
            }
        items.append(row)
    return cd_doctor.encode_global_record(
        "Setup Models", f"{ready} ready, {failed} failed", items
    )


def _print_results(results: Sequence[SetupResult], out: TextIO) -> int:
    """Print one sanitized line per result plus summary; return failed count."""
    for item in results:
        name = cd_doctor.sanitize_line(item.name)
        detail = cd_doctor.sanitize_line(item.detail)
        print(f"{item.status} {name}: {detail}", file=out, flush=True)
    ready = sum(1 for r in results if r.status in ("present", "downloaded", "pulled"))
    failed = sum(1 for r in results if r.status == "failed")
    print(f"models: {ready} ready · {failed} failed", file=out, flush=True)
    return failed


def run_setup_models(
    *,
    whisper_model: Path | None = None,
    vad_model: Path | None = None,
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
    try:
        models_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        detail = _redact_error(error, [models_dir, models_dir.parent])
        msg = f"cannot create models folder: {detail}"
        res = [SetupResult(spec.name, "failed", msg) for spec in manifest]
        _print_results(res, out)
        return 1, res
    o_dir = ollama_models if ollama_models is not None else models_dir / "ollama"

    custom_paths: dict[str, Path] = {}
    if whisper_model is not None:
        custom_paths[cs_transcribe.MODEL_NAME] = whisper_model
    if vad_model is not None:
        custom_paths[cs_transcribe.VAD_MODEL_NAME] = vad_model

    if _has_model_path_collision(manifest, models_dir, custom_paths):
        results = [
            SetupResult(
                spec.name, "failed", "whisper and vad model paths must differ",
                fix_action="open-settings:whisper_model",
            )
            for spec in manifest
        ]  # fmt: skip
    else:
        results = [_setup_file_model(s, models_dir, active, custom_paths) for s in manifest]  # fmt: skip
    results.append(_setup_ollama_model(o_dir, caption_model, active))
    failed = _print_results(results, out)
    return (1 if failed else 0), results
