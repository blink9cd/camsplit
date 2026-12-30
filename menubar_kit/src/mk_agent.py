"""`install_app`, `switch_on` and `uninstall_app`: a tray's login agent, settings and bundle.

`install_app` refuses an entry script in a linked git worktree: such a checkout is often
removed once its work is done, and an agent should run from the repository's main
checkout, which stays. It falls back to ad-hoc signing (`-`) with a warning when the
signing setting is absent, and refuses a malformed or in-checkout setting and a link in
the settings file's place, before anything is built.

It then removes the work folders an install no longer running left, and builds, signs
and verifies the bundle in a staging folder inside the data folder, so a failed build
leaves the running app, and its settings, untouched. Only then does it touch the running
app: the agent's plist is written first, so a failure from here on still leaves a plist
to retry from; an agent launchd answers about unexpectedly is refused before anything is
replaced; a loaded agent is stopped with its plist kept; the bundle is swapped in (the
new and the old exchanged in one atomic step); the staging folder, now holding the old
one, is deleted, a failure to delete it being a warning since the new app is in place;
and only then is the settings document written, mode 0600 and atomically. The agent is
then loaded through `launchd_agent`, which polls `launchctl print` for absent before the
bootstrap and for loaded after it. An app whose bundle folder was renamed names its
earlier names in `AppInstall.retired_bundles`, and each is removed then, when it is
provably this app's (`mk_retire`). A failure after the old agent was stopped says so,
with the app's own note (`AppInstall.stopped_note`).

Last, it polls `launchctl print` until the app's process is running, waiting
`RUNNING_WAITS_S` in turn (the last repeating) inside `RUNNING_DEADLINE_S`; an app never
seen running is exit 1, "loaded; not confirmed running", naming its last exit when the
print gives one, and its error log. The same print's launch constraint is read back: one
keyed on the executable's cdhash, as an ad-hoc signature leaves it, would not admit the
next rebuild's app, so it is one warning line naming the cure, a team identity.

The app supplies what is its own through `AppInstall`: the settings document's bytes,
or `settings_for`, which makes them from the designated requirement of the bundle just
built and signed (read with ``codesign -d -r-`` in the staging folder before anything
running is touched, so a codesign that cannot give it fails install with the old app in
place; an app records it to verify its installed app against later); the environment
its agent carries beside PATH; its stopped note; and its bundle's options
(`mk_bundle.BundleOptions`), which the staged build uses. The agent runs the app at load
and at every login as an Interactive process, and restarts it only after a crash or a
failed exit, behind launchd's 10 s throttle: Quit exits 0, so the app stays quit until
the next login.

`uninstall_app` unloads the agent and removes its plist; the app and its settings stay.
`switch_on` switches the agent on and, when the agent was loaded but the app is not
running (it switched itself off and quit), kickstarts it and confirms it running.

The linked-worktree check, the swap and the private folders are signed_app's
(`app_install`); this module holds the order of steps.

Entry point assumptions: imported by the kit's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`, as `menubar_kit.py` arranges.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import app_bundle
import app_location
import atomic_write
import launchd_agent
import mk_bundle
import mk_retire
import mk_status
from app_host import Host
from app_install import make_private, refuse_linked_worktree, swap_in, sweep_stale_work
from mk_bundle import BuildFailed, Refused
from mk_layout import Layout, Paths

__all__ = [
    "PATH_VALUE",
    "RUNNING_DEADLINE_S",
    "RUNNING_WAITS_S",
    "SETTINGS_MODE",
    "AppInstall",
    "agent_plist",
    "build_agent_path",
    "confirm_running",
    "install_app",
    "switch_on",
    "uninstall_app",
]

#: The agent's default PATH: Homebrew (Apple Silicon, then Intel) ahead of the system
#: directories, since launchd's own environment is minimal.
PATH_VALUE: Final = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
#: The settings file's mode: the user's alone, since it names paths under the home.
SETTINGS_MODE: Final = 0o600
#: A LaunchAgent plist's mode, as `launchd_agent` writes one.
PLIST_MODE: Final = 0o644
#: How long install waits for the loaded app's process to be running: one whole slow
#: launchctl call, and time to read again after it.
RUNNING_DEADLINE_S: Final = launchd_agent.LAUNCHCTL_TIMEOUT_S + 10.0
#: The waits between reads of launchctl print; the last repeats until the deadline.
RUNNING_WAITS_S: Final = (0.25, 0.5, 1.0, 2.0)
#: The warning for a launch constraint keyed on the executable's cdhash.
CDHASH_WARNING: Final = (
    "WARNING: launchd keys this agent's launch constraint on the app's cdhash, as an "
    "ad-hoc signature leaves it, so the next rebuild's app may not launch; set a team "
    "signing identity and run install again"
)


@dataclass(frozen=True, kw_only=True)
class AppInstall:
    """What an app supplies to install: its settings, environment, note and bundle options.

    The settings are `settings`, or, with `settings_for`, made from the designated
    requirement of the bundle install has just built and signed; exactly one is given.
    """

    #: The app's settings document, written to the layout's settings file, mode 0600.
    settings: bytes = b""
    #: The variables the agent carries beside PATH.
    environment: Mapping[str, str]
    #: The line added to an error after the old app was stopped, e.g. "Example.app is
    #: stopped until the next login or a re-run of install".
    stopped_note: str
    #: Makes the settings document from the staged bundle's designated requirement, so
    #: the app can record its signer and later verify the installed app against it.
    settings_for: Callable[[str], bytes] | None = None
    #: How the app's bundle differs from the plain one.
    bundle: mk_bundle.BundleOptions = mk_bundle.DEFAULT_OPTIONS
    #: Earlier names of this app's bundle folder (its `app_name` before a rename), each
    #: removed after the new bundle is loaded when it is provably this app's (`mk_retire`).
    retired_bundles: tuple[str, ...] = ()
    #: Extra POSIX-absolute directories prepended ahead of `PATH_VALUE` in the agent's PATH.
    extra_path: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse both settings sources or neither, bad retired names, or bad extra_path."""
        if (self.settings_for is None) == (not self.settings):
            raise ValueError("an install takes settings or settings_for: exactly one")
        mk_retire.check_retired_names(self.retired_bundles)
        build_agent_path(self.extra_path)


#: Forbidden PATH chars: C0/C1 controls, DEL, bidi, surrogates, and noncharacters.
_FORBIDDEN_PATH_CHARS: Final = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    "\ud800-\udfff\ufffe\uffff]"
)


def build_agent_path(extra_path: Sequence[str] = ()) -> str:
    """Prepend validated POSIX-absolute `extra_path` entries ahead of `PATH_VALUE`."""
    if isinstance(extra_path, (str, bytes)):
        raise ValueError("extra_path must be a sequence of directories, not str/bytes")
    entries: list[str] = []
    for entry in extra_path:
        if (
            not entry
            or ":" in entry
            or _FORBIDDEN_PATH_CHARS.search(entry) is not None
            or not PurePosixPath(entry).is_absolute()
        ):
            raise ValueError(
                f"extra_path entry must be an absolute POSIX directory without ':': {entry!r}"
            )
        if entry not in entries:
            entries.append(entry)
    for default_entry in PATH_VALUE.split(":"):
        if default_entry not in entries:
            entries.append(default_entry)
    return ":".join(entries)


def agent_plist(
    layout: Layout,
    paths: Paths,
    environment: Mapping[str, str],
    *,
    extra_path: Sequence[str] = (),
) -> bytes:
    """The agent's plist: the installed app at load, restarted only after a failure.

    The agent names the installed app, so Login Items lists it under the app's own row.
    """
    executable = mk_bundle.bundle_executable(paths.app_bundle, layout)
    return launchd_agent.build_keepalive_plist(
        label=layout.launchd_label,
        program_arguments=[str(executable)],
        working_directory=str(paths.data_dir),
        log_paths=(str(paths.out_log), str(paths.err_log)),
        path_value=build_agent_path(extra_path),
        keep_alive=launchd_agent.RESTART_AFTER_FAILURE,
        process_type=launchd_agent.PROCESS_TYPE_INTERACTIVE,
        environment=environment,
        apps=(layout.bundle_id,),
    )


def _refuse_linked_settings(paths: Paths) -> None:  # pragma: only-on posix
    """Refuse a link in the settings file's place, before anything is built or stopped.

    The atomic write would replace the link rather than follow it, but a planted link is
    a sign someone else arranged the folder, and status refuses to read through one too.
    """
    try:
        info = os.lstat(paths.settings_file)
    # No entry, or a folder above it that is a file: no link is there, and the later
    # steps report a folder they cannot make as their own failure.
    except (FileNotFoundError, NotADirectoryError):
        return
    if stat.S_ISLNK(info.st_mode):
        raise Refused(
            f"the settings file {paths.settings_file} is a link; remove it and run "
            "install again"
        )


def _stage_bundle(
    host: Host,
    layout: Layout,
    package: Path,
    paths: Paths,
    identity: str,
    options: mk_bundle.BundleOptions,
) -> Path:  # pragma: only-on posix
    """Build, sign and verify a new bundle in a fresh staging folder."""
    staging = paths.data_dir / f".staging-{host.pid}"
    if os.path.lexists(staging):
        st = staging.lstat()
        if atomic_write.is_link_like(st.st_mode, getattr(st, "st_file_attributes", 0)):
            raise Refused(f"refusing symlinked staging path {staging}")
        shutil.rmtree(staging)
    make_private(staging)
    try:
        return mk_bundle.build_bundle(
            host, layout, package, staging, identity, options=options
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _settings_for_staged(
    host: Host, staged: Path, spec: AppInstall
) -> bytes:  # pragma: only-on posix
    """The settings document: `spec.settings`, or made from the staged bundle's signer.

    The requirement is read from the signed bundle before anything running is touched,
    so a codesign that cannot give it fails install with the old app still in place.
    """
    if spec.settings_for is None:
        return spec.settings
    return spec.settings_for(app_bundle.designated_requirement(host, staged))


def _swap(host: Host, paths: Paths, staged: Path) -> None:  # pragma: only-on posix
    """Swap the staged bundle in, in one step, then remove the staging folder.

    After an upgrade the staging folder holds the old bundle, so removing it removes
    that too; a failure to remove it is a warning, since the new app is in place.
    """
    try:
        swap_in(staged, paths.app_bundle)
    except OSError as error:
        raise BuildFailed(
            f"could not swap the new app into {paths.app_bundle} "
            f"({type(error).__name__})"
        ) from None
    app_location.register(host, paths.app_bundle)
    try:
        shutil.rmtree(staged.parent)
    except OSError as error:
        print(
            f"WARNING: the new app is in place, but could not remove the old app in "
            f"the staging folder {staged.parent} ({type(error).__name__}); remove it "
            "by hand",
            file=host.err,
        )


def _stop_old_agent(host: Host, layout: Layout) -> bool:  # pragma: only-on posix
    """Stop a loaded agent, keeping its plist; refuse an agent launchd answers oddly about.

    Returns whether an agent was stopped. An unexpected answer is refused here, before
    the swap, because the swap deletes the old app and nothing after it can undo that.
    """
    label = layout.launchd_label
    state = launchd_agent.agent_state(host.launchctl, label)
    if state is launchd_agent.AgentState.UNKNOWN:
        raise launchd_agent.LaunchdError(
            f"{label}: launchctl gave an unexpected answer, so the running app was "
            "left untouched"
        )
    if state is not launchd_agent.AgentState.LOADED:
        return False
    launchd_agent.stop_agent(host.launchctl, label=label)
    return True


def _noted(
    message: str, stopped: bool, spec: AppInstall
) -> str:  # pragma: only-on posix
    """`message`, with the app's stopped note when an old agent was stopped before it."""
    return f"{message}; {spec.stopped_note}" if stopped else message


def _replace_agent(
    host: Host,
    layout: Layout,
    paths: Paths,
    staged: Path,
    spec: AppInstall,
    settings: bytes,
) -> None:  # pragma: only-on posix
    """Write the plist, stop the old agent, swap, write the settings, and load the agent.

    The settings are written only once the new app is in place, so an old app is never
    left reading settings written for the new one.
    """
    # Made first: a refused folder (a planted symlink) must stop install before the old
    # agent is stopped or its app swapped out. launchd opens the logs but makes no folder.
    make_private(paths.logs_dir)
    # The settings file may sit outside the data folder; its folder must exist before the
    # old agent stops, since the atomic write makes no folder.
    make_private(paths.settings_file.parent)
    plist = agent_plist(layout, paths, spec.environment, extra_path=spec.extra_path)
    paths.launch_agents_dir.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(paths.launch_agent_plist, plist, mode=PLIST_MODE)
    stopped = _stop_old_agent(host, layout)
    try:
        _swap(host, paths, staged)
        atomic_write.replace_bytes(paths.settings_file, settings, mode=SETTINGS_MODE)
        launchd_agent.install_agent(
            host.launchctl,
            label=layout.launchd_label,
            plist_path=paths.launch_agent_plist,
            plist=plist,
        )
    except BuildFailed as error:
        raise BuildFailed(_noted(str(error), stopped, spec)) from None
    except OSError as error:
        message = f"install failed: {type(error).__name__}: {error}"
        raise BuildFailed(_noted(message, stopped, spec)) from None
    except launchd_agent.LaunchdError as error:
        raise launchd_agent.LaunchdError(_noted(str(error), stopped, spec)) from error


def _install_bundle(
    host: Host,
    layout: Layout,
    package: Path,
    identity: str,
    spec: AppInstall,
) -> None:  # pragma: only-on posix
    """Stage the new bundle and put it in place under a loaded agent.

    A file-system failure anywhere here (a folder that cannot be made, a plist that cannot
    be written) is BuildFailed, one line naming its type, never a traceback.
    """
    paths = layout.paths(host.home)
    try:
        make_private(paths.data_dir)
        sweep_stale_work(paths.data_dir, host.pid, host.err)
        app_location.require_app_folder(paths.app_dir, paths.data_dir, host.uid)
        staged = _stage_bundle(host, layout, package, paths, identity, spec.bundle)
        try:
            settings = _settings_for_staged(host, staged, spec)
            _replace_agent(host, layout, paths, staged, spec, settings)
        finally:
            # Gone already once the swap succeeds; left when a step before it failed
            # (launchd, the swap itself) or its removal after the swap did.
            shutil.rmtree(staged.parent, ignore_errors=True)
    except OSError as error:
        raise BuildFailed(f"install failed: {type(error).__name__}: {error}") from None


def _read_print(host: Host, label: str) -> str:
    """One launchctl print of the agent; empty unless loaded."""
    return launchd_agent.print_service(host.launchctl, label).stdout


def confirm_running(host: Host, label: str) -> str:
    """Poll until the agent's process is running, or the deadline; return the last print.

    The waits escalate through `RUNNING_WAITS_S`, never one fixed sleep, so a fast start
    is seen at once and a slow one still inside `RUNNING_DEADLINE_S`.
    """
    deadline = host.clock() + RUNNING_DEADLINE_S
    attempt = 0
    while launchd_agent.print_fields(text := _read_print(host, label)).state != (
        mk_status.RUNNING
    ):
        remaining = deadline - host.clock()
        if remaining <= 0:
            return text
        wait = RUNNING_WAITS_S[min(attempt, len(RUNNING_WAITS_S) - 1)]
        host.sleep(min(wait, remaining))
        attempt += 1
    return text


def switch_on(host: Host, label: str, plist_path: Path) -> None:
    """Switch the agent on, and start the app when the agent was loaded but stopped.

    The app switches itself off with its agent left loaded, then exits 0, so
    `enable_agent` finds it loaded and skips its bootstrap, and nothing would start the
    app until the next login. An agent that was not loaded is left to the bootstrap,
    which starts the app at load. Raises LaunchdError when the switch fails, or when a
    started app is not confirmed running.
    """
    was_loaded = launchd_agent.agent_state(host.launchctl, label)
    launchd_agent.enable_agent(host.launchctl, label=label, plist_path=plist_path)
    if was_loaded is launchd_agent.AgentState.LOADED:
        _start_if_stopped(host, label)


def _start_if_stopped(host: Host, label: str) -> None:
    """Kickstart a loaded app that is not running, then confirm it runs, as install does."""
    if launchd_agent.print_fields(_read_print(host, label)).state == mk_status.RUNNING:
        return
    argv = launchd_agent.kickstart_argv(host.launchctl.uid, label)
    # The kickstart's exit, or its timeout, is not the check: the running read below is.
    with contextlib.suppress(subprocess.TimeoutExpired):
        host.launchctl.run(argv, launchd_agent.LAUNCHCTL_TIMEOUT_S)
    text = confirm_running(host, label)
    if launchd_agent.print_fields(text).state != mk_status.RUNNING:
        raise launchd_agent.LaunchdError(
            f"{label}: switched on, but the app was not confirmed running within "
            f"{RUNNING_DEADLINE_S:g} s"
        )


def _report_unconfirmed(
    host: Host, layout: Layout, text: str
) -> int:  # pragma: only-on posix
    """Print the one ERROR line for a loaded app never seen running; return exit 1."""
    fields = launchd_agent.print_fields(text)
    _, problem = mk_status.process_judgment(fields)
    detail = f" ({problem})" if problem is not None else ""
    print(
        f"ERROR: {layout.launchd_label} loaded; not confirmed running within "
        f"{RUNNING_DEADLINE_S:g} s{detail}; read {layout.paths(host.home).err_log}",
        file=host.err,
    )
    return 1


def install_app(
    host: Host,
    layout: Layout,
    package: Path,
    spec: AppInstall,
    *,
    identity: str | None = None,
) -> int:  # pragma: only-on posix
    """Install the app built from `package`, its settings and its agent; 0 once it runs."""
    refuse_linked_worktree(host)
    chosen = identity if identity is not None else mk_bundle.read_identity(host, layout)
    paths = layout.paths(host.home)
    _refuse_linked_settings(paths)
    _install_bundle(host, layout, package, chosen, spec)
    # Retired only after the new bundle is swapped in and its agent loaded, so a build,
    # swap, or load that fails leaves the earlier app in place; this runs before the
    # running confirmation, so an app that then never runs has already lost it.
    mk_retire.retire_bundles(host, layout, spec.retired_bundles)
    text = confirm_running(host, layout.launchd_label)
    if launchd_agent.print_fields(text).state != mk_status.RUNNING:
        return _report_unconfirmed(host, layout, text)
    if launchd_agent.lwcr_key(text) is launchd_agent.LwcrKey.CDHASH:
        print(CDHASH_WARNING, file=host.err)
    if paths.legacy_bundle != paths.app_bundle:
        result = app_location.retire_legacy(
            host,
            paths.legacy_bundle,
            layout.bundle_id,
            app_location.agent_plists(paths.launch_agents_dir),
        )
        app_location.report_retirement(host, paths.legacy_bundle, result)
    print(
        f"installed {paths.app_bundle} and loaded it under launchd: it runs now and at "
        "each login. Quit keeps it closed until the next login.",
        file=host.out,
    )
    return 0


def uninstall_app(host: Host, layout: Layout) -> None:
    """Unload the agent and remove its plist; keep the app and its settings."""
    paths = layout.paths(host.home)
    launchd_agent.uninstall_agent(
        host.launchctl, label=layout.launchd_label, plist_path=paths.launch_agent_plist
    )
    print(
        f"uninstalled the agent; kept the app in {paths.app_dir} and its settings in "
        f"{paths.data_dir}",
        file=host.out,
    )
