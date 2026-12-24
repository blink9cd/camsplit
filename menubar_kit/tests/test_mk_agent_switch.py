"""mk_agent's switch and uninstall: the agent on, the app started, and the agent removed.

Every tool and launchd are fakes from `_mk_fixtures`, and the home is a temporary folder.
Nothing here reaches the real launchd or the real ~/Library.
"""

from __future__ import annotations

import dataclasses
import plistlib
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported


class AgentCase(unittest.TestCase):
    """A fresh kit per test."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)


class SwitchOnTest(AgentCase):
    """switch_on: the agent on, and the app started when it was loaded but stopped."""

    def setUp(self) -> None:
        super().setUp()
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label

    def switch_on(self) -> None:
        """Switch the kit's agent on."""
        mk_agent.switch_on(self.kit.host, self.label, self.kit.paths.launch_agent_plist)

    def test_a_fresh_load_starts_the_app_itself(self) -> None:
        self.kit.disabled.add(self.label)
        self.kit.launchd.loaded.clear()
        self.switch_on()
        self.assertNotIn(self.label, self.kit.disabled)
        self.assertIn(self.label, self.kit.launchd.loaded)
        # RunAtLoad starts the app: no kickstart.
        self.assertEqual(self.kit.kickstarts, [])

    def test_an_app_that_switched_itself_off_and_quit_is_kickstarted(self) -> None:
        # Off left the agent loaded and the app exited 0: enable's load is skipped, so
        # only a kickstart brings the app back in this login.
        self.kit.disabled.add(self.label)
        self.kit.print_text = fx.PRINT_QUIT
        self.switch_on()
        self.assertEqual(
            self.kit.kickstarts, [launchd_agent.kickstart_argv(fx.UID, self.label)]
        )
        self.assertEqual(self.kit.print_text, fx.PRINT_RUNNING)

    def test_a_running_app_needs_no_kickstart(self) -> None:
        self.kit.disabled.add(self.label)
        self.switch_on()
        self.assertEqual(self.kit.kickstarts, [])

    def test_a_kickstart_that_times_out_is_judged_by_the_running_read(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = subprocess.TimeoutExpired(["launchctl"], 10.0)
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.switch_on()
        self.assertEqual(len(self.kit.kickstarts), 1)
        self.assertEqual(
            str(caught.exception),
            f"{self.label}: switched on, but the app was not confirmed running "
            f"within {mk_agent.RUNNING_DEADLINE_S:g} s",
        )

    def test_an_app_that_never_starts_after_the_kickstart_is_an_error(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = fx.PRINT_FAILED
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.switch_on()
        self.assertIn("not confirmed running", str(caught.exception))

    def test_a_failed_switch_is_a_launchd_error(self) -> None:
        self.kit.failing.add("enable")
        with self.assertRaises(launchd_agent.LaunchdError):
            self.switch_on()


class UninstallTest(AgentCase):
    """uninstall unloads the agent and removes its plist; the app and settings stay."""

    def test_uninstall_keeps_the_app_and_the_settings(self) -> None:
        self.kit.layout = dataclasses.replace(self.kit.layout, app_dir="Applications")
        self.kit.paths = self.kit.layout.paths(self.kit.home)
        self.kit.install_app()
        mk_agent.uninstall_app(self.kit.host, self.kit.layout)
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertTrue(self.kit.executable().is_file())
        self.assertTrue(self.kit.paths.settings_file.is_file())
        self.assertIn(
            f"kept the app in {self.kit.paths.app_dir} and its settings in "
            f"{self.kit.paths.data_dir}",
            self.kit.out.getvalue(),
        )


class RetireOnInstallTest(AgentCase):
    """An install naming retired bundles removes this app's earlier folder after loading."""

    @unittest.skipIf(sys.platform == "win32", "install_app requires POSIX")
    def test_the_earlier_folder_goes_once_the_new_app_is_loaded(self) -> None:
        self.kit.write_identity()
        old = self.kit.layout.paths(self.kit.host.home).data_dir / "Example"
        (old / "Contents").mkdir(parents=True)
        (old / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        request = mk_agent.AppInstall(
            settings=b'{"format": 1}\n',
            environment={},
            stopped_note="Example is stopped",
            retired_bundles=("Example",),
        )
        code = mk_agent.install_app(
            self.kit.host, self.kit.layout, self.kit.package, request
        )
        self.assertEqual(code, 0)
        self.assertFalse(old.exists())
        out = self.kit.out.getvalue()
        self.assertLess(out.index("removed the earlier app"), out.index("installed "))

    def test_a_retired_name_that_is_not_plain_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "retired"):
            mk_agent.AppInstall(
                settings=b'{"format": 1}\n',
                environment={},
                stopped_note="Example is stopped",
                retired_bundles=("../x",),
            )

    def test_uninstall_without_an_install_is_quiet_success(self) -> None:
        mk_agent.uninstall_app(self.kit.host, self.kit.layout)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


@unittest.skipIf(sys.platform == "win32", "install_app requires POSIX private folders")
class AppLocationTest(AgentCase):
    """install into an app folder: folder check, registration, and legacy retirement."""

    def setUp(self) -> None:
        super().setUp()
        self.kit.write_identity()
        self.kit.layout = dataclasses.replace(self.kit.layout, app_dir="Applications")
        self.kit.paths = self.kit.layout.paths(self.kit.home)
        real_swap = mk_agent.swap_in

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            real_swap(staged, final)

        patcher = mock.patch.object(mk_agent, "swap_in", logged_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _install(self) -> int:
        request = mk_agent.AppInstall(
            settings=b'{"format": 1}\n',
            environment={},
            stopped_note="Example is stopped",
        )
        return mk_agent.install_app(
            self.kit.host, self.kit.layout, self.kit.package, request
        )

    def _write_legacy(self) -> Path:
        legacy = self.kit.paths.legacy_bundle
        (legacy / "Contents").mkdir(parents=True, exist_ok=True)
        (legacy / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        return legacy

    def test_bundle_lands_in_app_dir_and_registers_after_swap(self) -> None:
        self.assertEqual(self._install(), 0)
        self.assertEqual(
            self.kit.paths.app_bundle, self.kit.home / "Applications" / "Example.app"
        )
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)
        swap_at = self.kit.log.index("swap")
        self.assertEqual(self.kit.log[swap_at + 1], "lsregister -f Example.app")

    def test_make_private_is_never_called_on_the_app_folder(self) -> None:
        apps = self.kit.paths.app_dir
        apps.mkdir(mode=0o755)
        apps.chmod(0o755)
        self.assertEqual(self._install(), 0)
        self.assertEqual(stat.S_IMODE(apps.stat().st_mode), 0o755)

    def test_a_free_legacy_copy_is_retired_and_reported(self) -> None:
        legacy = self._write_legacy()
        self.assertEqual(self._install(), 0)
        self.assertFalse(legacy.exists())
        self.assertIn("lsregister -u Example.app", self.kit.log)
        self.assertIn(f"retired the earlier copy at {legacy}", self.kit.out.getvalue())

    def test_a_legacy_copy_named_by_another_plist_is_kept_and_reported(self) -> None:
        legacy = self._write_legacy()
        agents = self.kit.paths.launch_agents_dir
        agents.mkdir(parents=True, exist_ok=True)
        other = agents / "local.other.agent.plist"
        other.write_bytes(
            plistlib.dumps(
                {
                    "Label": "local.other.agent",
                    "ProgramArguments": [
                        str(legacy / "Contents/MacOS/example-menubar")
                    ],
                }
            )
        )
        self.assertEqual(self._install(), 0)
        self.assertTrue(legacy.exists())
        self.assertIn("NOTE: kept the earlier copy:", self.kit.out.getvalue())

    def test_an_unsafe_app_folder_refuses_before_building(self) -> None:
        self.kit.install_app()
        old_bytes = b"the earlier install\n"
        self.kit.executable().write_bytes(old_bytes)
        self.kit.paths.app_dir.chmod(0o775)
        with self.assertRaises(mk_bundle.Refused):
            self._install()
        self.assertNotIn("build", self.kit.log)
        self.assertEqual(self.kit.executable().read_bytes(), old_bytes)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
