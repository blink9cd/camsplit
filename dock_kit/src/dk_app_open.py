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

import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

import atomic_write

import dk_handoff
import dk_notify
from dk_app_layout import NoAppSection, layout_for, scheme_for
from dk_manifest import Manifest

#: The largest Info.plist read when checking whose bundle is at the app's path.
MAX_INFO_PLIST_BYTES: Final = 1024 * 1024


def bundle_id(bundle: Path) -> str | None:
    """The bundle id in *bundle*'s Info.plist, or None when it has none to read."""
    try:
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


def show_argv(url: str) -> list[str]:
    """The argv that opens *url* in its app, brought forward (no ``-g``)."""
    return [dk_handoff.OPEN, url]


def show_in_app(
    manifest: Manifest, state: Path, job_id: str, run: dk_notify.Runner
) -> bool:
    """Open the installed app on *job_id*; whether ``open`` ran and exited 0.

    Without the app it does nothing and says nothing. A bad job id, an ``open`` that
    cannot run, and one exiting non-zero are each logged to stderr. Never raises.
    """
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
