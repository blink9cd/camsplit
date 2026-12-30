"""The page's copy into the bundle: the web root's included entries and the extra files.

Install refuses, before it builds, a link in any included web entry and a ``web_extra``
source that changed since the manifest was loaded; the copy then checks each extra
source once more, just before it is read, so a folder swapped for a link between the
checks and the copy cannot pull a file from elsewhere into the signed bundle.

Entry point assumptions: imported with this folder and signed_app's folder on
``sys.path`` (`pak_install` puts them there); touches only the web root, the extra
sources, and the destination folder it is given.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from app_bundle import BuildFailed, Refused
from pak_manifest import Manifest, ManifestError
from pak_manifest_extra import check_bundle_paths, is_within

__all__ = ["copy_web", "refuse_bad_extras", "refuse_web_links"]


def _raise_walk_error(error: OSError) -> None:
    """Fail-closed ``os.walk`` error handler that re-raises *error*."""
    raise error


def refuse_web_links(manifest: Manifest) -> None:
    """Refused when an included web entry is, or holds, a link: the copy is the root's own.

    Only the entries ``web_include`` names are walked; the rest never ship, so a link
    there (a ``node_modules/.bin`` entry, say) is no concern.
    """
    for name in manifest.web_include:
        entry = manifest.web_root / name
        if os.path.islink(entry):
            raise Refused(f"the web entry {name} is a link, which never ships")
        if entry.is_dir():
            for folder, folders, files in os.walk(entry, onerror=_raise_walk_error):
                for inner in (*folders, *files):
                    if os.path.islink(os.path.join(folder, inner)):
                        raise Refused(f"the web entry {name} holds a link: {inner}")


def refuse_moved_extra(manifest: Manifest, bundle_path: str, source: Path) -> None:
    """Refused unless *source* still resolves to itself, inside the manifest's root.

    Loading stored each source's real location, every link followed. A folder on its
    way swapped for a link since then makes the real location differ, wherever the
    link leads, inside the root or out of it.
    """
    real = os.path.realpath(source)
    if real != str(source) or not is_within(Path(real), manifest.root):
        raise Refused(
            f"the web_extra source for {bundle_path} no longer resolves to the file "
            f"loaded, inside root: {source}"
        )


def refuse_bad_extras(manifest: Manifest) -> None:
    """Refused when a ``web_extra`` bundle path collides, or a source is no plain file.

    Loading checked both; this checks again, since a source may change after loading and a
    `Manifest` may be made other than by loading.
    """
    try:
        check_bundle_paths(tuple(manifest.web_extra), manifest.web_include)
    except ManifestError as error:
        raise Refused(str(error)) from None
    for bundle_path, source in manifest.web_extra.items():
        if os.path.islink(source):
            raise Refused(f"the web_extra source for {bundle_path} is a link: {source}")
        if not source.is_file():
            raise Refused(
                f"the web_extra source for {bundle_path} is not a regular file: {source}"
            )
        refuse_moved_extra(manifest, bundle_path, source)


def copy_web(manifest: Manifest, destination: Path) -> None:
    """Copy the web root's ``web_include`` entries, then each ``web_extra`` file, in.

    Only those entries ship, each into *destination*, and each extra file to its bundle
    path there, its source checked again just before the copy reads it.
    """
    destination.mkdir()
    for name in manifest.web_include:
        source = manifest.web_root / name
        # Links stay links, never followed: one made after `refuse_web_links` looked
        # cannot pull content from outside the web root into the signed bundle.
        if source.is_dir() and not source.is_symlink():
            shutil.copytree(source, destination / name, symlinks=True)
        else:
            shutil.copy2(source, destination / name, follow_symlinks=False)
    for bundle_path, source in manifest.web_extra.items():
        target = destination / bundle_path
        # A backstop to the folded name checks: never overwrite, whatever the file
        # system takes as the same name.
        if os.path.lexists(target):
            raise BuildFailed(f"the web_extra file {bundle_path} is already in web/")
        refuse_moved_extra(manifest, bundle_path, source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
