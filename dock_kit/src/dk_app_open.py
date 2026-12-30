"""Bring the installed Dock app forward on a job the Quick Action has just queued.

The Quick Action queues every item itself, then, with the app installed, runs
``/usr/bin/open <scheme>://show/<job id>`` for the first job it queued, which launches
the app or brings it forward on that run, and then drains as it always has. Every item
is queued before the app is asked, so none is lost when the app is not there or cannot
take the URL, and the run never depends on it.

The app counts as installed only when ``app.json`` records an absolute ``.app`` folder
(not a link) whose Info.plist names the manifest's own bundle id,
``local.dockkit.<name>``, and the manifest's own scheme: a stale record, or another
app moved into its place, opens nothing. No URL carries a path: only the scheme and a
job id the spool made, each checked (`dk_handoff.show_url`). ``open`` runs as an argv
list, never through a shell, and without ``-g``, so the app comes forward. It runs
through the notification's runner seam (``dk_notify.Runner``), whose real form kills
the process tree at ``dk_notify.TIMEOUT_S`` seconds. A failure is logged to stderr and
answered as False; it never raises, so the drain goes on.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path``. Imports no signed_app module, so the Quick Action's path stays
free of it. Reads only the state folder it is handed and the bundle ``app.json`` names;
writes nothing.
"""

from __future__ import annotations

import os
import plistlib
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TextIO
from xml.parsers.expat import ExpatError

import atomic_write

import dk_handoff
import dk_notify
import dk_spool
from dk_app_layout import NoAppSection, layout_for, scheme_for
from dk_manifest import Manifest

#: The largest Info.plist read when checking whose bundle is at the app's path.
MAX_INFO_PLIST_BYTES: Final = 1024 * 1024
#: Win32 file attribute bit marking a reparse point (symlink / NTFS junction).
_REPARSE_ATTRIBUTE: Final = 0x0400
#: Characters disallowed in Windows executable filenames.
_UNSAFE_EXE_CHARS: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
#: Injectable detached Windows app launcher seam: (argv) -> True if launched.
WinLauncher = Callable[[Sequence[str]], bool]


def bundle_id(bundle: Path) -> str | None:
    """The bundle id in *bundle*'s Info.plist, or None when it has none to read."""
    try:
        if not stat.S_ISDIR((bundle / "Contents").lstat().st_mode):
            return None
        raw = atomic_write.read_bytes_nofollow(
            bundle / "Contents" / "Info.plist", max_bytes=MAX_INFO_PLIST_BYTES
        ).data
        info = plistlib.loads(raw)
    # OSError: absent, a link or over the cap; ValueError (plistlib's own error among
    # them) and ExpatError: not a property list.
    except (OSError, ValueError, ExpatError):
        return None
    found = info.get("CFBundleIdentifier") if isinstance(info, dict) else None
    return found if isinstance(found, str) else None


def installed_scheme(manifest: Manifest, state: Path) -> str | None:
    """The scheme to show a job through, or None when the kit's app is not installed.

    ``app.json`` must record the manifest's own scheme and an absolute ``.app`` folder,
    not a link, whose Info.plist names the manifest's bundle id.
    """
    try:
        expected_id = layout_for(manifest).bundle_id
    except NoAppSection:
        return None
    scheme = scheme_for(manifest)
    if dk_handoff.recorded_scheme(state) != scheme:
        return None
    bundle = dk_handoff.recorded_bundle(state)
    if bundle is None or is_link_or_unreadable(bundle):
        return None
    if not dk_handoff.is_bundle_folder(str(bundle)):
        return None
    return scheme if bundle_id(bundle) == expected_id else None


def is_link_or_unreadable(bundle: Path) -> bool:
    """Whether *bundle* is a link, or a path whose link check cannot be answered.

    Python 3.12's ``Path.is_symlink`` raises, where newer versions answer False, for an
    overlong part (ENAMETOOLONG) or a folder above it this process may not search
    (EACCES); a NUL in the path is a ValueError on some versions. Either counts as a
    link, so every caller treats an unanswered check as unsafe: here "not installed",
    never an exception that would stop the drain; in the app installer, refused or
    left alone, never followed.
    """
    try:
        return bundle.is_symlink()
    except (OSError, ValueError):
        return True


def win32_exe_name(manifest: Manifest) -> str | None:
    """Sanitized Windows executable filename for *manifest*, or None without an ``app``."""
    if manifest.app is None:
        return None
    cleaned = _UNSAFE_EXE_CHARS.sub("", manifest.app.display_name).strip(" .")
    stem = cleaned or manifest.name
    return f"{stem}.exe"


def _is_non_reparse_entry(path: Path, *, want_dir: bool) -> bool:
    """Whether *path* exists as a regular file (or dir) and is not a symlink or reparse point."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & _REPARSE_ATTRIBUTE:
        return False
    return stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)


def win32_app_paths(manifest: Manifest, state: Path) -> tuple[Path, Path, Path] | None:
    """Resolve and verify ``(exe_path, page_app_json, web_root)`` under *state*, else None."""
    exe_name = win32_exe_name(manifest)
    if exe_name is None:
        return None
    bin_dir = state / "bin"
    app_dir = state / "app"
    exe_path = bin_dir / exe_name
    page_app_json = app_dir / "page-app.json"
    web_root = app_dir / "web"
    if not (
        _is_non_reparse_entry(state, want_dir=True)
        and _is_non_reparse_entry(bin_dir, want_dir=True)
        and _is_non_reparse_entry(app_dir, want_dir=True)
        and _is_non_reparse_entry(exe_path, want_dir=False)
        and _is_non_reparse_entry(page_app_json, want_dir=False)
        and _is_non_reparse_entry(web_root, want_dir=True)
    ):
        return None
    return exe_path, page_app_json, web_root


def win32_show_argv(
    exe_path: Path, page_app_json: Path, web_root: Path, job_id: str | None = None
) -> list[str]:
    """Build the Windows PageApp argv, with optional ``--focus-job <job_id>``."""
    argv = [str(exe_path), "--page-app", str(page_app_json), str(web_root)]
    if job_id is not None:
        if dk_spool.JOB_ID_PATTERN.match(job_id) is None:
            raise ValueError(f"not a job id: {job_id!r}")
        argv.extend(["--focus-job", job_id])
    return argv


def _spawn_win32_detached(
    argv: Sequence[str],
) -> subprocess.Popen[bytes]:  # pragma: no cover - real detached process launch
    """Start the Windows Dock app detached from this console; return its Popen handle."""
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(
        list(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags if sys.platform == "win32" else 0,
    )


def _launch_win32_detached(
    argv: Sequence[str],
) -> bool:  # pragma: no cover - real detached process launch
    """Launch *argv* detached; True when the process started (or exited 0 cleanly)."""
    proc = _spawn_win32_detached(argv)
    code = proc.poll()
    return code is None or code == 0


def _show_in_win32_app(
    manifest: Manifest,
    state: Path,
    job_id: str | None,
    run: dk_notify.Runner,
    win_launch: WinLauncher | None,
) -> bool:
    """Resolve and launch the installed Windows PageApp detached; False on any failure."""
    paths = win32_app_paths(manifest, state)
    if paths is None:
        return False
    exe_path, page_app_json, web_root = paths
    label = "" if job_id is None else job_id
    try:
        argv = win32_show_argv(exe_path, page_app_json, web_root, job_id)
        if win_launch is not None:
            launched = win_launch(argv)
        elif run is dk_notify.real_run:  # pragma: no cover - real detached launch seam
            launched = _launch_win32_detached(argv)
        else:
            launched = run(argv) == 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        _log_failure(label, str(error))
        return False
    if not launched:
        _log_failure(label, "launch failed")
        return False
    return True


def show_argv(url: str) -> list[str]:
    """The argv that opens *url* in its app, brought forward (no ``-g``)."""
    return [dk_handoff.OPEN, url]


def show_in_app(
    manifest: Manifest,
    state: Path,
    job_id: str | None,
    run: dk_notify.Runner,
    *,
    win_launch: WinLauncher | None = None,
) -> bool:
    """Open the installed app on *job_id*; whether the launch succeeded.

    Without the app it does nothing and says nothing. A bad job id, a launcher that
    cannot run, and one failing are each logged to stderr. Never raises.
    """
    if dk_spool.is_win32():
        return _show_in_win32_app(manifest, state, job_id, run, win_launch)
    if job_id is None:
        return False
    scheme = installed_scheme(manifest, state)
    if scheme is None:
        return False
    try:
        code = run(show_argv(dk_handoff.show_url(scheme, job_id)))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        # A job id the spool would never make, a missing program, an argv the OS
        # refuses, or a timeout: the item is queued already, so the drain goes on.
        _log_failure(job_id, str(error))
        return False
    if code != 0:
        _log_failure(job_id, f"open exited {code}")
        return False
    return True


def _log_failure(job_id: str, reason: str) -> None:
    """Say on stderr that the app could not be opened on *job_id*, and why."""
    print(f"could not open the app on {job_id!r}: {reason}", file=sys.stderr)


def status_darwin_app(
    manifest: Manifest,
    state: Path,
    *,
    as_json: bool = False,
    out: TextIO | None = None,
) -> int:
    """Check ``app.json`` and the macOS bundle, printing a `StatusReport` (0/1/2)."""
    utilities_dir = Path(__file__).resolve().parents[2]
    sr_dir = utilities_dir / "status_report"
    if (sr_dir / "status_report.py").is_file() and str(
        sr_dir
    ) not in sys.path:  # pragma: no cover - already on sys.path in test harness
        sys.path.insert(0, str(sr_dir))
    import status_report

    layout = layout_for(manifest)
    expected_scheme = scheme_for(manifest)
    recorded_scheme = dk_handoff.recorded_scheme(state)
    bundle = dk_handoff.recorded_bundle(state)
    rows: list[status_report.Row] = []
    reasons: list[status_report.Reason] = []
    if recorded_scheme == expected_scheme and bundle is not None:
        rows.append((dk_handoff.APP_FILE, "present"))
    else:
        rows.append((dk_handoff.APP_FILE, "missing"))
        reasons.append(
            status_report.Reason(
                status_report.NEEDS_ATTENTION,
                f"{dk_handoff.APP_FILE} is missing or does not match {expected_scheme}",
            )
        )
    if (
        bundle is not None
        and not is_link_or_unreadable(bundle)
        and dk_handoff.is_bundle_folder(str(bundle))
        and bundle_id(bundle) == layout.bundle_id
    ):
        rows.append(("app", "present"))
    else:
        rows.append(("app", "missing"))
        reasons.append(
            status_report.Reason(
                status_report.NEEDS_ATTENTION,
                f"Dock app bundle for {layout.bundle_id} is missing or invalid",
            )
        )
    report = status_report.StatusReport(
        layout.display_name, tuple(rows), tuple(reasons)
    )
    stream = sys.stdout if out is None else out
    if as_json:
        print(status_report.report_json(report), file=stream)
    else:
        print("\n".join(status_report.format_lines(report)), file=stream)
    return int(report.exit_code)
