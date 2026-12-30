"""Install and remove a manifest's Dock app, through signed_app: ``install-app``, ``uninstall-app``.

Install runs ``validate -> act -> confirm -> record``:

1. **Validate.** Refuse a manifest with no `app` section, an entry script in a linked
   git worktree (which is often removed once its work is done), a missing default-role
   interpreter (named roles such as ``sync`` are optional at install time), a role
   given that no command names, a given path that is not an executable file, a missing
   signing identity, and anything at the app's path that is not the kit's own bundle.
2. **Act.** In the state folder, made private: sweep the work folders of installs no
   longer running and the build cache earlier installs kept there; build the app
   package beside this kit (``app/``) in release into a private folder under the
   system temporary folder, removed once the bundle is signed (``dk_app_scratch``);
   draw the icon from the manifest's two drawings; write ``dock-app.json``, with the
   installing shell's ``PATH``; assemble the bundle, a regular Dock app, in a private
   staging folder; sign and verify it there; swap it into ``~/Applications`` in one
   atomic step; register it with LaunchServices.
3. **Confirm.** The installed bundle verifies with ``codesign --verify --strict`` and
   its Info.plist reads back its bundle id.
4. **Record.** Write ``app.json`` (the bundle and the scheme, which the runner's
   hand-off reads) and ``roles.json`` (the roles the commands name), each atomically.

Only the two app modes import this module, so the Quick Action path never imports
signed_app. signed_app's folder must be on ``sys.path`` (a tool's entry script puts it
there, beside the kit's other libraries); importing signed_app puts its ``src/`` and the
libraries it imports there too.

Entry point assumptions: imported lazily by ``dk_cli_modes``, with this folder,
``atomic_write`` and signed_app's folder on ``sys.path``. Every process and every fact
about the machine comes through signed_app's `Host`, so a test passes a scripted one.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

import atomic_write
import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import app_bundle
from dk_app_portable import (
    PortableBuildResult,
    build_portable_app,
    run_build_portable,
    stage_bundle,
)
import app_location
import dk_app_scratch
import dk_handoff
import dk_roles
import dk_spool
from app_bundle import BuildFailed, Refused
from app_host import Host, real_host
from app_install import make_private, refuse_linked_worktree, swap_in, sweep_stale_work
from dk_actions import ACTION_NAME_PATTERN, PYTHON_ROLE_DEFAULT, python_roles
from dk_app_layout import (
    AppLayout,
    NoAppSection,
    layout_for,
    scheme_for,
    settings_bytes,
)
from dk_app_open import bundle_id, is_link_or_unreadable
from dk_handoff import APP_FILE, NOTIFICATIONS_FILE
from dk_manifest import Manifest

#: The Swift package the app is built from, inside this kit.
APP_PACKAGE: Final = Path(__file__).resolve().parents[1] / "app"
#: The folder under the home the app is installed into.
APPLICATIONS_DIRNAME: Final = "Applications"
#: The staging folder's subfolder the bundle's resources are made in.
RESOURCES_DIRNAME: Final = "resources"
#: The exit codes of the two modes: done, a step failed, refused.
EXIT_DONE: Final = 0
EXIT_FAILED: Final = 1
EXIT_REFUSED: Final = 2
#: What separates a role from its path in a ``--python`` value.
_ROLE_SEPARATOR: Final = "="
#: The line install prints after the path: macOS asks the app, not the kit.
NOTIFICATION_HINT: Final = (
    "open it once from Applications and allow its notifications, so a finished run "
    "can open its window"
)

__all__ = [
    "APP_PACKAGE",
    "BuildFailed",
    "PortableBuildResult",
    "Refused",
    "app_path",
    "build_portable_app",
    "install_app",
    "parse_pythons",
    "real_host_for",
    "run_build_portable",
    "run_install",
    "run_uninstall",
    "uninstall_app",
]


def parse_pythons(  # pragma: only-on posix
    values: Sequence[str], default: str
) -> dict[str, str]:
    """Each ``--python <role>=<path>`` value as a role and an absolute path.

    The default role (``""``, `{python}`) is *default* unless a value names it as
    ``=<path>``. Refused for a value with no ``=``, a role that is not a role name, or a
    role given twice. Paths are made absolute but never resolved: a virtual
    environment's interpreter is a link that must stay one.
    """
    pythons: dict[str, str] = {}
    for value in values:
        role, separator, path = value.partition(_ROLE_SEPARATOR)
        if not separator:
            raise Refused(f"--python takes <role>=<path>, or =<path>: {value!r}")
        if role and ACTION_NAME_PATTERN.match(role) is None:
            raise Refused(f"--python: not a role: {role!r}")
        if role in pythons:
            raise Refused(f"--python names the role {role!r} more than once")
        pythons[role] = os.path.abspath(path)
    return {PYTHON_ROLE_DEFAULT: default, **pythons}


def check_pythons(manifest: Manifest, pythons: Mapping[str, str]) -> None:
    """Refused unless *pythons* names only roles *manifest* defines, each executable.

    The default role (``""``) is always required. Named roles (such as ``sync``) are
    optional at install time so an operator can install the app without setting up an
    optional action's environment; running that action later reports a missing
    interpreter cleanly without affecting other actions.
    """
    named = python_roles(manifest.actions) | {PYTHON_ROLE_DEFAULT}
    if PYTHON_ROLE_DEFAULT not in pythons:
        raise Refused(
            "no interpreter is given for the default role: give --python =<path>"
        )
    unnamed = sorted(pythons.keys() - named)
    if unnamed:
        roles = ", ".join(repr(role) for role in unnamed)
        raise Refused(f"the manifest names no role {roles}; leave its --python out")
    for role, path in sorted(pythons.items()):
        if not (
            os.path.isfile(path) and os.access(path, os.X_OK)
        ):  # pragma: only-on posix
            raise Refused(
                f"the interpreter for the role {role!r} is not an executable file: "
                f"{path}"
            )


def app_path(manifest: Manifest, home: Path) -> Path:
    """Where *manifest*'s app is installed under *home*."""
    return home / APPLICATIONS_DIRNAME / layout_for(manifest).app_name


def _refuse_unless_ours(  # pragma: only-on posix
    final: Path, layout: AppLayout
) -> bool:
    """Whether the kit's own bundle is at *final*; Refused for anything else there.

    A link is refused whatever it leads to, and so is a path whose link check cannot be
    answered: the kit replaces or removes only a real bundle folder whose Info.plist
    names this app's bundle id.
    """
    if not os.path.lexists(final):
        return False
    if is_link_or_unreadable(final) or bundle_id(final) != layout.bundle_id:
        raise Refused(
            f"{final} belongs to another app (it is not {layout.bundle_id}); "
            "move it aside and run this again"
        )
    return True


def _validate(
    manifest: Manifest, pythons: Mapping[str, str], signing_config: Path, host: Host
) -> tuple[AppLayout, str]:
    """Every refusal install makes before it builds; the layout and the identity."""
    try:
        layout = layout_for(manifest)
    except NoAppSection as error:
        raise Refused(str(error)) from None
    refuse_linked_worktree(host)
    check_pythons(manifest, pythons)
    identity = app_bundle.read_identity(host, signing_config)
    _refuse_unless_ours(app_path(manifest, host.home), layout)  # pragma: only-on posix
    return layout, identity  # pragma: only-on posix


def _stage(  # pragma: only-on posix
    host: Host,
    manifest: Manifest,
    staging: Path,
    scratch: Path,
    settings_data: bytes,
    identity: str,
) -> Path:
    """Build in *scratch*, draw, assemble, sign, and verify in *staging*; the bundle."""
    return stage_bundle(host, manifest, staging, scratch, settings_data, identity)


def _place(host: Host, staged: Path, final: Path) -> None:  # pragma: only-on posix
    """Swap *staged* in as *final* in one step, register it, and clear the staging folder.

    After an upgrade the staging folder holds the old bundle; a failure to remove it is
    a warning, since the new app is in place and the next install sweeps it.
    """
    try:
        swap_in(staged, final)
    except OSError as error:
        raise BuildFailed(
            f"could not swap the new app into {final} ({type(error).__name__})"
        ) from None
    app_location.register(host, final)
    try:
        shutil.rmtree(staged.parent)
    except OSError as error:
        print(
            f"WARNING: the new app is in place, but could not remove the staging "
            f"folder {staged.parent} ({type(error).__name__}); the next install does",
            file=host.err,
        )


def _confirm(
    host: Host, final: Path, layout: AppLayout
) -> None:  # pragma: only-on posix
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
    if bundle_id(final) != layout.bundle_id:
        raise BuildFailed(f"the installed app at {final} does not read back its id")


def _record(  # pragma: only-on posix
    state: Path, final: Path, manifest: Manifest, pythons: Mapping[str, str]
) -> None:
    """Write ``app.json`` and ``roles.json``, each atomically and private."""
    app_json = {"bundle": str(final), "scheme": scheme_for(manifest)}
    data = (json.dumps(app_json, ensure_ascii=True) + "\n").encode("ascii")
    atomic_write.replace_bytes(state / APP_FILE, data, mode=dk_spool.PRIVATE_FILE_MODE)
    named = {
        role: path for role, path in pythons.items() if role != PYTHON_ROLE_DEFAULT
    }
    dk_roles.write_roles(state, named)


def install_app(
    manifest: Manifest,
    entry: Path,
    pythons: Mapping[str, str],
    signing_config: Path,
    host: Host,
    *,
    path_env: str | None,
    temp_root: Path | None = None,
) -> Path:
    """Build, sign, place, register, confirm and record *manifest*'s app; its path.

    *pythons* maps each interpreter role to its path, the default role (``""``) the one
    the app runs *entry* with. *path_env*, the installing shell's ``PATH``, goes into
    ``dock-app.json``; the build runs under *temp_root* (the system temporary folder
    when None). Refused (exit 2) before anything is built; BuildFailed
    (exit 1) for a step that fails after, with nothing recorded. Once the new bundle
    is confirmed, the one ``app.json`` recorded under an earlier ``display_name`` is
    removed (`_remove_renamed`), since it holds the same bundle id and scheme.
    """
    layout, identity = _validate(manifest, pythons, signing_config, host)
    state = dk_spool.state_dir(manifest.name, host.home)  # pragma: only-on posix
    final = app_path(manifest, host.home)  # pragma: only-on posix
    recorded = dk_handoff.recorded_bundle(state)  # pragma: only-on posix
    try:  # pragma: only-on posix
        make_private(state)
        sweep_stale_work(state, host.pid, host.err)
        dk_app_scratch.remove_old_cache(state, host.err)
        app_location.require_app_folder(final.parent, state, host.uid)
        staging = state / f".staging-{host.pid}"
        if os.path.islink(staging):
            raise Refused(f"staging path {staging} must not be a symbolic link")
        if staging.exists():
            shutil.rmtree(staging)
        make_private(staging)
        settings = settings_bytes(
            manifest, pythons[PYTHON_ROLE_DEFAULT], entry, path_env
        )
        try:
            with dk_app_scratch.build_scratch(
                layout.bundle_id, temp_root, err=host.err
            ) as scratch:
                bundle = _stage(host, manifest, staging, scratch, settings, identity)
            _place(host, bundle, final)
        finally:
            # Gone once the swap succeeds; left when a step before it failed.
            shutil.rmtree(staging, ignore_errors=True)
        _confirm(host, final, layout)
        # Before the record, so a removal that fails leaves app.json naming the old
        # bundle and the next install tries again.
        _remove_renamed(host, state, recorded, final, layout)
        _record(state, final, manifest, pythons)
    except OSError as error:  # pragma: only-on posix
        raise BuildFailed(f"install failed: {type(error).__name__}: {error}") from None
    return final  # pragma: only-on posix


def uninstall_app(  # pragma: only-on posix
    manifest: Manifest, host: Host
) -> list[Path]:
    """Remove *manifest*'s app when it is the kit's own; the bundles removed.

    The bundle ``app.json`` records goes too when it is the app under an earlier
    ``display_name`` (`_remove_renamed`). ``app.json`` and ``app-notifications.json``
    go, so the runner posts its own notifications again; the queue, the history and
    ``roles.json`` stay. Refused, removing nothing, for anything at the app's path that
    is not the kit's bundle.
    """
    try:
        layout = layout_for(manifest)
    except NoAppSection as error:
        raise Refused(str(error)) from None
    state = dk_spool.state_dir(manifest.name, host.home)
    final = app_path(manifest, host.home)
    recorded = dk_handoff.recorded_bundle(state)
    removed: list[Path] = []
    if _refuse_unless_ours(final, layout):
        _remove_bundle(host, state, final)
        removed.append(final)
    old = _remove_renamed(host, state, recorded, final, layout)
    removed.extend([] if old is None else [old])
    for name in (APP_FILE, NOTIFICATIONS_FILE):
        (state / name).unlink(missing_ok=True)
    return removed


def _remove_renamed(  # pragma: only-on posix
    host: Host, state: Path, recorded: Path | None, final: Path, layout: AppLayout
) -> Path | None:
    """Remove *recorded*, the app under an earlier name, when it is safe; it, or None.

    Left alone unless it sits directly in the home's Applications folder, is known not
    to be a link, and reads back *layout*'s bundle id, so the kit never removes what it
    did not install. Left alone too when it is *final* itself, by path or, on a file
    system that ignores case, by being the same folder on disk.
    """
    if recorded is None or recorded == final:
        return None
    if recorded.parent != host.home / APPLICATIONS_DIRNAME:
        return None
    if is_link_or_unreadable(recorded):
        return None
    if bundle_id(recorded) != layout.bundle_id or _same_folder(recorded, final):
        return None
    _remove_bundle(host, state, recorded)
    print(f"removed {recorded}, the app under its earlier name", file=host.out)
    return recorded


def _same_folder(first: Path, second: Path) -> bool:  # pragma: only-on posix
    """Whether *first* and *second* are one folder on disk (a change of case alone)."""
    try:
        return os.path.samestat(os.lstat(first), os.lstat(second))
    except OSError:
        return False


def _remove_bundle(
    host: Host, state: Path, final: Path
) -> None:  # pragma: only-on posix
    """Unregister *final*, move it aside into the state folder in one step, delete it.

    Moved first, so a failed delete never leaves half a bundle in Applications; what is
    left aside, the next install's sweep removes. When Applications and the state folder
    sit on different volumes (``EXDEV``), falls back to removing *final* directly.
    """
    app_location.unregister(host, final)
    aside = state / f".old-{host.pid}-{final.name}"
    try:  # pragma: only-on posix
        make_private(state)
        os.rename(final, aside)
    except OSError as error:
        if error.errno == errno.EXDEV:
            try:
                shutil.rmtree(final)
            except OSError as rm_error:
                raise BuildFailed(
                    f"could not remove {final} ({type(rm_error).__name__})"
                ) from None
            return
        raise BuildFailed(
            f"could not remove {final} ({type(error).__name__})"
        ) from None
    try:
        shutil.rmtree(aside)
    except OSError as error:
        print(
            f"WARNING: removed {final}, but could not delete it from {aside} "
            f"({type(error).__name__}); the next install does",
            file=host.err,
        )


def run_install(  # pragma: only-on posix
    manifest: Manifest,
    entry: Path,
    python_values: Sequence[str],
    signing_config: Path,
    host: Host,
    *,
    path_env: str | None,
) -> int:
    """``--mode install-app``: install, then print the path and the notification hint.

    *path_env* is the installing shell's ``PATH``, recorded for the app's jobs.
    """
    try:
        pythons = parse_pythons(python_values, sys.executable)
        final = install_app(
            manifest, entry, pythons, signing_config, host, path_env=path_env
        )
    except Refused as error:
        print(f"could not install the app: {error}", file=host.err)
        return EXIT_REFUSED
    except BuildFailed as error:
        print(f"could not install the app: {error}", file=host.err)
        return EXIT_FAILED
    print(f"installed {final}", file=host.out)
    print(NOTIFICATION_HINT, file=host.out)
    return EXIT_DONE


def run_uninstall(manifest: Manifest, host: Host) -> int:  # pragma: only-on posix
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
