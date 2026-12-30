"""Notarize, staple, Gatekeeper-verify, and archive a Developer ID signed `.app` bundle.

The pipeline runs exclusively through `Host.run` using Apple's pinned system binaries
(`ditto`, `xcrun`, and `spctl`), validating every path before any tool starts and
keeping all staging files in a private (`0700`) folder removed on both success and
`BaseException`. Credentials travel only as a Keychain profile name stored out-of-band
via ``xcrun notarytool store-credentials``; no Apple ID, password, or team ID is
accepted here, and every tool failure message is redacted before it leaves this module.

Entry point assumptions: imported by an app or kit module with this library's ``src/``
and shared libraries (`atomic_write`, `swgate_signing`) on ``sys.path``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import swgate_signing
from app_bundle import BuildFailed
from app_host import Host
from app_install import make_private
from app_signable import Refused, require_signable_folder, validate_bundle_target

#: Timeout for each ``ditto -c -k --keepParent`` archiving step.
DITTO_TIMEOUT_S: Final = 120.0
#: Timeout for ``xcrun notarytool submit --wait`` (Apple notary queue + scan).
NOTARIZE_TIMEOUT_S: Final = 1800.0
#: Timeout for each ``xcrun stapler`` step (`staple` and `validate`).
STAPLER_TIMEOUT_S: Final = 120.0
#: Timeout for Gatekeeper assessment (``spctl -a -vv -t exec``).
SPCTL_TIMEOUT_S: Final = 60.0
#: Allowed Keychain profile identifier: 1 to 64 ASCII characters, no whitespace.
_PROFILE_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
#: Disallowed single-segment names for bundle or output zip targets.
_DOT_NAMES: Final = frozenset({".", ".."})
#: Number of random bytes used to name a private staging subdirectory.
_STAGING_TOKEN_BYTES: Final = 6
#: Chunk size when hashing and reading the final release zip through a nofollow fd.
_READ_CHUNK_BYTES: Final = 65536
_O_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK: Final = getattr(os, "O_NONBLOCK", 0)
_O_BINARY: Final = getattr(os, "O_BINARY", 0)
#: Absolute macOS system binary paths (never resolved via PATH).
_DITTO: Final = "/usr/bin/ditto"
_XCRUN: Final = "/usr/bin/xcrun"
_SPCTL: Final = "/usr/sbin/spctl"


@dataclass(frozen=True)
class NotarizeResult:
    """Result of notarizing, stapling, verifying, and archiving a signed bundle."""

    zip_path: Path
    sha256: str
    submission_id: str


def _validate_profile(keychain_profile: str) -> None:
    """Refuse an empty, flag-like, or non-ASCII Keychain profile name."""
    if not _PROFILE_RE.fullmatch(keychain_profile) or keychain_profile.startswith("-"):
        raise Refused(
            "keychain_profile must be 1 to 64 ASCII characters [A-Za-z0-9._-] "
            "and must not start with '-'"
        )


def _validate_bundle_name(bundle: Path) -> None:
    """Refuse a bundle path whose final segment is empty, `.`, or `..`."""
    if not bundle.name or bundle.name in _DOT_NAMES:
        raise Refused("bundle must name an .app folder, not a root or dot path")


def _validate_out_zip(out_zip: Path, home: Path) -> Path:
    """Validate `out_zip`'s parent folder and target path; return the resolved zip path."""
    if not out_zip.name or out_zip.name in _DOT_NAMES:
        raise Refused("out_zip must name a file, not a directory")
    out_dir = require_signable_folder(out_zip.parent, home)
    final_zip = out_dir / out_zip.name
    if final_zip.is_symlink() or final_zip.is_dir():
        shown = swgate_signing.render_path(final_zip, home)
        raise Refused(f"out_zip {shown} must not be a symbolic link or directory")
    return final_zip


def _resolve_work_dir(work_dir: Path, home: Path) -> Path:
    """Anchor `work_dir`, validate its deepest existing parent, and make it private."""
    anchored = Path(os.path.abspath(work_dir))
    tail: list[str] = []
    probe = anchored
    while not os.path.lexists(probe):
        if probe.parent == probe:
            break
        tail.append(probe.name)
        probe = probe.parent
    existing = require_signable_folder(probe, home)
    resolved = existing.joinpath(*reversed(tail))
    make_private(resolved)
    return resolved


def _redact_output(text: str, keychain_profile: str, home: Path) -> str:
    """Scrub identities, team IDs, home paths, and `keychain_profile` from tool output."""
    scrubbed = swgate_signing.redact(text.strip(), keychain_profile, home=home)
    return scrubbed.replace(keychain_profile, "<profile>")


def _run_tool(
    host: Host, argv: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run one external tool through `host.run`; timeout or OSError becomes BuildFailed."""
    try:
        return host.run(argv, cwd=host.script.parent, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BuildFailed(f"{argv[0]} timed out after {timeout:g}s") from None
    except OSError as error:
        raise BuildFailed(f"could not run {argv[0]} ({type(error).__name__})") from None


def _run_checked(
    host: Host,
    argv: list[str],
    timeout: float,
    step: str,
    keychain_profile: str,
) -> subprocess.CompletedProcess[str]:
    """Run one tool step and raise `BuildFailed` with redacted output on nonzero exit."""
    done = _run_tool(host, argv, timeout)
    if done.returncode != 0:
        raw = done.stderr.strip() or done.stdout.strip()
        detail = _redact_output(raw, keychain_profile, host.home)
        raise BuildFailed(f"{step} failed (exit {done.returncode}): {detail}")
    return done


def _ditto_zip(host: Host, bundle: Path, dest_zip: Path, keychain_profile: str) -> None:
    """Archive `bundle` into `dest_zip` with ``ditto -c -k --keepParent`` and verify it."""
    argv = [_DITTO, "-c", "-k", "--keepParent", str(bundle), str(dest_zip)]
    _run_checked(host, argv, DITTO_TIMEOUT_S, "ditto", keychain_profile)
    try:
        info = dest_zip.lstat()
    except OSError:
        raise BuildFailed("ditto produced an empty or missing archive") from None
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        raise BuildFailed("ditto produced an empty or missing archive")


def _parse_json_object(raw: str) -> dict[str, object] | None:
    """Parse `raw` as a JSON object; return None when invalid or not a JSON dict."""
    try:
        parsed: object = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(k): v for k, v in parsed.items()}


def _notarytool_submit(host: Host, submit_zip: Path, keychain_profile: str) -> str:
    """Submit `submit_zip` to Apple notarytool, wait, and return the accepted submission ID."""
    argv = [
        _XCRUN,
        "notarytool",
        "submit",
        str(submit_zip),
        "--keychain-profile",
        keychain_profile,
        "--wait",
        "--output-format",
        "json",
    ]
    done = _run_tool(host, argv, NOTARIZE_TIMEOUT_S)
    payload = _parse_json_object(done.stdout)
    raw_id = payload.get("id") if payload is not None else None
    submission_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else ""
    raw_status = payload.get("status") if payload is not None else None
    status = raw_status.strip() if isinstance(raw_status, str) else ""
    detail = _redact_output(
        f"{done.stderr}\n{done.stdout}", keychain_profile, host.home
    )
    safe_id = (
        _redact_output(submission_id, keychain_profile, host.home)
        if submission_id
        else ""
    )
    id_note = f" (id {safe_id})" if safe_id else ""
    if done.returncode != 0:
        raise BuildFailed(
            f"xcrun notarytool submit failed (exit {done.returncode}){id_note}: {detail}"
        )
    if payload is None:
        raise BuildFailed(
            f"xcrun notarytool submit did not return a JSON object: {detail}"
        )
    if status != "Accepted" or not submission_id:
        shown_status = status or "missing status"
        raise BuildFailed(f"notarization rejected ({shown_status}){id_note}: {detail}")
    return submission_id


#: Hard cap on notarized release archive size read into memory (512 MiB).
_MAX_ARCHIVE_BYTES = 512 * 1024 * 1024


def _read_regular_and_hash(path: Path) -> tuple[bytes, str]:
    """Read regular file `path` via a nofollow descriptor and return `(bytes, sha256)`."""
    fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):  # pragma: no cover - TOCTOU non-regular
            raise OSError(f"{path} is not a regular file")
        hasher = hashlib.sha256()
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb", closefd=False) as handle:
            while chunk := handle.read(_READ_CHUNK_BYTES):
                total += len(chunk)
                if total > _MAX_ARCHIVE_BYTES:
                    raise OSError(f"{path} exceeds {_MAX_ARCHIVE_BYTES} bytes")
                hasher.update(chunk)
                chunks.append(chunk)
        return b"".join(chunks), hasher.hexdigest()
    finally:
        os.close(fd)


def _publish_zip(release_zip: Path, final_zip: Path, home: Path) -> str:
    """Read `release_zip` nofollow, compute SHA-256, and replace `final_zip` atomically."""
    try:
        payload, digest = _read_regular_and_hash(release_zip)
        atomic_write.replace_bytes(final_zip, payload)
    except OSError as error:
        shown = swgate_signing.render_path(final_zip, home)
        raise BuildFailed(
            f"could not write notarized archive {shown} ({type(error).__name__})"
        ) from None
    return digest


def notarize_bundle(
    host: Host,
    bundle: Path,
    *,
    keychain_profile: str,
    out_zip: Path,
    work_dir: Path | None = None,
) -> NotarizeResult:
    """Notarize, staple, Gatekeeper-verify, and zip `bundle` atomically into `out_zip`.

    Validates `keychain_profile`, `bundle`, `out_zip`, and any `work_dir` before running
    any external tool, stages temporary archives in a private `0700` subdirectory removed
    in a `finally` block, and returns a `NotarizeResult` carrying the final zip path,
    SHA-256 hex digest, and Apple notarization submission ID.
    """
    _validate_profile(keychain_profile)
    _validate_bundle_name(bundle)
    signed_parent = require_signable_folder(bundle.parent, host.home)
    signed_bundle = signed_parent / bundle.name
    validate_bundle_target(signed_bundle)
    final_zip = _validate_out_zip(out_zip, host.home)

    staging_root = (
        _resolve_work_dir(work_dir, host.home)
        if work_dir is not None
        else final_zip.parent
    )
    staging = (
        staging_root / f".notarize-{host.pid}-{secrets.token_hex(_STAGING_TOKEN_BYTES)}"
    )
    make_private(staging)
    try:
        submit_zip = staging / "submit.zip"
        _ditto_zip(host, signed_bundle, submit_zip, keychain_profile)
        submission_id = _notarytool_submit(host, submit_zip, keychain_profile)
        _run_checked(
            host,
            [_XCRUN, "stapler", "staple", str(signed_bundle)],
            STAPLER_TIMEOUT_S,
            "xcrun stapler staple",
            keychain_profile,
        )
        _run_checked(
            host,
            [_XCRUN, "stapler", "validate", str(signed_bundle)],
            STAPLER_TIMEOUT_S,
            "xcrun stapler validate",
            keychain_profile,
        )
        _run_checked(
            host,
            [_SPCTL, "-a", "-vv", "-t", "exec", str(signed_bundle)],
            SPCTL_TIMEOUT_S,
            "spctl",
            keychain_profile,
        )
        release_zip = staging / "release.zip"
        _ditto_zip(host, signed_bundle, release_zip, keychain_profile)
        digest = _publish_zip(release_zip, final_zip, host.home)
        return NotarizeResult(
            zip_path=final_zip, sha256=digest, submission_id=submission_id
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)
