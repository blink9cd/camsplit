"""mk_switch: another agent's switch inside a tray's label family, and the app's own.

The tool name and the label family are invented (`TOOL`, `PREFIX`), so nothing here is
any one tray's wiring. Every tool and launchd are fakes from `_mk_fixtures`, and the home
is a temporary folder: nothing here reaches the real launchd or the real ~/Library.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_switch  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The invented tool name every outcome line starts with.
TOOL = "exampletool"
#: The invented label family; the sample app's own label is inside it.
PREFIX = "local.example."
#: An agent inside the family, its plist installed by `setUp`.
LABEL = "local.example.worker"


class SwitchAgentTest(unittest.TestCase):
    """switch_agent: off disables and unloads, on enables and loads, a refusal exits 2."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.put_plist(LABEL)

    def put_plist(self, label: str) -> None:
        """Install an invented plist for `label` in the LaunchAgents folder."""
        fx.touch(self.kit.paths.launch_agents_dir / f"{label}.plist")

    def switch(self, label: str, *, on: bool, prefix: str = PREFIX) -> int:
        """Switch `label` as the invented tool, inside `prefix`."""
        return mk_switch.switch_agent(
            self.kit.host, self.kit.layout, label, tool=TOOL, prefix=prefix, on=on
        )

    def first_line(self) -> str:
        """The outcome line the app would show."""
        return self.kit.out.getvalue().splitlines()[0]

    def test_off_disables_and_unloads(self) -> None:
        self.kit.launchd.loaded.add(LABEL)
        self.assertEqual(self.switch(LABEL, on=False), 0)
        self.assertEqual(self.kit.switch_calls[0][1], "disable")
        self.assertIn(LABEL, self.kit.disabled)
        self.assertNotIn(LABEL, self.kit.launchd.loaded)
        self.assertEqual(self.kit.out.getvalue(), f"{TOOL}: switched off {LABEL}\n")

    def test_on_enables_and_loads_the_installed_plist(self) -> None:
        self.kit.disabled.add(LABEL)
        self.assertEqual(self.switch(LABEL, on=True), 0)
        self.assertEqual(self.kit.switch_calls[0][1], "enable")
        self.assertNotIn(LABEL, self.kit.disabled)
        self.assertIn(LABEL, self.kit.launchd.loaded)
        self.assertEqual(self.kit.out.getvalue(), f"{TOOL}: switched on {LABEL}\n")

    def test_a_launchd_failure_is_the_could_not_line_and_an_error_line(self) -> None:
        self.kit.failing.add("disable")
        self.assertEqual(self.switch(LABEL, on=False), mk_switch.EXIT_CANNOT)
        reason = f"{LABEL}: launchctl disable failed"
        self.assertEqual(self.first_line(), f"{TOOL}: could not switch off: {reason}")
        self.assertEqual(self.kit.err.getvalue(), f"ERROR: {reason}\n")

    def test_a_label_outside_the_family_is_refused_though_installed(self) -> None:
        other = "local.other.agent"
        self.put_plist(other)
        self.assertEqual(self.switch(other, on=False), mk_switch.EXIT_CANNOT)
        self.assertEqual(self.kit.switch_calls, [])
        self.assertEqual(
            self.first_line(),
            f"{TOOL}: could not switch off: {other} is not a {PREFIX}* agent",
        )

    def test_a_label_with_no_plist_is_refused(self) -> None:
        absent = "local.example.absent"
        self.assertEqual(self.switch(absent, on=True), mk_switch.EXIT_CANNOT)
        self.assertEqual(self.kit.switch_calls, [])
        self.assertEqual(
            self.first_line(),
            f"{TOOL}: could not switch on: {absent} has no plist in the LaunchAgents folder",
        )

    def test_a_label_launchd_refuses_is_a_could_not(self) -> None:
        bad = "local.example.bad/label"
        self.put_plist(bad)
        self.assertEqual(self.switch(bad, on=False), mk_switch.EXIT_CANNOT)
        self.assertEqual(self.kit.switch_calls, [])
        self.assertTrue(self.first_line().startswith(f"{TOOL}: could not switch off: "))

    def test_the_apps_own_label_is_refused_naming_the_own_modes(self) -> None:
        own = self.kit.layout.launchd_label
        # The own label sits inside the family, so only its own check refuses it.
        self.assertTrue(own.startswith(PREFIX))
        self.kit.install_app()
        self.assertEqual(self.switch(own, on=False), mk_switch.EXIT_CANNOT)
        self.assertEqual(self.kit.switch_calls, [])
        self.assertIn("--mode disable", self.first_line())
        self.assertIn("--mode enable", self.first_line())

    def test_a_prefix_that_is_not_a_label_family_refuses_every_label(self) -> None:
        for prefix in ("", ".", "local"):
            with self.subTest(prefix=prefix):
                self.kit = fx.make_kit(self)
                self.put_plist(LABEL)
                code = self.switch(LABEL, on=False, prefix=prefix)
                self.assertEqual(code, mk_switch.EXIT_CANNOT)
                self.assertEqual(self.kit.switch_calls, [])
                self.assertIn("is not a label family", self.first_line())


class SwitchOwnTest(unittest.TestCase):
    """switch_own: the app's own agent, kept loaded when switched off."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label

    def switch(self, *, on: bool) -> int:
        """Switch the app's own agent as the invented tool."""
        return mk_switch.switch_own(self.kit.host, self.kit.layout, tool=TOOL, on=on)

    def test_off_keeps_the_agent_loaded(self) -> None:
        self.assertEqual(self.switch(on=False), 0)
        self.assertIn(self.label, self.kit.disabled)
        self.assertIn(self.label, self.kit.launchd.loaded)
        self.assertEqual(self.kit.out.getvalue(), f"{TOOL}: switched off\n")

    def test_on_switches_the_agent_on(self) -> None:
        self.kit.disabled.add(self.label)
        self.assertEqual(self.switch(on=True), 0)
        self.assertNotIn(self.label, self.kit.disabled)
        self.assertEqual(self.kit.out.getvalue(), f"{TOOL}: switched on\n")

    def test_a_failure_is_one_could_not_line_and_exit_2(self) -> None:
        self.kit.failing.add("enable")
        self.assertEqual(self.switch(on=True), mk_switch.EXIT_CANNOT)
        self.assertTrue(
            self.kit.out.getvalue().startswith(f"{TOOL}: could not switch on: ")
        )


class ReportUnbuiltTest(unittest.TestCase):
    """report_unbuilt: with no host, the outcome goes to this process's own streams."""

    def test_the_could_not_line_goes_to_stdout_and_the_error_to_stderr(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mk_switch.report_unbuilt(
                tool=TOOL, on=True, error=OSError("no launchctl")
            )
        self.assertEqual(code, mk_switch.EXIT_CANNOT)
        self.assertEqual(out.getvalue(), f"{TOOL}: could not switch on: no launchctl\n")
        self.assertEqual(err.getvalue(), "ERROR: no launchctl\n")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
