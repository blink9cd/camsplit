"""Shared fixtures for the page app kit's suites: an invented client, and a scripted host.

Importing this module puts the kit's folder, its ``src/``, the sibling libraries the kit
imports, and signed_app's test fixtures on ``sys.path``, all derived from this file's own
location. `write_client` writes an invented client (a manifest, two icon drawings, a web
root with the files the bundle must leave out, and a backend script in a nested folder)
into a folder a test names. `make_install_kit` builds on signed_app's `make_host_kit`: its
swift, codesign, git and lsregister are scripted fakes, its inkscape, sips and iconutil are
signed_app's `IconTools`, and the interpreter probe is `PythonProbe`, so no test builds,
signs, registers, renders, runs an interpreter, or reaches the real home folder.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

_KIT: Final = Path(__file__).resolve().parent.parent
for _sibling in ("help_formatter", "stdio_utf8", "signed_app", "signed_app/tests"):
    sys.path.insert(0, str(_KIT.parent / _sibling))
sys.path.insert(0, str(_KIT / "src"))
sys.path.insert(0, str(_KIT))

from _app_fixtures import (  # noqa: E402 - on sys.path from the lines above
    CASE_INSENSITIVE_TMP,
    CASE_SENSITIVE_REASON,
    FAKE_IDENTITY,
    HostKit,
    IconTools,
    done,
    make_host_kit,
)
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported
import pak_install  # noqa: E402 - on sys.path from the lines above
import pak_manifest  # noqa: E402 - on sys.path from the lines above

__all__ = [
    "CASE_INSENSITIVE_TMP",
    "CASE_SENSITIVE_REASON",
    "ENTRY",
    "FAKE_IDENTITY",
    "SIGNING",
    "InstallKit",
    "PythonProbe",
    "client_document",
    "done",
    "make_install_kit",
    "write_client",
    "write_document",
]

#: The entry script's path below the invented checkout: the client's app folder.
ENTRY: Final = "tool/app/app.py"
#: The signing setting's path below the temporary home.
SIGNING: Final = ".config/swift_gate/signing.toml"
#: The manifest's file name in an invented client.
MANIFEST_NAME: Final = "example.page-app.json"
#: A small, valid drawing for each icon.
_SVG: Final = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
    '<rect width="64" height="64" fill="#2f5d8a"/></svg>\n'
)


def client_document() -> dict[str, object]:
    """A valid manifest document for the invented client, fresh on each call."""
    return {
        "name": "example-pages",
        "display_name": "Example Pages",
        "icon": "./icon/app-icon.svg",
        "small_icon": "./icon/app-icon-small.svg",
        "web_root": "./web",
        "web_include": ["index.html", "app.js", "lib"],
        "document": {"kind": "folder", "new_title": "New Example"},
        "actions": {
            "fill": {
                "command": [
                    "{python}",
                    "./backend/run.py",
                    "--action",
                    "fill",
                    "--request",
                    "{request}",
                ],
                "timeout_seconds": 900,
                "cancelable": True,
            },
            "gaps": {
                "command": ["{python}", "./backend/run.py", "--request", "{request}"],
                "timeout_seconds": 60,
                "cancelable": False,
            },
        },
    }


def write_document(folder: Path, document: object) -> Path:
    """Write *document* as the client's manifest in *folder*; the manifest's path."""
    path = folder / MANIFEST_NAME
    path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
    return path


def write_client(folder: Path, document: object | None = None) -> Path:
    """Write the invented client's files into *folder*, and its manifest; its path.

    The web root holds the three entries the manifest includes (``index.html``,
    ``app.js`` and ``lib/``, which nests a ``tests/`` folder that ships with it) and, beside
    them, the development files a web root also holds, none of which ship: among them a
    ``node_modules/.bin/`` link leading out of the client's folder.
    """
    for relative, text in (
        ("icon/app-icon.svg", _SVG),
        ("icon/app-icon-small.svg", _SVG),
        ("web/index.html", "<!doctype html>\n<title>x</title>\n"),
        ("web/app.js", "export {};\n"),
        ("web/lib/tests/kept.js", "export {};\n"),
        ("web/dev/mock-bridge.js", "export {};\n"),
        ("web/tests/page.test.js", "export {};\n"),
        ("web/package.json", "{}\n"),
        ("web/package-lock.json", "{}\n"),
        ("web/eslint.config.mjs", "export default [];\n"),
        ("web/tsconfig.json", "{}\n"),
        ("web/.prettierignore", "dev\n"),
        ("backend/run.py", "\n"),
    ):
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    tool = folder / "web" / "node_modules" / ".bin" / "invented-tool"
    tool.parent.mkdir(parents=True, exist_ok=True)
    if not tool.is_symlink():
        tool.symlink_to("/invented/outside/tool")
    return write_document(folder, client_document() if document is None else document)


@dataclass
class PythonProbe:
    """The interpreter's version probe, answered here; every other call goes to `base`.

    `answer` is what the probe prints, `rc` its exit, and `raises`, when set, what the
    call raises instead of answering.
    """

    base: Callable[..., subprocess.CompletedProcess[str]]
    answer: str = "(3, 12)\n"
    rc: int = 0
    raises: BaseException | None = None
    calls: list[list[str]] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)

    def run(
        self, argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """The probe's scripted answer, or the base runner's for any other argv."""
        args = list(argv)
        if args[1:] != ["-c", pak_install.VERSION_PROBE]:
            return self.base(argv, cwd=cwd, timeout=timeout)
        self.calls.append(args)
        self.timeouts.append(timeout)
        if self.raises is not None:
            raise self.raises
        return done(args, self.rc, self.answer)


@dataclass
class InstallKit:
    """A scripted host, its fakes, and the invented client in its checkout."""

    base: HostKit
    host: app_host.Host
    icons: IconTools
    probe: PythonProbe
    manifest_path: Path
    entry: Path
    signing_config: Path
    python: Path

    @property
    def log(self) -> list[str]:
        """Every logged step: git, build, sign, verify, lsregister."""
        return self.base.log

    @property
    def applications(self) -> Path:
        """The temporary home's Applications folder."""
        return self.base.home / "Applications"

    def manifest(self) -> pak_manifest.Manifest:
        """The client's manifest, loaded."""
        return pak_manifest.load_manifest(self.manifest_path)

    def installed(self) -> Path:
        """Where the client's app is installed."""
        return self.applications / "Example Pages.app"

    def use_run(self, run: Callable[..., subprocess.CompletedProcess[str]]) -> None:
        """Give the host the runner *run*."""
        self.host = dataclasses.replace(self.host, run=run)

    def output(self) -> str:
        """Everything written to the host's two streams."""
        return self.base.output()


def make_install_kit(test: unittest.TestCase) -> InstallKit:
    """A scripted host with the invented client in its checkout, removed when *test* ends."""
    base = make_host_kit(test, script=ENTRY, product=pak_install.EXECUTABLE)
    icons = IconTools(base=base.tools.run)
    probe = PythonProbe(base=icons.run)
    # The user the temporary home belongs to, so require_app_folder and make_private
    # accept it.
    host = dataclasses.replace(base.host, uid=base.home.lstat().st_uid, run=probe.run)
    client = base.host.script.parent
    client.mkdir(parents=True)
    manifest_path = write_client(client)
    base.host.script.write_text("", encoding="utf-8", newline="\n")
    signing = base.home / SIGNING
    signing.parent.mkdir(parents=True)
    signing.write_text(
        f'identity = "{FAKE_IDENTITY}"\n', encoding="utf-8", newline="\n"
    )
    signing.chmod(0o600)
    # An executable file standing for the interpreter; the probe answers for it.
    python = base.checkout / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8", newline="\n")
    python.chmod(0o755)
    return InstallKit(
        base=base,
        host=host,
        icons=icons,
        probe=probe,
        manifest_path=manifest_path,
        entry=base.host.script,
        signing_config=signing,
        python=python,
    )
