"""Retire a tray's earlier bundle folder, once its new bundle is installed and loaded.

A tray whose layout once named its app without ``.app`` (for example, ``ExampleTray``) installed a
folder Finder and LaunchServices do not take for an app. Renaming `app_name` gives the
next install a new folder, and leaves the old one beside it. `retire_bundles` removes
each earlier folder an app names, but only when it is provably this app's: a real
folder, not a link, holding a readable ``Contents/Info.plist`` whose
``CFBundleIdentifier`` is the layout's own `bundle_id`, and not the live bundle itself
under another spelling (a volume that ignores case resolves one to it). Anything else is
kept, with one ``WARNING:`` line saying why, and so is a folder the file system will not
let go: install has already succeeded, so a leftover is never a failure.

Entry point assumptions: imported by `mk_agent`, with the kit's ``src/`` on `sys.path`.
"""

from __future__ import annotations

import os
import plistlib
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import atomic_write
from app_host import Host
from mk_layout import Layout

#: The most an Info.plist may weigh before it is refused unread; a tray's is about 1 KiB.
MAX_PLIST_BYTES: Final = 1024 * 1024
#: The names that would step out of, or stay at, the data folder.
_DOT_PARTS: Final = frozenset({"", ".", ".."})


def check_retired_names(names: Sequence[str]) -> None:
    """Refuse a retired name that is not one plain file name inside the data folder."""
    for name in names:
        if name in _DOT_PARTS or "/" in name:
            raise ValueError(
                f"a retired bundle name must be one plain file name: {name!r}"
            )


def _parse_plist(data: bytes) -> object | None:
    """The property list `data` holds; None when plistlib cannot read it."""
    try:
        return plistlib.loads(data)
    except Exception:  # plistlib's XML path raises undocumented types: see below
        # plistlib's XML reader lets the parser's own errors through (an ExpatError for a
        # torn document, an AttributeError for a malformed date), not only the documented
        # InvalidFileException, and a torn earlier bundle must be kept with a warning,
        # never raise after the new app is loaded.
        return None


# fuzz-target
def _identifier(bundle: Path) -> str | None:
    """The bundle's CFBundleIdentifier, or why it has none.

    None when the Info.plist is missing, too large, or unreadable; "" when it is a
    readable property list that is not a dictionary or holds no text identifier.
    """
    contents = bundle / "Contents"
    plist = contents / "Info.plist"
    try:
        cinfo = contents.lstat()
        if atomic_write.is_link_like(
            cinfo.st_mode, getattr(cinfo, "st_file_attributes", 0)
        ):
            return None
        data = atomic_write.read_bytes_nofollow(plist, max_bytes=MAX_PLIST_BYTES).data
    except OSError:
        return None
    document = _parse_plist(data)
    if document is None:
        return None
    if not isinstance(document, dict):
        return ""
    found = document.get("CFBundleIdentifier")
    return found if isinstance(found, str) else ""


def _is_live(bundle: Path, live: Path) -> bool:
    """Whether `bundle` is the installed app's own folder, however its name is spelled.

    A volume that ignores case resolves a name differing from the live one only in case
    to the live folder, which a string compare of the names cannot see.
    """
    try:
        return os.path.samefile(bundle, live)
    except OSError:
        # No live folder to be: nothing at `live`, or it cannot be looked at.
        return False


def _why_kept(bundle: Path, bundle_id: str, live: Path) -> str | None:
    """Why `bundle` must stay; None when it is provably this app's earlier bundle."""
    if bundle.is_symlink():
        return "it is a link"
    if not bundle.is_dir():
        return "it is not a folder"
    if _is_live(bundle, live):
        return "it is the installed app's own folder"
    found = _identifier(bundle)
    if found is None:
        return "it holds no readable Info.plist"
    if found != bundle_id:
        return f"its Info.plist names another app's identifier, not {bundle_id}"
    return None


def _retire_one(host: Host, bundle: Path, bundle_id: str, live: Path) -> None:
    """Remove `bundle` when it is this app's earlier one, else warn; so does a failure."""
    reason = _why_kept(bundle, bundle_id, live)
    if reason is not None:
        print(f"WARNING: kept {bundle}: {reason}", file=host.err)
        return
    try:
        shutil.rmtree(bundle)
    except OSError as error:
        print(
            f"WARNING: kept {bundle}: could not remove it ({type(error).__name__}); "
            "remove it by hand",
            file=host.err,
        )
        return
    print(f"removed the earlier app {bundle}", file=host.out)


def retire_bundles(host: Host, layout: Layout, names: Sequence[str]) -> None:
    """Remove each earlier bundle folder `names` gives that is provably this app's."""
    paths = layout.paths(host.home)
    for name in names:
        if name == layout.app_name:
            continue
        bundle = paths.data_dir / name
        if bundle.exists() or bundle.is_symlink():
            _retire_one(host, bundle, layout.bundle_id, paths.app_bundle)
