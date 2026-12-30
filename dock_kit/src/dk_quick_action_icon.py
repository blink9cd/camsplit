"""Give an installed Quick Action bundle its app's icon, as the bundle's custom Finder icon.

System Settings' Quick Actions list (Finder's Quick Actions > Customize…) shows a
workflow bundle by its Finder icon, which is Automator's robot unless the bundle carries
a custom one. A custom Finder icon on a folder is a file named ``Icon`` and a carriage
return inside it, plus a flag in the folder's Finder info, which AppKit writes, through
``NSWorkspace``'s ``setIcon:forFile:options:``. The kit reaches it through one
``osascript`` JavaScript call, the same runner its notifications use, so tests replace it.

The icon is the app's own: signed_app's ``app_icon.build_icns`` draws ``AppIcon.icns``
from the manifest's ``app.icon`` (and ``app.small_icon``), exactly as install-app does,
into a private temporary folder removed once the icon is set. A manifest with no ``app``
section has no icon to give. Any failure (signed_app missing, a drawing that fails, an
``osascript`` that refuses or cannot run) is one warning line on stderr: the Quick Action
works without its icon, so the install stands.

The two paths go to the script as arguments, never pasted into its text, so a quote or a
backslash in a path cannot change what runs.

Entry point assumptions: imported with this folder and the kit's sibling libraries on
``sys.path``; signed_app is imported only when an icon is drawn.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dk_manifest import Manifest
from dk_notify import OSASCRIPT, Runner

if TYPE_CHECKING:  # pragma: no cover - annotations only; signed_app is imported lazily
    from app_host import Host

#: The JavaScript that sets ``argv[0]``'s image as ``argv[1]``'s Finder icon. It throws,
#: so osascript exits nonzero, when the image cannot be read or AppKit refuses the set.
SET_ICON_SCRIPT: Final = (
    "function run(argv) {"
    " ObjC.import('AppKit');"
    " const image = $.NSImage.alloc.initWithContentsOfFile(argv[0]);"
    " if (image.isNil()) { throw new Error('the icon image could not be read'); }"
    " if (!$.NSWorkspace.sharedWorkspace.setIconForFileOptions(image, argv[1], 0)) {"
    " throw new Error('AppKit refused the icon'); }"
    " }"
)
#: The warning install prints when the icon is not set; the install stands.
NOT_SET: Final = (
    "Quick Action icon not set ({reason}); the Quick Actions list shows Automator's"
    " icon"
)


def set_icon_argv(image: Path, target: Path) -> list[str]:
    """The osascript argv setting *image* as *target*'s custom Finder icon."""
    return [
        OSASCRIPT,
        "-l",
        "JavaScript",
        "-e",
        SET_ICON_SCRIPT,
        "--",
        str(image),
        str(target),
    ]


def set_bundle_icon(image: Path, bundle: Path, run: Runner) -> str | None:
    """Set *image* as *bundle*'s Finder icon through *run*; None, or why not. Never raises."""
    try:
        code = run(set_icon_argv(image, bundle))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return f"osascript could not run ({type(error).__name__})"
    return None if code == 0 else f"osascript exited {code}"


class _NotDrawn(Exception):
    """signed_app's icon build failed; its message names the step."""


def give_app_icon(
    manifest: Manifest,
    bundle: Path,
    *,
    entry: Path,
    run: Runner,
    host_factory: Callable[[Path], Host] | None = None,
) -> bool:
    """Draw *manifest*'s app icon and set it on *bundle*; whether it was set.

    False, silently, for a manifest with no ``app`` section; False with the reason on
    stderr when the icon cannot be drawn or set. *host_factory* makes signed_app's host
    from *entry*, the real one when None.
    """
    app = manifest.app
    if app is None:
        return False
    try:
        with tempfile.TemporaryDirectory() as work:
            icns = _draw_app_icon(
                app.icon, app.small_icon, Path(work), entry, host_factory
            )
            reason = set_bundle_icon(icns, bundle, run)
    except (ImportError, OSError, _NotDrawn) as error:
        reason = str(error)
    if reason is not None:
        print(NOT_SET.format(reason=reason), file=sys.stderr)
    return reason is None


def _draw_app_icon(
    svg: Path,
    small_svg: Path | None,
    work: Path,
    entry: Path,
    host_factory: Callable[[Path], Host] | None,
) -> Path:
    """``AppIcon.icns`` drawn into *work* by signed_app's renderer, as install-app draws it."""
    import dk_app_install  # puts signed_app and its libraries on sys.path

    import app_icon
    from app_bundle import BuildFailed

    host = (host_factory or dk_app_install.real_host_for)(entry)
    try:
        return app_icon.build_icns(svg, work, run=host.run, small_svg=small_svg)
    except BuildFailed as error:
        raise _NotDrawn(str(error)) from None
