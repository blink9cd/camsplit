"""The installed bundle's record, and the safe removal of a page app's bundle.

Install records the bundle it placed in the state folder's ``app.json``
(`write_record`), so a later install under a new ``display_name``, and uninstall, can
reach the app left under the earlier name (`remove_renamed`). Every removal goes through
`remove_bundle`: unregister, move aside in one step, delete. The kit removes only what it
can vouch for: a real folder (never a link) whose Info.plist names the manifest's bundle
id, directly in the home's Applications folder.

Entry point assumptions: imported by ``pak_install``, with signed_app's folder on
``sys.path``; importing signed_app puts its ``src/`` and the libraries it imports
(``atomic_write`` among them, through ``launchd_agent``) there too.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import app_install
import app_location
import atomic_write
from app_bundle import BuildFailed
from app_host import Host

__all__ = [
    "APP_FILE",
    "bundle_id",
    "is_link_or_unreadable",
    "place_bundle",
    "recorded_bundle",
    "remove_bundle",
    "remove_renamed",
    "same_folder",
    "write_record",
]

#: The state folder's record of the installed bundle.
APP_FILE: Final = "app.json"
#: The record's mode: private to the user.
RECORD_MODE: Final = 0o600
#: The largest record and Info.plist read.
_MAX_RECORD_BYTES: Final = 64 * 1024
_MAX_INFO_PLIST_BYTES: Final = 1024 * 1024
#: The folder under the home the app is installed into.
APPLICATIONS_DIRNAME: Final = "Applications"


def is_link_or_unreadable(path: Path) -> bool:
    """Whether *path* is a link, or a path whose link check cannot be answered."""
    try:
        return path.is_symlink()
    except (OSError, ValueError):
        return True


def bundle_id(bundle: Path) -> str | None:
    """The bundle id in *bundle*'s Info.plist, or None when it has none to read."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            bundle / "Contents" / "Info.plist", max_bytes=_MAX_INFO_PLIST_BYTES
        ).data
        info = plistlib.loads(raw)
    # OSError: absent, a link or over the cap; ValueError and ExpatError: not a plist.
    except (OSError, ValueError, ExpatError):
        return None
    found = info.get("CFBundleIdentifier") if isinstance(info, dict) else None
    return found if isinstance(found, str) else None


def write_record(state: Path, final: Path) -> None:
    """Record *final* as the installed bundle, atomically and private."""
    data = (json.dumps({"bundle": str(final)}, ensure_ascii=True) + "\n").encode()
    atomic_write.replace_bytes(state / APP_FILE, data, mode=RECORD_MODE)


def recorded_bundle(state: Path) -> Path | None:
    """The absolute bundle path ``app.json`` records, or None when there is none to read.

    Nothing is checked about what is at the path: `remove_renamed` checks that.
    """
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / APP_FILE, max_bytes=_MAX_RECORD_BYTES
        ).data
        document = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    bundle = document.get("bundle") if isinstance(document, dict) else None
    if not isinstance(bundle, str) or not os.path.isabs(bundle):
        return None
    return Path(bundle)


def same_folder(first: Path, second: Path) -> bool:
    """Whether *first* and *second* are one folder on disk (a change of case alone)."""
    try:
        return os.path.samestat(os.lstat(first), os.lstat(second))
    except OSError:
        return False


def remove_renamed(
    host: Host, state: Path, recorded: Path | None, final: Path, expected_id: str
) -> Path | None:
    """Remove *recorded*, the app under an earlier name, when it is safe; it, or None.

    Left alone unless it sits directly in the home's Applications folder, is known not
    to be a link, and reads back *expected_id*, so the kit never removes what it did not
    install. Left alone too when it is *final* itself, by path or, on a file system that
    ignores case, by being the same folder on disk.
    """
    if recorded is None or recorded == final:
        return None
    if recorded.parent != host.home / APPLICATIONS_DIRNAME:
        return None
    if is_link_or_unreadable(recorded) or bundle_id(recorded) != expected_id:
        return None
    if same_folder(recorded, final):
        return None
    remove_bundle(host, state, recorded)  # pragma: only-on posix
    print(  # pragma: only-on posix
        f"removed {recorded}, the app under its earlier name", file=host.out
    )
    return recorded  # pragma: only-on posix


def remove_bundle(  # pragma: only-on posix
    host: Host, state: Path, final: Path
) -> None:
    """Unregister *final*, move it aside into the state folder in one step, delete it.

    Moved first, so a failed delete never leaves half a bundle in Applications; what is
    left aside, the next install's sweep removes.
    """
    app_location.unregister(host, final)
    aside = state / f".old-{host.pid}-{final.name}"
    try:
        app_install.make_private(state)
        os.rename(final, aside)
    except OSError as error:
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


def place_bundle(  # pragma: only-on posix
    host: Host, staged: Path, final: Path
) -> None:
    """Swap *staged* in as *final* in one step, register it, and clear the staging folder."""
    try:
        app_install.swap_in(staged, final)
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
