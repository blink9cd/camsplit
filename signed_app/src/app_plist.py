"""Write an app bundle's Info.plist: its names, its version, and what kind of app it is.

`info_plist` writes a menu-bar app's property list by default (`LSUIElement` true, so the
app shows no Dock icon and no menu bar of its own). With ``ui_element=False`` it writes a
regular Dock app's, which carries no `LSUIElement` key at all rather than a false one.
The caller's Automation prompt, if any, and its `extra` keys complete it, `extra` last.

app_bundle re-exports `info_plist` and `MINIMUM_SYSTEM`, so a caller that reaches them
there keeps working unchanged.

Entry point assumptions: imported by app_bundle and by an app's modules, with this
library's ``src/`` on `sys.path`.
"""

from __future__ import annotations

import plistlib
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:  # pragma: no cover - annotations only; app_bundle imports this module
    from app_bundle import BundleSpec

#: The oldest macOS an app runs on; must equal the package's platform floor (macos_floor).
MINIMUM_SYSTEM: Final = "14.0"
#: The key that makes an app a menu-bar app: no Dock icon and no menu bar of its own.
_UI_ELEMENT: Final = "LSUIElement"
#: No extra Info.plist keys: read-only, so the shared default can never be changed.
_NO_EXTRA: Final[Mapping[str, object]] = MappingProxyType({})


def info_plist(
    bundle_info: BundleSpec,
    *,
    automation_prompt: str | None = None,
    ui_element: bool = True,
    extra: Mapping[str, object] = _NO_EXTRA,
) -> bytes:
    """The bundle's Info.plist: its names, its version, the Automation prompt, and `extra`.

    With no `automation_prompt` the bundle states no `NSAppleEventsUsageDescription`, as
    suits an app that sends no Apple events. `ui_element` True (the default) marks a
    menu-bar app; False marks a regular Dock app by leaving `LSUIElement` out. `extra` is
    merged last, so a key it holds replaces the one built here.
    """
    prompt = (
        {}
        if automation_prompt is None
        else {"NSAppleEventsUsageDescription": automation_prompt}
    )
    # Written only when true: a Dock app omits the key, so its plist states no default.
    kind = {_UI_ELEMENT: True} if ui_element else {}
    return plistlib.dumps(
        {
            "CFBundleIdentifier": bundle_info.bundle_id,
            "CFBundleName": bundle_info.display_name,
            "CFBundleDisplayName": bundle_info.display_name,
            "CFBundleExecutable": bundle_info.executable,
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": bundle_info.version,
            "CFBundleVersion": bundle_info.version,
            "LSMinimumSystemVersion": MINIMUM_SYSTEM,
            **kind,
            **prompt,
            **extra,
        }
    )
