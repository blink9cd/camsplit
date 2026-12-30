"""Install and remove a manifest's page app, through signed_app: ``install-app``, ``uninstall-app``.

Install runs ``validate -> act -> confirm -> record``:

1. **Validate.** Refuse an entry script in a linked git worktree (often removed once its
   work is done, taking the backend the app runs with it), an interpreter that is not an
   executable file or reports a version below the manifest's floor, a link in any web
   entry the manifest includes (whose copy must hold only the client's own files), a
   ``web_extra`` source that is no longer a regular file, has become a link, or no
   longer resolves to its loaded location inside the root, a
   ``web_extra`` bundle path that collides with an included entry or another extra, a
   malformed or in-checkout signing setting (an absent setting falls back to ad-hoc
   signing ``-`` with a warning), and anything at the app's path that is not the kit's own
   bundle.
2. **Act.** In the state folder, made private: sweep the work folders of installs no
   longer running; build the Swift package beside this kit (``app/``) in release into a
   private temp folder; reuse a sibling ``AppIcon.icns`` or draw the icon from the
   manifest's two drawings; write ``page-app.json`` (`pak_manifest.baked_settings`); assemble the
   bundle, a regular Dock app, in a private staging folder, with the web root copied in
   (only the entries its ``web_include`` names) and each ``web_extra`` file beside them;
   sign it with the hardened runtime and verify it there; swap it into ``~/Applications``
   in one atomic step; register it with LaunchServices.
3. **Confirm.** The installed bundle verifies with ``codesign --verify --strict`` and its
   Info.plist reads back its bundle id.
4. **Record.** The bundle recorded under an earlier ``display_name`` is removed and
   unregistered when it is still the kit's own (``pak_record``), and ``app.json`` in the
   state folder records the new one.

With a dry bundle folder, install skips the linked-worktree refusal and every step that
touches the home: it builds, signs and verifies into that folder and stops there, before
``swap_in`` and ``register``.

Entry point assumptions: imported with this folder and signed_app's folder on
``sys.path``; importing signed_app puts its ``src/`` and the libraries it imports there
too. Every process and every fact about the machine comes through signed_app's `Host`,
so a test passes a scripted one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import app_bundle
import app_icon
import app_install
import app_location
import atomic_write
import sa_notarize
from app_bundle import BuildFailed, Refused
from app_host import Host, real_host
import pak_web
from pak_homebrew import (
    DEFAULT_ROOT_REL,
    BuildOptions,
    validate_portable_options,
)
from pak_manifest import Manifest, ManifestError, baked_settings
from pak_quick_action import build_document_types_plist
from pak_record import (
    APP_FILE,
    APPLICATIONS_DIRNAME,
    bundle_id,
    is_link_or_unreadable,
    place_bundle,
    recorded_bundle,
    remove_bundle,
    remove_renamed,
    same_folder,
    write_record,
)

__all__ = [
    "APP_PACKAGE",
    "EXECUTABLE",
    "BuildFailed",
    "Refused",
    "app_path",
    "install_app",
    "is_link_or_unreadable",
    "real_host_for",
    "recorded_bundle",
    "run_install",
    "run_uninstall",
    "same_folder",
    "state_dir",
    "uninstall_app",
]

#: The Swift package the app is built from, inside this kit.
APP_PACKAGE: Final = Path(__file__).resolve().parents[1] / "app"
#: The package's executable product, and the bundle's executable.
EXECUTABLE: Final = "page-app"
#: The bundle's version: the kit's, since one app shell serves every client.
KIT_VERSION: Final = "1.0.0"
#: The bundle resources the app reads: its settings and its page.
SETTINGS_RESOURCE: Final = "page-app.json"
WEB_RESOURCE: Final = "web"
#: What the interpreter runs to report its version, and how long it may take.
VERSION_PROBE: Final = "import sys; print(sys.version_info[:2])"
PROBE_TIMEOUT_S: Final = 30.0
#: The probe's answer, a two-tuple printed by Python.
_VERSION_ANSWER: Final = re.compile(r"\((\d+), (\d+)\)")
#: The state folder, under the home: the install's work folders, and the app's requests.
_STATE_PARENT: Final = ("Library", "Application Support")
_STATE_SUFFIX: Final = "-page-app"
#: The exit codes of the two modes: done, a step failed, refused.
EXIT_DONE: Final = 0
EXIT_FAILED: Final = 1
EXIT_REFUSED: Final = 2


@dataclass(frozen=True)
class PageAppLayout:
    """The bundle's names and version, as signed_app's `BundleSpec` reads them."""

    bundle_id: str
    display_name: str
    executable: str
    version: str
    app_name: str


def layout_for(manifest: Manifest) -> PageAppLayout:
    """*manifest*'s bundle names."""
    return PageAppLayout(
        bundle_id=manifest.bundle_id,
        display_name=manifest.display_name,
        executable=EXECUTABLE,
        version=KIT_VERSION,
        app_name=manifest.app_name,
    )


def app_path(manifest: Manifest, home: Path) -> Path:
    """Where *manifest*'s app is installed under *home*."""
    return home / APPLICATIONS_DIRNAME / manifest.app_name


def state_dir(manifest: Manifest, home: Path) -> Path:
    """*manifest*'s state folder under *home*."""
    return home.joinpath(*_STATE_PARENT, manifest.name + _STATE_SUFFIX)


def check_python(host: Host, python: Path, floor: tuple[int, int]) -> None:
    """Refused unless *python* is an executable file reporting *floor* or above."""
    if not (os.path.isfile(python) and os.access(python, os.X_OK)):
        raise Refused(f"the interpreter is not an executable file: {python}")
    argv = [str(python), "-c", VERSION_PROBE]
    try:
        done = host.run(argv, cwd=host.script.parent, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(
            f"could not run the interpreter {python} to read its version "
            f"({type(error).__name__})"
        ) from None
    found = _VERSION_ANSWER.fullmatch(done.stdout.strip())
    if done.returncode != 0 or found is None:
        raise Refused(
            f"the interpreter {python} did not report its version "
            f"(exit {done.returncode})"
        )
    version = (int(found[1]), int(found[2]))
    if version < floor:
        raise Refused(
            f"the interpreter {python} is Python {version[0]}.{version[1]}, below the "
            f"manifest's floor {floor[0]}.{floor[1]}"
        )


def _refuse_unless_ours(final: Path, manifest: Manifest) -> bool:
    """Whether the kit's own bundle is at *final*; Refused for anything else there."""
    if not os.path.lexists(final):
        return False
    if is_link_or_unreadable(final) or bundle_id(final) != manifest.bundle_id:
        raise Refused(
            f"{final} belongs to another app (it is not {manifest.bundle_id}); "
            "move it aside and run this again"
        )
    return True


def _validate(
    manifest: Manifest,
    python: Path,
    signing_config: Path,
    host: Host,
    *,
    dry: bool,
    options: BuildOptions,
) -> tuple[str, dict[str, str] | None]:
    """Every refusal install makes before it builds; `(identity, homebrew)`."""
    try:
        homebrew = validate_portable_options(options, dry=dry)
    except ManifestError as error:
        raise Refused(str(error)) from None
    if not dry:
        app_install.refuse_linked_worktree(host)
    if homebrew is None:
        check_python(host, python, manifest.python_floor)
    pak_web.refuse_web_links(manifest)
    pak_web.refuse_bad_extras(manifest)
    identity = app_bundle.read_identity(
        host,
        signing_config,
        allow_adhoc=True,
        warn=lambda message: print(f"WARNING: {message}", file=host.err),
    )
    if options.secure_timestamp and identity == app_bundle.ADHOC_IDENTITY:
        raise Refused("secure_timestamp requires a signing identity, not ad-hoc '-'")
    if not dry:
        _refuse_unless_ours(app_path(manifest, host.home), manifest)
    return identity, homebrew


def _stage(
    host: Host,
    manifest: Manifest,
    python: Path,
    identity: str,
    *,
    out_dir: Path,
    work: Path,
    homebrew: Mapping[str, str] | None = None,
    secure_timestamp: bool = False,
) -> Path:
    """Build in *work*, draw, assemble into *out_dir*, copy the page, sign; the bundle."""
    layout = layout_for(manifest)
    built = app_bundle.swift_build(host, APP_PACKAGE, work / "build", EXECUTABLE)
    resources = work / "resources"
    resources.mkdir()
    icns = app_icon.build_icns(
        manifest.icon, resources, run=host.run, small_svg=manifest.small_icon
    )
    settings = resources / SETTINGS_RESOURCE
    settings.write_text(
        _settings_text(manifest, python, homebrew=homebrew),
        encoding="utf-8",
        newline="\n",
    )
    extra_plist: dict[str, object] = {
        "CFBundleIconFile": app_icon.ICON_FILE_KEY,
        **build_document_types_plist(manifest),
    }
    plist = app_bundle.info_plist(layout, ui_element=False, extra=extra_plist)
    bundle = app_bundle.assemble(
        layout,
        out_dir,
        built,
        plist,
        resources={app_icon.ICNS_NAME: icns, SETTINGS_RESOURCE: settings},
    )
    pak_web.copy_web(manifest, bundle / "Contents" / "Resources" / WEB_RESOURCE)
    # The hardened runtime: the loader ignores DYLD_ variables and a debugger cannot
    # attach, so nothing can inject code into the app that runs the backend. It needs no
    # entitlement, since the app loads no plug-in, uses no JIT, and only starts children.
    # The signature seals page-app.json, so the page cannot widen the action allowlist.
    app_bundle.sign_bundle(
        host,
        bundle,
        identity,
        hardened_runtime=True,
        secure_timestamp=secure_timestamp,
    )
    return bundle


def _settings_text(
    manifest: Manifest, python: Path, *, homebrew: Mapping[str, str] | None = None
) -> str:
    """``page-app.json``'s text: the baked settings, sorted, one trailing newline."""
    baked = baked_settings(manifest, python, homebrew=homebrew)
    return json.dumps(baked, indent=2, sort_keys=True) + "\n"


def _confirm(  # pragma: only-on posix
    host: Host, final: Path, manifest: Manifest
) -> None:
    """BuildFailed unless the installed bundle verifies and reads back its bundle id."""
    try:
        done = host.run(
            app_bundle.verify_argv(final),
            cwd=final.parent,
            timeout=app_bundle.CODESIGN_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BuildFailed(
            f"could not verify the installed app ({type(error).__name__})"
        ) from None
    # Its output is never shown: codesign's words can name the signing identity.
    if done.returncode != 0:
        raise BuildFailed(
            f"the installed app at {final} did not verify (exit {done.returncode})"
        )
    if bundle_id(final) != manifest.bundle_id:
        raise BuildFailed(f"the installed app at {final} does not read back its id")


def _install(  # pragma: only-on posix
    manifest: Manifest,
    python: Path,
    identity: str,
    host: Host,
    temp_root: Path | None,
    *,
    secure_timestamp: bool = False,
) -> Path:
    """Stage, place and confirm the app in the home's Applications folder; its path."""
    state = state_dir(manifest, host.home)
    final = app_path(manifest, host.home)
    recorded = recorded_bundle(state)
    app_install.make_private(state)
    app_install.sweep_stale_work(state, host.pid, host.err)
    app_location.require_app_folder(final.parent, state, host.uid)
    staging = state / f".staging-{host.pid}"
    if os.path.lexists(staging):
        st = staging.lstat()
        if atomic_write.is_link_like(st.st_mode, getattr(st, "st_file_attributes", 0)):
            raise Refused(f"refusing symlinked staging path {staging}")
        shutil.rmtree(staging)
    app_install.make_private(staging)
    try:
        with tempfile.TemporaryDirectory(dir=temp_root) as work:
            bundle = _stage(
                host,
                manifest,
                python,
                identity,
                out_dir=staging,
                work=Path(work),
                secure_timestamp=secure_timestamp,
            )
        place_bundle(host, bundle, final)
    finally:
        # Gone once the swap succeeds; left when a step before it failed.
        shutil.rmtree(staging, ignore_errors=True)
    _confirm(host, final, manifest)
    # Before the record, so a removal that fails leaves app.json naming the old bundle
    # and the next install tries again.
    remove_renamed(host, state, recorded, final, manifest.bundle_id)
    write_record(state, final)
    return final


def install_app(
    manifest: Manifest,
    python: Path,
    signing_config: Path,
    host: Host,
    *,
    dry_bundle: Path | None = None,
    temp_root: Path | None = None,
    portable_formula: str | None = None,
    root_rel: str = DEFAULT_ROOT_REL,
    secure_timestamp: bool = False,
    notarize_profile: str | None = None,
) -> Path:
    """Build, sign, place, register and confirm *manifest*'s app; its path.

    *python* is the interpreter the app runs each action's ``{python}`` with (unused when
    *portable_formula* is set). With *dry_bundle*, the bundle is built, signed and
    verified into that folder, optionally notarized when *notarize_profile* is given, and
    nothing is installed or registered. The build runs under *temp_root* (the system
    temporary folder when None). Refused (exit 2) before anything is built; BuildFailed
    (exit 1) for a step that fails after.
    """
    python = Path(os.path.abspath(python))
    options = BuildOptions(
        portable_formula=portable_formula,
        root_rel=root_rel,
        secure_timestamp=secure_timestamp,
        notarize_profile=notarize_profile,
    )
    identity, homebrew = _validate(
        manifest,
        python,
        signing_config,
        host,
        dry=dry_bundle is not None,
        options=options,
    )
    try:
        if dry_bundle is None:
            return _install(
                manifest,
                python,
                identity,
                host,
                temp_root,
                secure_timestamp=secure_timestamp,
            )
        with tempfile.TemporaryDirectory(dir=temp_root) as work:
            bundle = _stage(
                host,
                manifest,
                python,
                identity,
                out_dir=dry_bundle,
                work=Path(work),
                homebrew=homebrew,
                secure_timestamp=secure_timestamp,
            )
        if notarize_profile is not None:
            out_zip = bundle.parent / f"{bundle.name}.zip"
            done = sa_notarize.notarize_bundle(
                host, bundle, keychain_profile=notarize_profile, out_zip=out_zip
            )
            print(f"notarized {done.zip_path} (sha256 {done.sha256})", file=host.out)
        return bundle
    except OSError as error:
        raise BuildFailed(f"install failed: {type(error).__name__}: {error}") from None


def uninstall_app(manifest: Manifest, host: Host) -> list[Path]:
    """Remove *manifest*'s app when it is the kit's own; the bundles removed.

    The bundle ``app.json`` records goes too when it is the app under an earlier
    ``display_name`` (`pak_record.remove_renamed`), and so does ``app.json``. Refused,
    removing nothing, for anything at the app's path that is not the kit's bundle. The
    rest of the state folder stays.
    """
    state = state_dir(manifest, host.home)
    final = app_path(manifest, host.home)
    recorded = recorded_bundle(state)
    removed: list[Path] = []
    if _refuse_unless_ours(final, manifest):
        remove_bundle(host, state, final)
        removed.append(final)
    old = remove_renamed(host, state, recorded, final, manifest.bundle_id)
    removed.extend([] if old is None else [old])
    (state / APP_FILE).unlink(missing_ok=True)
    return removed


def run_install(
    manifest: Manifest,
    python: Path,
    signing_config: Path,
    host: Host,
    *,
    dry_bundle: Path | None,
    portable_formula: str | None = None,
    root_rel: str = DEFAULT_ROOT_REL,
    secure_timestamp: bool = False,
    notarize_profile: str | None = None,
) -> int:
    """``--mode install-app``: install (or build a dry bundle), then print its path."""
    try:
        bundle = install_app(
            manifest,
            python,
            signing_config,
            host,
            dry_bundle=dry_bundle,
            portable_formula=portable_formula,
            root_rel=root_rel,
            secure_timestamp=secure_timestamp,
            notarize_profile=notarize_profile,
        )
    except Refused as error:
        print(f"could not install the app: {error}", file=host.err)
        return EXIT_REFUSED
    except BuildFailed as error:
        print(f"could not install the app: {error}", file=host.err)
        return EXIT_FAILED
    verb = "installed" if dry_bundle is None else "built (not installed)"
    print(f"{verb} {bundle}", file=host.out)
    return EXIT_DONE


def run_uninstall(manifest: Manifest, host: Host) -> int:
    """``--mode uninstall-app``: remove the app when it is the kit's own."""
    try:
        removed = uninstall_app(manifest, host)
    except Refused as error:
        print(f"could not remove the app: {error}", file=host.err)
        return EXIT_REFUSED
    except BuildFailed as error:
        print(f"could not remove the app: {error}", file=host.err)
        return EXIT_FAILED
    for bundle in removed:
        print(f"removed {bundle}", file=host.out)
    if not removed:
        print("no app installed", file=host.out)
    return EXIT_DONE


def real_host_for(entry: Path) -> Host:  # pragma: no cover - the real host seam
    """This process's host, whose entry script is *entry*, resolved."""
    return real_host(entry.resolve(), fstab=None)
