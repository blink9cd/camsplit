"""The kit's one limit on a switch command outlasts the slowest switch that still works.

A tray stops its switch command at a limit. One shorter than the launchctl calls inside it
stops the switch halfway, with the agent disabled but still loaded, or enabled and never
started. The limit is Swift's `agentSwitchLimitSeconds`; this drives the longest switch, the
app's own agent on, with every launchctl call as late as its bound allows, and times it.
"""

from __future__ import annotations

import dataclasses
import re
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path

import _mk_fixtures as fx
import launchd_agent
import mk_agent

#: The Swift file that holds the limit the trays use.
_LIMIT_FILE = (
    Path(__file__).resolve().parents[1]
    / "swift/Sources/MenubarKitCore/AgentSwitchLimit.swift"
)
#: One call's longest answer that is still an answer, just inside its bound.
_LATE = launchd_agent.LAUNCHCTL_TIMEOUT_S - 0.1
#: A pair of reads this long, with the pauses after them, ends just before a wait's
#: deadline, so the wait makes one more, whole, late read.
_HALF_WAIT = launchd_agent.DEFAULT_DEADLINE_S / 2 - launchd_agent.POLL_S - 0.1

#: One scripted launchctl call: its verb, how long it takes, its exit, and its stdout.
_Step = tuple[str, float, int, str]


def _swift_limit() -> float:
    """`agentSwitchLimitSeconds`, read from the kit's Swift source."""
    found = re.search(
        r"^public let agentSwitchLimitSeconds: Double = (\d+)$",
        _LIMIT_FILE.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if found is None:
        raise AssertionError("agentSwitchLimitSeconds is not in the Swift source")
    return float(found[1])


def _settling(
    verb: str, before: tuple[int, str], after: tuple[int, str]
) -> list[_Step]:
    """A wait's reads when launchd settles only on the last one it can make."""
    return [
        (verb, _HALF_WAIT, *before),
        (verb, _HALF_WAIT, *before),
        (verb, _LATE, *after),
    ]


class SwitchLimitTest(unittest.TestCase):
    """The longest switch that succeeds fits in the limit."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label
        self.now = 0.0

    def _script(self, steps: list[_Step]) -> None:
        """Answer launchctl from `steps` in order, on a clock only they and sleeps move."""

        def run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            verb, seconds, code, text = steps.pop(0)
            self.assertEqual(verb, list(argv)[1])
            self.assertLess(seconds, timeout)
            self.now += seconds
            return subprocess.CompletedProcess(list(argv), code, text, "")

        def sleep(seconds: float) -> None:
            self.now += seconds

        launchctl = launchd_agent.Launchctl(
            run=run, uid=fx.UID, clock=lambda: self.now, sleep=sleep
        )
        self.kit.host = dataclasses.replace(
            self.kit.host, launchctl=launchctl, clock=lambda: self.now, sleep=sleep
        )

    def test_the_slowest_switch_that_works_fits(self) -> None:
        absent = (launchd_agent.PRINT_ABSENT_RC, "")
        quit_, running = (0, fx.PRINT_QUIT), (0, fx.PRINT_RUNNING)
        off = (0, f'\t"{self.label}" => disabled\n')
        on = (0, f'\t"{self.label}" => enabled\n')
        steps: list[_Step] = [
            ("print", _LATE, *quit_),
            ("enable", _LATE, 0, ""),
            # Unloaded by something else since the first read, so it is bootstrapped too.
            ("print", _LATE, *absent),
            ("bootstrap", _LATE, 0, ""),
            *_settling("print", absent, quit_),
            *_settling("print-disabled", off, on),
            ("print", _LATE, *quit_),
            ("kickstart", _LATE, 0, ""),
            ("print", _LATE, *quit_),
            ("print", _LATE, *running),
        ]
        self._script(steps)
        mk_agent.switch_on(self.kit.host, self.label, self.kit.paths.launch_agent_plist)
        self.assertEqual(steps, [])
        self.assertGreater(self.now, 700.0)
        # A minute is left for the interpreter to start on a loaded machine.
        self.assertLess(self.now + 60.0, _swift_limit())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
