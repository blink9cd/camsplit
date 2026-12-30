"""Hand each finished result to the installed Dock app when it may post notifications.

The app, once installed, can post a notification whose click opens the run, so the
runner hands it each finished job. Two files in the state folder decide whether it may:

- ``app.json``, written by ``install-app``: ``{"bundle": "<absolute .app path>",
  "scheme": "<name>-dock"}``.
- ``app-notifications.json``, written by the app: ``{"allowed": true}`` once macOS lets
  it post notifications, ``false`` when it may not.

The runner hands off only when the app counts as installed by the Quick Action's own
check (`dk_app_open.installed_scheme`: ``app.json`` records the manifest's own scheme and
an absolute ``.app`` folder, no link, whose Info.plist names the manifest's own bundle
id) and ``allowed`` is exactly ``true``; otherwise, and whenever the hand-off fails, it
returns ``NONE`` without posting via ``osascript``, so a refused or missing notification
permission is always respected. Extra keys in either file are ignored.

The hand-off runs ``/usr/bin/open -g <scheme>://finished/<job id>`` as an argv list,
never through a shell; ``-g`` keeps the app in the background. Nothing from the item
goes into the URL: only the scheme, checked against ``SCHEME_PATTERN``, and the job id,
checked against ``dk_spool.JOB_ID_PATTERN``. It runs through the same runner seam as
the notification (``dk_notify.Runner``), whose real form kills the process tree at
``dk_notify.TIMEOUT_S`` seconds.

`show_url` builds the Quick Action's ``<scheme>://show/<job id>`` the same way, which
``dk_app_open`` runs to bring the app forward on a job it has just queued.

Entry point assumptions: imported with this folder and the sibling ``atomic_write`` and
``bounded_run`` libraries on ``sys.path``. Reads only the state folder it is handed and
the bundle path ``app.json`` names; writes nothing.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Final

import atomic_write

# dk_app_open imports this module too. Each refers to the other's names only when called,
# never while importing, so either may be imported first.
import dk_app_open
import dk_history
import dk_notify
import dk_spool
from dk_manifest import Manifest
from dk_spool import JOB_ID_PATTERN

#: The app's install record in the state folder, written by ``install-app``.
APP_FILE: Final = "app.json"
#: The app's notification permission in the state folder, written by the app.
NOTIFICATIONS_FILE: Final = "app-notifications.json"
#: The ending a bundle folder's name must have.
APP_SUFFIX: Final = ".app"
#: The program the hand-off runs.
OPEN: Final = "/usr/bin/open"
#: ``open``'s flag that leaves the app in the background.
BACKGROUND: Final = "-g"
#: The URL host the app reads as a finished job.
FINISHED_HOST: Final = "finished"
#: The URL host the app reads as a job to show: the Quick Action's, once it has queued.
SHOW_HOST: Final = "show"
#: The longest scheme taken: a 64-character tool name and its ``-dock`` suffix, rounded up.
MAX_SCHEME_CHARS: Final = 72
#: A URL scheme with nothing a URL parser could read as anything else: an ASCII letter,
#: then ASCII letters, digits, and hyphens (RFC 3986 allows ``+`` and ``.`` too; the kit's
#: schemes never use them).
SCHEME_PATTERN: Final = re.compile(
    rf"\A[A-Za-z][A-Za-z0-9-]{{0,{MAX_SCHEME_CHARS - 1}}}\Z"
)
#: The largest of the app's two files read; a bigger one is not one of them.
MAX_FILE_BYTES: Final = 64 * 1024
#: What ``announce`` answers: the app was handed the result.
APP: Final = "app"
#: What ``announce`` answers: the app could not take the result or hand-off failed.
NONE: Final = "none"


def url_for(scheme: str, job_id: str) -> str:
    """The hand-off URL ``<scheme>://finished/<job id>``; ValueError for a bad part."""
    return _job_url(scheme, FINISHED_HOST, job_id)


def show_url(scheme: str, job_id: str) -> str:
    """The URL ``<scheme>://show/<job id>`` that opens the app on a queued job.

    ValueError for a bad part, as `url_for`.
    """
    return _job_url(scheme, SHOW_HOST, job_id)


def _job_url(scheme: str, host: str, job_id: str) -> str:
    """``<scheme>://<host>/<job id>``, both parts checked; ValueError for a bad one."""
    if SCHEME_PATTERN.match(scheme) is None:
        raise ValueError(f"not a URL scheme: {scheme!r}")
    if JOB_ID_PATTERN.match(job_id) is None:
        raise ValueError(f"not a job id: {job_id!r}")
    return f"{scheme}://{host}/{job_id}"


def handoff_argv(url: str) -> list[str]:
    """The argv that hands *url* to its app, left in the background."""
    return [OPEN, BACKGROUND, url]


def announce(
    manifest: Manifest,
    state: Path,
    job_id: str,
    run: dk_notify.Runner,
) -> str:
    """Hand *job_id* to *manifest*'s app when it may take it; never falls back to osascript.

    On Windows, checks ``app-notifications.json`` (defaulting to allowed when absent),
    reads the finished job's title and summary from ``history.jsonl``, and posts a WinRT
    toast through ``desktop_notify`` under AUMID ``local.dockkit.<name>``.

    Answers ``APP`` when the app or toast took it, and ``NONE`` otherwise. Never raises.
    """
    if dk_spool.is_win32():
        return _announce_win32(manifest, state, job_id, run)
    url = _handoff_url(manifest, state, job_id)
    if url is not None and _ran(handoff_argv(url), run):
        return APP
    return NONE


def _announce_win32(
    manifest: Manifest, state: Path, job_id: str, run: dk_notify.Runner
) -> str:
    """Post a WinRT toast for finished *job_id* on Windows when notifications are allowed."""
    if JOB_ID_PATTERN.match(job_id) is None or not _allowed_win32(state):
        return NONE
    title, body = _job_toast_text(manifest, state, job_id)
    app_id = f"local.dockkit.{manifest.name}"
    return APP if dk_notify.notify(title, body, run, app_id=app_id) else NONE


def _allowed_win32(state: Path) -> bool:
    """Whether Windows notifications are allowed (defaults to True when file is absent)."""
    path = state / NOTIFICATIONS_FILE
    if not os.path.lexists(path):
        return True
    document = _read_object(path)
    return document is not None and document.get("allowed") is True


def _job_toast_text(manifest: Manifest, state: Path, job_id: str) -> tuple[str, str]:
    """Title and summary for *job_id* from ``history.jsonl``, with graceful fallback."""
    try:
        view = dk_history.read_history(state, limit=50)
    except OSError:
        return manifest.action_title, "Finished"
    for record in reversed(view.records):
        if record.job_id == job_id:
            item_name = PureWindowsPath(record.item).name if record.item else ""
            title = item_name or manifest.action_title
            body = record.summary or "Finished"
            return title, body
    return manifest.action_title, "Finished"


def _handoff_url(manifest: Manifest, state: Path, job_id: str) -> str | None:
    """The URL to hand *job_id* off through, or None when the app may not take it.

    The app counts as installed only by the Quick Action's own check
    (`dk_app_open.installed_scheme`): the manifest's own scheme, and its own bundle id
    in a bundle that is no link. A planted ``app.json`` naming any other scheme, such
    as ``https``, would otherwise send each result to another app and silence the
    runner's own notification.
    """
    scheme = dk_app_open.installed_scheme(manifest, state)
    if scheme is None or not _allowed(state):
        return None
    try:
        return url_for(scheme, job_id)
    except ValueError:
        # A job id the spool would never make: refuse to hand off.
        return None


def recorded_bundle(state: Path) -> Path | None:
    """The absolute bundle path ``app.json`` records, or None when there is none to read.

    Nothing is checked about what is at the path: a caller acting on it checks that.
    """
    document = _read_object(state / APP_FILE)
    bundle = None if document is None else document.get("bundle")
    if not isinstance(bundle, str) or not os.path.isabs(bundle):
        return None
    return Path(bundle)


def recorded_scheme(state: Path) -> str | None:
    """The scheme ``app.json`` records, or None when there is none to read.

    Not checked against `SCHEME_PATTERN`: a caller building a URL from it checks that.
    """
    document = _read_object(state / APP_FILE)
    scheme = None if document is None else document.get("scheme")
    return scheme if isinstance(scheme, str) else None


def is_bundle_folder(bundle: str) -> bool:
    """Whether *bundle* is an absolute path to a ``.app`` folder this process can see."""
    path = Path(bundle)
    try:
        return path.is_absolute() and path.suffix == APP_SUFFIX and path.is_dir()
    # A folder above it this process may not search raises rather than answering False,
    # and a NUL in the path is a ValueError on some versions.
    except (OSError, ValueError):
        return False


def _allowed(state: Path) -> bool:
    """Whether ``app-notifications.json`` says the app may post notifications."""
    document = _read_object(state / NOTIFICATIONS_FILE)
    return document is not None and document.get("allowed") is True


def _read_object(path: Path) -> dict[str, object] | None:
    """The JSON object in the regular file *path*, or None when there is none to read."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_FILE_BYTES).data
        document = json.loads(raw.decode("utf-8"))
    # OSError covers absent, a link, and over the cap; ValueError covers bad JSON and
    # bad UTF-8; RecursionError is nesting past the parser's stack.
    except (OSError, ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def _ran(argv: list[str], run: dk_notify.Runner) -> bool:
    """Whether *argv* ran and exited 0; a failure to run is False, never raised."""
    try:
        return run(argv) == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        # A missing program, an argv the OS refuses, or a timeout: report False.
        return False
