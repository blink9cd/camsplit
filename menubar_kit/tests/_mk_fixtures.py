"""The kit's fixtures for the build, agent and status suites, on signed_app's fakes.

`make_kit` builds signed_app's fake host (`_app_fixtures.make_host_kit`: a temporary
home, a `FakeClock`, a scripted `FakeLaunchd`, and `FakeTools`, so no test reaches the
real HOME, `~/Library`, launchd, a real repository, swift or codesign) for an invented
app, the sample layout's, and adds what only a tray has: its layout and paths, a Swift
package folder, launchd's switch for each label (`answer_switch`, a scripted double of
`launchctl print-disabled`, `enable` and `disable`), a logged `kickstart`, and helpers
that write the signing setting and an installed app.

The fakes and constants the suites use are re-exported from `_app_fixtures`, so a suite
reads them all from this module.

Entry point assumptions: imported only, by the suites in this folder; importing it puts
the kit's modules and its shared libraries on `sys.path` through `menubar_kit.py`, and
signed_app's fixtures through the folder `mk_libs` finds signed_app in.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

_KIT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_KIT_ROOT))

import menubar_kit  # noqa: E402, F401 - puts src/ and the shared libraries on sys.path
import mk_libs  # noqa: E402 - on sys.path once menubar_kit is imported

# signed_app's fixtures, in the tests/ folder of the signed_app mk_libs finds.
sys.path.insert(
    0, str(mk_libs.library_dirs(Path(mk_libs.__file__), ("signed_app",))[0] / "tests")
)

from _app_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    ABSENT_RC,
    BUILT_BYTES,
    DEAD_PID,
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_REQUIREMENT,
    FAKE_TEAM,
    PID,
    UID,
    FakeClock,
    FakeLaunchd,
    FakeTools,
    HostKit,
    done,
    make_host_kit,
)
import atomic_write  # noqa: E402 - on sys.path once menubar_kit is imported
import mk_layout  # noqa: E402 - on sys.path once menubar_kit is imported

__all__ = [
    "ABSENT_RC",
    "BUILT_BYTES",
    "DEAD_PID",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_REQUIREMENT",
    "FAKE_TEAM",
    "PID",
    "SAMPLE",
    "UID",
    "FakeClock",
    "FakeLaunchd",
    "FakeTools",
    "Kit",
    "done",
    "make_kit",
    "touch",
]

#: The sample app's layout, shipped as the kit's hand-verification sample.
SAMPLE: Final = _KIT_ROOT / "samples" / "layout.json"
#: The entry script's place in the invented checkout.
SCRIPT = "example/menubar/menubar.py"
#: The Swift package's place in the invented checkout, beside the entry script.
PACKAGE = "example/menubar/app"
#: The executable inside the installed bundle, relative to the bundle.
EXECUTABLE = "Contents/MacOS/example-menubar"
#: A loaded agent's `launchctl print` text, modeled on its real top-level fields (one tab
#: deep; a nested block's are two): the app running, first start.
PRINT_RUNNING = (
    "gui/4242/local.example.menubar = {\n\tstate = running\n\tpid = 4243\n"
    "\tlast exit code = (never exited)\n}\n"
)
#: The app quit from its menu: not running, last exit 0.
PRINT_QUIT = "\tstate = not running\n\tlast exit code = 0\n"
#: The app exited with a failure, waiting out launchd's throttle before a restart.
PRINT_FAILED = "\tstate = not running\n\tlast exit code = 1\n"
#: The app crashed: ended by a signal, which launchd reports in place of an exit code.
PRINT_CRASHED = "\tstate = not running\n\tlast terminating signal = Trace/BPT trap: 5\n"
#: Loaded, not yet started: no exit to report.
PRINT_NOT_STARTED = "\tstate = not running\n\tlast exit code = (never exited)\n"
#: A running app whose launch constraint keys on its executable's cdhash, as an ad-hoc
#: signature leaves it.
PRINT_CDHASH = (
    '\tstate = running\n\tLWCR = {\n\t\t"reqs" => {\n'
    '\t\t\t"cdhash" => <invented>\n\t\t}\n\t}\n'
)
#: A running app whose launch constraint keys on its signing identity and team.
PRINT_IDENTITY = (
    '\tstate = running\n\tLWCR = {\n\t\t"reqs" => {\n'
    '\t\t\t"signing-identifier" => "invented"\n'
    '\t\t\t"team-identifier" => "invented"\n\t\t}\n\t}\n'
)
#: The launchctl verbs the kit's own double answers: the agent's switch, read and set.
SWITCH_VERBS = ("print-disabled", "enable", "disable")


@dataclass
class Kit(HostKit):
    """A fake host and the fakes behind it, with the sample app's layout and paths."""

    layout: mk_layout.Layout
    paths: mk_layout.Paths
    #: The Swift package folder an install or build is given.
    package: Path
    #: What `launchctl print` writes for the agent while it is loaded.
    print_text: str = PRINT_RUNNING
    #: The labels launchd's override record holds disabled.
    disabled: set[str] = field(default_factory=set)
    #: The switch verbs (`SWITCH_VERBS`) that fail when run.
    failing: set[str] = field(default_factory=set)
    #: The launchctl verbs, any of them, that run past their bound.
    hanging: set[str] = field(default_factory=set)
    #: Each switch call's argv, in order.
    switch_calls: list[list[str]] = field(default_factory=list)
    #: Each `launchctl kickstart` argv, in order.
    kickstarts: list[list[str]] = field(default_factory=list)
    #: What a kickstart does: the print it leaves (the app running), or an exception
    #: (a timeout, say) the call raises instead.
    kickstart_answer: str | BaseException = PRINT_RUNNING

    def write_identity(self, identity: str = FAKE_IDENTITY) -> None:
        """Write the signing setting under the fake home."""
        self.paths.signing_config.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            self.paths.signing_config, f'identity = "{identity}"\n'
        )

    def executable(self) -> Path:
        """The installed app's executable."""
        return self.paths.app_bundle / EXECUTABLE

    def install_app(self) -> None:
        """Put an installed app, its settings, and the agent's plist in place, loaded."""
        self.executable().parent.mkdir(parents=True, exist_ok=True)
        self.executable().write_bytes(BUILT_BYTES)
        self.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings_file.write_bytes(b"{}\n")
        self.paths.launch_agent_plist.parent.mkdir(parents=True, exist_ok=True)
        self.paths.launch_agent_plist.write_bytes(b"invented plist")
        self.launchd.loaded.add(self.layout.launchd_label)


def touch(path: Path) -> Path:
    """Make an empty file at `path`, and its folders; return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_text(path, "")
    return path


def make_kit(test: unittest.TestCase) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes.

    The invented checkout is a repository's main checkout by default: one fake
    repository whose git folder and common folder agree.
    """
    layout = mk_layout.load_layout(SAMPLE)
    base = make_host_kit(test, script=SCRIPT, product=layout.executable)
    shared = {
        field.name: getattr(base, field.name) for field in dataclasses.fields(base)
    }
    package = base.checkout / PACKAGE
    package.mkdir(parents=True)
    kit = Kit(**shared, layout=layout, paths=layout.paths(base.home), package=package)
    # Match the user the temporary folder belongs to, so require_app_folder accepts it;
    # host.launchctl.uid stays the invented UID for gui/4242/... answers.
    kit.host = dataclasses.replace(kit.host, uid=base.home.lstat().st_uid)
    touch(base.host.script)
    _answer_print_with_text(kit)
    return kit


def answer_switch(kit: Kit, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Answer one switch verb as launchd would, from and into `kit.disabled`.

    `print-disabled` lists every disabled label in launchd's own `"<label>" => disabled`
    form; `enable` and `disable` set the label's switch. A verb in `kit.failing` exits 1.
    """
    kit.switch_calls.append(args)
    verb = args[1]
    if verb in kit.failing:
        return done(args, 1, err="invented failure\n")
    if verb == "print-disabled":
        lines = "".join(f'\t"{label}" => disabled\n' for label in sorted(kit.disabled))
        return done(args, 0, out=f"disabled services = {{\n{lines}}}\n")
    label = args[2].rsplit("/", 1)[1]
    if verb == "disable":
        kit.disabled.add(label)
    else:
        kit.disabled.discard(label)
    return done(args, 0)


def _answer_kickstart(kit: Kit, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Log one kickstart and start the app as `kit.kickstart_answer` says, or raise it."""
    kit.kickstarts.append(args)
    if isinstance(kit.kickstart_answer, BaseException):
        raise kit.kickstart_answer
    kit.print_text = kit.kickstart_answer
    return done(args, 0)


def _answer_print_with_text(kit: Kit) -> None:
    """Make the kit's launchctl print `kit.print_text`, and answer the switch verbs.

    signed_app's fake launchd answers a loaded print with no text; the kit reads the
    print's fields, so it puts the text it is set to in that answer. It knows no
    switch, so the kit's own `answer_switch` answers those verbs instead.
    """
    answer = kit.launchd.run

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if list(argv)[1] in kit.hanging:
            raise subprocess.TimeoutExpired(list(argv), timeout)
        if list(argv)[1] in SWITCH_VERBS:
            return answer_switch(kit, list(argv))
        if list(argv)[1] == "kickstart":
            return _answer_kickstart(kit, list(argv))
        done_ = answer(argv, timeout)
        if list(argv)[1] == "print" and done_.returncode == 0:
            return done(argv, 0, out=kit.print_text)
        return done_

    launchctl = dataclasses.replace(kit.host.launchctl, run=run)
    kit.host = dataclasses.replace(kit.host, launchctl=launchctl)
