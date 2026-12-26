"""The two side jobs of install-quick-action: drawing its menu image, refreshing Services.

``dk_cli_modes`` installs the Quick Action; this module holds what surrounds the install.
`menu_image` draws the manifest's menu icon as the PNG the bundle carries (or answers
None, with the reason on stderr, so a picture is never worth a failed install), and
`refresh_services` asks macOS to re-read its Services so the menu shows the change.

Entry point assumptions: imported with this folder and the kit's sibling libraries on
``sys.path``. signed_app is imported only when an image is drawn.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Final

import dk_notify
import dk_quick_action
from dk_manifest import Manifest

if TYPE_CHECKING:  # pragma: no cover - annotations only; signed_app is imported lazily
    from dk_cli_modes import HostFactory

#: macOS's Services cache tool, asked to re-read the installed Quick Actions.
SERVICES_REFRESH: Final = ("/System/Library/CoreServices/pbs", "-update")
#: What install-quick-action says when that refresh fails; the install stands.
NOT_REFRESHED: Final = (
    "the Services menu was not refreshed; log out and in to see the change"
)
#: What install-quick-action says when the menu image cannot be drawn.
NOT_DRAWN: Final = (
    "menu image not drawn ({reason}); the Quick Action keeps the system icon"
)
#: The drawn menu image's file name inside its private temporary folder.
_MENU_IMAGE_PNG: Final = "menu.png"


class _MenuImageNotDrawn(Exception):
    """signed_app's render failed; its message names the step."""


def menu_image(
    manifest: Manifest, entry: Path, app_host: HostFactory | None
) -> bytes | None:
    """The manifest's menu icon drawn as the Quick Action's image, or None.

    None when the manifest names no menu icon, or, with the reason on stderr, when it
    cannot be drawn: signed_app is missing, the render fails, or a file cannot be read.
    The Quick Action then keeps the system icon; a picture is never worth a failed
    install.
    """
    app = manifest.app
    if app is None or app.menu_icon is None:
        return None
    try:  # pragma: only-on posix
        return _draw_menu_image(app.menu_icon, entry, app_host)
    except (ImportError, OSError, _MenuImageNotDrawn) as error:  # pragma: only-on posix
        print(NOT_DRAWN.format(reason=error), file=sys.stderr)
        return None


def _draw_menu_image(  # pragma: only-on posix
    svg: Path, entry: Path, app_host: HostFactory | None
) -> bytes:
    """*svg* rendered ``MENU_IMAGE_PX`` square by signed_app's Inkscape step; the PNG.

    Imported here, so only this mode's drawing imports signed_app. The render goes
    into a private temporary folder, removed once its bytes are read.
    """
    import dk_app_install  # puts signed_app and its libraries on sys.path

    import app_icon
    from app_bundle import BuildFailed

    host = (app_host or dk_app_install.real_host_for)(entry)
    with tempfile.TemporaryDirectory() as work:
        png = Path(work) / _MENU_IMAGE_PNG
        try:
            app_icon.render_png(
                svg, png, side=dk_quick_action.MENU_IMAGE_PX, run=host.run
            )
        except BuildFailed as error:
            raise _MenuImageNotDrawn(str(error)) from None
        return png.read_bytes()


def refresh_services(run: dk_notify.Runner) -> None:  # pragma: only-on posix
    """Ask macOS to re-read its Services, through the bounded runner; warn on failure.

    A refresh that fails, cannot run, or times out leaves the install in place: the
    menu catches up at the next log in.
    """
    try:
        code: int | None = run(list(SERVICES_REFRESH))
    except (OSError, ValueError, subprocess.SubprocessError):
        code = None
    if code != 0:
        print(NOT_REFRESHED, file=sys.stderr)
