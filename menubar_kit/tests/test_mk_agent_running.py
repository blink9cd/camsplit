"""mk_agent: install's running confirmation and its launch-constraint read-back.

Reuses `AgentCase` from `test_mk_agent.py`, so every tool and launchd stay the
`_mk_fixtures` fakes.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
from test_mk_agent import AgentCase  # noqa: E402 - the shared base, a sibling module


_POSIX_INSTALL = "install_app requires POSIX private folders"


class RunningConfirmTest(AgentCase):
    """install polls for a running app after the load, with escalating waits."""

    def test_a_running_app_is_confirmed_without_waiting(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertNotIn("not confirmed", self.kit.output())

    def test_confirm_running_returns_the_print_text(self) -> None:
        self.kit.install_app()
        text = mk_agent.confirm_running(self.kit.host, self.kit.layout.launchd_label)
        self.assertEqual(text, fx.PRINT_RUNNING)

    def test_an_app_that_starts_late_is_waited_for(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        start = self.kit.clock.mono
        waits: list[float] = []

        def starts_after_two_seconds(seconds: float) -> None:
            waits.append(seconds)
            self.kit.clock.sleep(seconds)
            if self.kit.clock.mono - start >= 2:
                self.kit.print_text = fx.PRINT_RUNNING

        self.kit.host = dataclasses.replace(
            self.kit.host, sleep=starts_after_two_seconds
        )
        self.assertEqual(self.install(), 0)
        self.assertEqual(waits, [0.25, 0.5, 1.0, 2.0])

    def test_an_app_never_seen_running_is_exit_1(self) -> None:
        self.kit.print_text = fx.PRINT_FAILED
        self.assertEqual(self.install(), 1)
        said = self.kit.err.getvalue()
        self.assertIn("loaded; not confirmed running", said)
        self.assertIn(str(self.kit.paths.err_log), said)
        self.assertIn("last exited 1", said)

    def test_an_app_never_seen_with_no_exit_names_none(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        self.assertEqual(self.install(), 1)
        self.assertNotIn("(", self.kit.err.getvalue().split("within")[1].split(";")[0])

    def test_the_waits_escalate_and_stop_at_the_deadline(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        self.kit.clock.slept.clear()
        self.install()
        poll = self.kit.clock.slept
        self.assertEqual(poll[:4], [0.25, 0.5, 1.0, 2.0])
        self.assertLessEqual(sum(poll), mk_agent.RUNNING_DEADLINE_S)


class LaunchConstraintTest(AgentCase):
    """install reads the agent's launch constraint back, and warns on a cdhash one."""

    def test_a_cdhash_constraint_is_a_warning(self) -> None:
        # An ad-hoc signature's constraint names this build's cdhash, so the next
        # rebuild's app would not launch under it; a team identity's survives.
        self.kit.print_text = fx.PRINT_CDHASH
        self.assertEqual(self.install(), 0)
        self.assertIn("WARNING", self.kit.err.getvalue())
        self.assertIn("cdhash", self.kit.err.getvalue())

    def test_an_identity_constraint_or_none_is_quiet(self) -> None:
        for text in (fx.PRINT_IDENTITY, fx.PRINT_RUNNING):
            with self.subTest(text=text):
                self.kit.print_text = text
                self.kit.err.truncate(0)
                self.kit.err.seek(0)
                self.assertEqual(self.install(), 0)
                self.assertNotIn("WARNING", self.kit.err.getvalue())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_explicit_identity_installs_without_signing_config(self) -> None:
        self.kit.paths.signing_config.unlink()
        code = mk_agent.install_app(
            self.kit.host,
            self.kit.layout,
            self.kit.package,
            self.spec(),
            identity="-",
        )
        self.assertEqual(code, 0)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
