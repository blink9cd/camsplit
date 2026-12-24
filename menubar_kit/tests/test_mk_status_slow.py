"""mk_status on a busy machine: a late answer cannot be judged, and is never a fault.

Only the runner's own `subprocess.TimeoutExpired` marks an answer as late. A read that
failed any other way keeps the verdict it always had, which `test_mk_status` holds.
"""

from __future__ import annotations

import dataclasses
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path

import _mk_fixtures as fx
import launchd_agent
import mk_agent
import mk_status


class SlowStatusTest(unittest.TestCase):
    """Each check's verdict when its command runs past its bound."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label

    def test_a_late_print_cannot_be_judged(self) -> None:
        self.kit.hanging.add("print")
        rows, reasons = mk_status.check_agent(self.kit.host, self.label)
        self.assertEqual(rows, [("agent", "unknown")])
        self.assertEqual(
            reasons,
            [
                mk_status.Reason(
                    mk_status.CANNOT_JUDGE,
                    "launchctl did not answer in time",
                    timed_out=True,
                )
            ],
        )

    def test_a_late_switch_read_cannot_be_judged_and_counts_as_on(self) -> None:
        self.kit.hanging.add("print-disabled")
        off, rows, reasons = mk_status.check_switch(self.kit.host, self.label)
        self.assertFalse(off)
        self.assertEqual(rows, [mk_status.SWITCH_UNREADABLE_ROW])
        self.assertEqual([reason.kind for reason in reasons], [mk_status.CANNOT_JUDGE])
        self.assertIn("in time", reasons[0].text)

    def _absent_after_the_switch(self) -> list[mk_status.Reason]:
        """Both checks' reasons, as a tray composes them, with the agent not loaded."""
        self.kit.launchd.loaded.clear()
        _off, _rows, switch = mk_status.check_switch(self.kit.host, self.label)
        rows, agent = mk_status.check_agent(self.kit.host, self.label, switch=switch)
        self.assertEqual(rows, [("agent", "absent")])
        return [*switch, *agent]

    def test_an_absent_agent_whose_switch_read_was_late_is_a_timeout(self) -> None:
        # It may simply be switched off, so a slow Mac must not make it a fault.
        self.kit.hanging.add("print-disabled")
        reasons = self._absent_after_the_switch()
        self.assertEqual(self._code(*reasons), launchd_agent.EXIT_TIMED_OUT)
        self.assertIn("may be switched off", reasons[-1].text)

    def test_an_absent_agent_whose_switch_was_read_as_on_is_a_fault(self) -> None:
        reasons = self._absent_after_the_switch()
        self.assertEqual(self._code(*reasons), mk_status.EXIT_ATTENTION)
        self.assertEqual(
            [reason.text for reason in reasons], ["the agent is absent, not loaded"]
        )

    def test_a_switch_read_that_failed_leaves_an_absent_agent_a_fault(self) -> None:
        self.kit.launchd.loaded.clear()
        failed = mk_status.Reason(mk_status.NEEDS_ATTENTION, "the switch is unreadable")
        _rows, reasons = mk_status.check_agent(
            self.kit.host, self.label, switch=[failed]
        )
        self.assertEqual(self._code(*reasons), mk_status.EXIT_ATTENTION)

    def _code(self, *reasons: mk_status.Reason) -> int:
        """The exit code of the kit's status with `reasons`."""
        return mk_status.StatusReport("sampletool", (), reasons).exit_code

    def test_a_timeout_alone_exits_75_whichever_call_was_late(self) -> None:
        self.kit.hanging.add("print")
        self.kit.hanging.add("print-disabled")
        self._hang_codesign([])
        _off, _rows, switch = mk_status.check_switch(self.kit.host, self.label)
        _rows, agent = mk_status.check_agent(self.kit.host, self.label)
        _rows, app = mk_status.check_app(self.kit.host, self.kit.paths.app_bundle)
        for late in (switch, agent, app, [*switch, *agent, *app]):
            with self.subTest(late=late):
                self.assertEqual(self._code(*late), launchd_agent.EXIT_TIMED_OUT)

    def test_a_real_problem_beside_a_timeout_keeps_its_own_code(self) -> None:
        self.kit.hanging.add("print")
        _rows, late = mk_status.check_agent(self.kit.host, self.label)
        fault = mk_status.Reason(mk_status.NEEDS_ATTENTION, "the app is missing")
        unread = mk_status.Reason(mk_status.CANNOT_JUDGE, "codesign could not run")
        self.assertEqual(self._code(*late, fault), mk_status.EXIT_ATTENTION)
        self.assertEqual(self._code(*late, unread), mk_status.EXIT_CANNOT_JUDGE)

    def test_the_report_and_launchd_agent_name_one_code(self) -> None:
        # status_report must load where launchd_agent cannot, so it holds its own copy.
        self.assertEqual(mk_status.EXIT_TIMED_OUT, launchd_agent.EXIT_TIMED_OUT)

    def _hang_codesign(self, bounds: list[float]) -> None:
        """Make every codesign time out, noting the bound it was given in `bounds`."""

        def hung(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            bounds.append(timeout)
            raise subprocess.TimeoutExpired(list(argv), timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=hung)

    def test_a_status_whose_every_call_hangs_ends_inside_its_callers_limit(
        self,
    ) -> None:
        # A caller stops a status at 90 s, and one stopped prints nothing: a real problem
        # that a later check would have found is lost. Watchpost's own reads two agents.
        bounds: list[float] = []
        self._hang_codesign(bounds)
        launchctl = self.kit.host.launchctl

        def hung(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            bounds.append(timeout)
            raise subprocess.TimeoutExpired(list(argv), timeout)

        host = dataclasses.replace(
            self.kit.host, launchctl=dataclasses.replace(launchctl, run=hung)
        )
        _off, _rows, reasons = mk_status.check_switch(host, self.label)
        for label in (self.label, "local.example.second"):
            reasons += mk_status.check_agent(host, label)[1]
        reasons += mk_status.check_app(host, self.kit.paths.app_bundle)[1]
        self.assertEqual([reason.timed_out for reason in reasons], [True] * 4)
        self.assertEqual(len(bounds), 4)
        self.assertLessEqual(sum(bounds), 75.0)
        # Each still gets longer than the 10 s that was too short on a busy machine.
        self.assertGreater(min(bounds), 10.0)

    def test_the_wait_for_a_running_app_outlasts_one_slow_print(self) -> None:
        # Else one late print spends the whole wait, and an app that is up reads as
        # never confirmed running.
        self.assertGreater(
            mk_agent.RUNNING_DEADLINE_S, launchd_agent.LAUNCHCTL_TIMEOUT_S
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
