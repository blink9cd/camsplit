"""Shared fixture for the Dock app install suites: signed_app's scripted host, and a tool.

`make_app_kit` builds on signed_app's own `make_host_kit`: a host whose home is a fresh
temporary folder, whose swift, codesign, git and lsregister are scripted fakes, and whose
inkscape, sips and iconutil are signed_app's `IconTools`, so no test builds, signs,
registers with LaunchServices, renders an icon, or reaches the real home folder or its
Applications folder. The tool is the kit's sample (its manifest and its two icons), copied
into the invented checkout beside an empty entry script, which is the host's script, so
the git fakes answer for the checkout that holds it. The signing setting holds signed_app's
obvious fake identity, in the temporary home, outside every checkout.

Importing this module puts the kit, its ``src/``, its sibling libraries and signed_app
(with the libraries signed_app imports) on ``sys.path``.
"""

from __future__ import annotations

import dataclasses
import shutil
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

_KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_KIT.parent / "signed_app" / "tests"))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _app_fixtures import (  # noqa: E402
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_TEAM,
    HostKit,
    IconTools,
    done,
    make_host_kit,
)
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported
import dk_app_layout  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

#: Re-exported from signed_app's fixtures, so a suite needs only this one import.
__all__ = [
    "ENTRY",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_TEAM",
    "SIGNING",
    "AppKit",
    "done",
    "make_app_kit",
]

#: The entry script's path below the invented checkout: the tool's dock folder.
ENTRY = "tool/dock/example_entry.py"
#: The signing setting's path below the temporary home.
SIGNING = ".config/swift_gate/signing.toml"
_SAMPLES = _KIT / "samples"


@dataclass
class AppKit:
    """A scripted host, its icon tools, and the sample tool installed into its checkout."""

    base: HostKit
    host: app_host.Host
    icons: IconTools
    manifest_path: Path
    manifest: dk_manifest.Manifest
    entry: Path
    signing_config: Path
    state: Path
    applications: Path

    @property
    def log(self) -> list[str]:
        """Every logged step: git, build, sign, verify, lsregister."""
        return self.base.log

    def installed(self) -> Path:
        """Where the sample's app is installed."""
        return self.applications / dk_app_layout.layout_for(self.manifest).app_name

    def output(self) -> str:
        """Everything written to the host's two streams."""
        return self.base.output()


def make_app_kit(test: unittest.TestCase) -> AppKit:
    """A scripted host with the sample tool in its checkout, removed when *test* ends."""
    base = make_host_kit(test, script=ENTRY, product=dk_app_layout.EXECUTABLE)
    icons = IconTools(base=base.tools.run)
    # The temporary home's owner, so require_app_folder and make_private accept it.
    host = dataclasses.replace(base.host, uid=base.home.lstat().st_uid, run=icons.run)
    tool_dir = base.host.script.parent
    tool_dir.mkdir(parents=True)
    shutil.copytree(_SAMPLES / "icon", tool_dir / "icon")
    manifest_path = tool_dir / "manifest.json"
    shutil.copy2(_SAMPLES / "manifest.json", manifest_path)
    base.host.script.write_text("", encoding="utf-8", newline="\n")
    signing = base.home / SIGNING
    signing.parent.mkdir(parents=True)
    signing.write_text(
        f'identity = "{FAKE_IDENTITY}"\n', encoding="utf-8", newline="\n"
    )
    signing.chmod(0o600)
    manifest = dk_manifest.load_manifest(manifest_path)
    return AppKit(
        base=base,
        host=host,
        icons=icons,
        manifest_path=manifest_path,
        manifest=manifest,
        entry=base.host.script,
        signing_config=signing,
        state=dk_spool.state_dir(manifest.name, base.home),
        applications=base.home / "Applications",
    )
