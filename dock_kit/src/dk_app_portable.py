"""Build, sign, and optionally notarize a portable Homebrew Dock app bundle.

Portable bundles embed no build-machine paths: ``Contents/Resources/dock-app.json``
stores only the Homebrew formula name and prefix-relative paths, and the signed `.app`
is written to an explicit output folder rather than ``~/Applications``.

Entry point assumptions: imported lazily by ``dk_app_install`` or ``dk_cli_modes``
with this folder, ``atomic_write``, and ``signed_app`` on ``sys.path``.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import app_bundle
import app_icon
import dk_app_scratch
import sa_notarize
from app_bundle import BuildFailed, Refused
from app_host import Host
from app_install import make_private
from dk_app_layout import (
    SETTINGS_RESOURCE,
    NoAppSection,
    layout_for,
    plist_extra,
    settings_bytes,
)
from dk_manifest import Manifest
from sa_notarize import NotarizeResult

#: The Swift package the app is built from, inside this kit.
APP_PACKAGE: Final = Path(__file__).resolve().parents[1] / "app"
#: The staging folder's subfolder the bundle's resources are made in.
RESOURCES_DIRNAME: Final = "resources"
#: Default prefix-relative Python interpreter inside a Homebrew formula.
DEFAULT_PORTABLE_PYTHON_REL: Final = "libexec/venv/bin/python"
#: Exit codes matching ``dk_app_install``.
EXIT_DONE: Final = 0
EXIT_FAILED: Final = 1
EXIT_REFUSED: Final = 2
#: Allowed Keychain profile identifier matching ``sa_notarize``.
_PROFILE_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)


@dataclass(frozen=True)
class PortableBuildResult:
    """Result of building a portable `.app` bundle and optionally notarizing it."""

    bundle: Path
    notarized: NotarizeResult | None = None


def default_entry_rel(entry: Path) -> str:
    """Default prefix-relative entry script path derived from *entry*'s file name."""
    return f"libexec/dock/{entry.name}"


def stage_bundle(  # pragma: only-on posix
    host: Host,
    manifest: Manifest,
    staging: Path,
    scratch: Path,
    settings_data: bytes,
    identity: str,
    *,
    secure_timestamp: bool = False,
) -> Path:
    """Build in *scratch*, draw, assemble, sign, and verify in *staging*; the bundle."""
    layout = layout_for(manifest)
    built = app_bundle.swift_build(host, APP_PACKAGE, scratch, layout.executable)
    resources = staging / RESOURCES_DIRNAME
    resources.mkdir()
    app = manifest.app
    assert app is not None  # layout_for has refused a manifest without one
    icns = app_icon.build_icns(
        app.icon, resources, run=host.run, small_svg=app.small_icon
    )
    settings = resources / SETTINGS_RESOURCE
    settings.write_bytes(settings_data)
    plist = app_bundle.info_plist(layout, ui_element=False, extra=plist_extra(manifest))
    bundle = app_bundle.assemble(
        layout,
        staging,
        built,
        plist,
        resources={app_icon.ICNS_NAME: icns, SETTINGS_RESOURCE: settings},
    )
    # The hardened runtime: the loader ignores DYLD_ variables and a debugger cannot
    # attach, so nothing can inject code into the app that runs the tool. It needs no
    # entitlement, since the app loads no plug-in, uses no JIT, and only starts children.
    app_bundle.sign_bundle(
        host,
        bundle,
        identity,
        hardened_runtime=True,
        secure_timestamp=secure_timestamp,
    )
    return bundle


def _validate_notarize_inputs(  # pragma: only-on posix
    keychain_profile: str, out_zip: Path
) -> None:
    """Validate notarization profile and archive target before building anything."""
    if not _PROFILE_RE.fullmatch(keychain_profile) or keychain_profile.startswith("-"):
        raise Refused(
            "notarize_profile must be 1 to 64 ASCII characters [A-Za-z0-9._-] "
            "and must not start with '-'"
        )
    if out_zip.is_symlink() or out_zip.is_dir():
        raise Refused(
            f"notarized archive target {out_zip} must not be a symlink or directory"
        )


def build_portable_app(
    manifest: Manifest,
    entry: Path,
    out_dir: Path,
    signing_config: Path,
    host: Host,
    *,
    formula: str,
    python_rel: str = DEFAULT_PORTABLE_PYTHON_REL,
    entry_rel: str | None = None,
    secure_timestamp: bool = True,
    notarize_profile: str | None = None,
    temp_root: Path | None = None,
) -> PortableBuildResult:
    """Build, sign, and optionally notarize a portable `.app` bundle into *out_dir*.

    Skips linked-worktree checks, local Python checks, ``~/Applications``, and
    LaunchServices registration so release builds run cleanly from any worktree.
    """
    if notarize_profile is not None and not secure_timestamp:
        raise Refused("notarization requires secure_timestamp=True")
    try:
        layout = layout_for(manifest)
        resolved_entry_rel = (
            entry_rel if entry_rel is not None else default_entry_rel(entry)
        )
        settings = settings_bytes(
            manifest,
            None,
            None,
            None,
            homebrew={
                "formula": formula,
                "python_rel": python_rel,
                "entry_rel": resolved_entry_rel,
            },
        )
    except (NoAppSection, ValueError) as error:
        raise Refused(str(error)) from None

    identity = app_bundle.read_identity(host, signing_config)
    resolved_out = app_bundle.require_signable_folder(out_dir, host.home)
    final_bundle = resolved_out / layout.app_name
    if os.path.lexists(final_bundle):
        raise Refused(
            f"{final_bundle} already exists; remove it or choose another output folder"
        )
    out_zip = resolved_out / f"{layout.app_name}.zip"
    if notarize_profile is not None:
        _validate_notarize_inputs(notarize_profile, out_zip)

    staging = resolved_out / f".staging-{host.pid}"
    if os.path.islink(staging):
        raise Refused(f"staging path {staging} must not be a symbolic link")
    try:  # pragma: only-on posix
        if staging.exists():
            shutil.rmtree(staging)
        make_private(staging)
        try:
            with dk_app_scratch.build_scratch(
                layout.bundle_id, temp_root, err=host.err
            ) as scratch:
                staged = stage_bundle(
                    host,
                    manifest,
                    staging,
                    scratch,
                    settings,
                    identity,
                    secure_timestamp=secure_timestamp,
                )
            os.rename(staged, final_bundle)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    except OSError as error:
        raise BuildFailed(
            f"portable build failed: {type(error).__name__}: {error}"
        ) from None

    notarized: NotarizeResult | None = None  # pragma: only-on posix
    if notarize_profile is not None:  # pragma: only-on posix
        notarized = sa_notarize.notarize_bundle(
            host,
            final_bundle,
            keychain_profile=notarize_profile,
            out_zip=out_zip,
        )
    return PortableBuildResult(  # pragma: only-on posix
        bundle=final_bundle, notarized=notarized
    )


def run_build_portable(
    manifest: Manifest,
    entry: Path,
    out_dir: Path,
    signing_config: Path,
    host: Host,
    *,
    formula: str,
    python_rel: str = DEFAULT_PORTABLE_PYTHON_REL,
    entry_rel: str | None = None,
    secure_timestamp: bool = True,
    notarize_profile: str | None = None,
) -> int:
    """``--mode build-portable``: build, sign, and optionally notarize into *out_dir*."""
    try:
        result = build_portable_app(
            manifest,
            entry,
            out_dir,
            signing_config,
            host,
            formula=formula,
            python_rel=python_rel,
            entry_rel=entry_rel,
            secure_timestamp=secure_timestamp,
            notarize_profile=notarize_profile,
        )
    except Refused as error:
        print(f"could not build portable app: {error}", file=host.err)
        return EXIT_REFUSED
    except BuildFailed as error:  # pragma: only-on posix
        print(f"could not build portable app: {error}", file=host.err)
        return EXIT_FAILED
    print(f"built {result.bundle}", file=host.out)  # pragma: only-on posix
    if result.notarized is not None:  # pragma: only-on posix
        print(f"notarized {result.notarized.zip_path}", file=host.out)
        print(f"sha256: {result.notarized.sha256}", file=host.out)
    return EXIT_DONE  # pragma: only-on posix
