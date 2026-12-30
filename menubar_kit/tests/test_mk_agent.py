"""mk_agent: install's refusals, its order of steps, its agent, the switch, and uninstall.

Every tool and launchd are fakes from `_mk_fixtures`, the home is a temporary folder,
and the order of steps is read from the one log the fakes share. Nothing here reaches
the real launchd, the real ~/Library, or a real signing identity.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import plistlib
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import atomic_write  # noqa: E402 - on sys.path once _mk_fixtures is imported
import launchd_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The bytes an earlier install left as the app's executable.
OLD_BYTES = b"the earlier install\n"
#: The swap itself, kept before each test logs it.
REAL_SWAP = mk_agent.swap_in
#: The settings document an install writes, invented.
SETTINGS = b'{"format": 1}\n'
#: The app's note for an install that stopped the old app and then failed.
STOPPED_NOTE = "Example is stopped until the next login or a re-run of install"


class AgentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting, and the swap logged."""

    _require_posix = True

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            REAL_SWAP(staged, final)

        patcher = mock.patch.object(mk_agent, "swap_in", logged_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def spec(self, **environment: str) -> mk_agent.AppInstall:
        """The app's install input, with `environment` for the agent."""
        return mk_agent.AppInstall(
            settings=SETTINGS, environment=environment, stopped_note=STOPPED_NOTE
        )

    def install(self, **environment: str) -> int:
        """Run install against the kit."""
        if self._require_posix and sys.platform == "win32":
            self.skipTest("install_app requires POSIX private folders")
        return mk_agent.install_app(
            self.kit.host, self.kit.layout, self.kit.package, self.spec(**environment)
        )

    def failing_swap(self) -> contextlib.AbstractContextManager[object]:
        """The swap, made to fail."""

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        return mock.patch.object(mk_agent, "swap_in", failing)


class InstallRefusalTest(AgentCase):
    """What install refuses, before anything is built."""

    _require_posix = False

    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        with self.assertRaises(mk_bundle.Refused) as caught:
            self.install()
        self.assertIn("linked git worktree", str(caught.exception))
        self.assertEqual(self.kit.log, ["git"])
        self.assertFalse(self.kit.paths.settings_file.exists())

    @unittest.skipIf(sys.platform == "win32", "install_app requires POSIX")
    def test_a_folder_outside_every_repository_may_install(self) -> None:
        self.kit.tools.repos.clear()
        self.assertEqual(self.install(), 0)

    @unittest.skipIf(sys.platform == "win32", "install_app requires POSIX")
    def test_no_signing_setting_falls_back_to_adhoc_with_warning(self) -> None:
        self.kit.paths.signing_config.unlink()
        self.assertEqual(self.install(), 0)
        (sign_call,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign_call[sign_call.index("--sign") + 1], "-")
        self.assertIn("ad-hoc", self.kit.err.getvalue())

    def test_a_malformed_signing_setting_is_refused_before_building(self) -> None:
        self.kit.paths.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(mk_bundle.Refused):
            self.install()
        self.assertNotIn("build", self.kit.log)

    def test_a_symlinked_settings_file_is_refused(self) -> None:
        # Writing through a planted link would replace a file outside the data folder.
        target = self.kit.home.parent / "outside.json"
        target.write_bytes(b"outside")
        link = self.kit.paths.settings_file
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        with self.assertRaises(mk_bundle.Refused) as caught:
            self.install()
        self.assertIn(str(link), str(caught.exception))
        self.assertNotIn("build", self.kit.log)
        self.assertNotIn("bootout", self.kit.log)
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), target.resolve())
        self.assertEqual(target.read_bytes(), b"outside")

    def test_a_folder_that_is_a_file_is_no_link(self) -> None:
        # A file where the data folder should be: no link, so the later steps fail.
        self.kit.paths.data_dir.parent.mkdir(parents=True)
        atomic_write.replace_text(self.kit.paths.data_dir, "a file, not a folder")
        with self.assertRaises(mk_bundle.BuildFailed):
            self.install()


class InstallOrderTest(AgentCase):
    """install builds, signs, verifies, writes the plist, stops, swaps, and loads."""

    def test_a_first_install_has_no_agent_to_stop(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "swap",
                "lsregister -f Example.app",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)
        self.assertIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)

    def test_an_upgrade_stops_the_old_agent_before_the_swap(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "bootout",
                "swap",
                "lsregister -f Example.app",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)

    def test_the_plist_is_written_before_the_old_agent_stops(self) -> None:
        self.kit.install_app()
        seen: list[bytes] = []
        answer = self.kit.host.launchctl.run

        def watched(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if argv[1] == "bootout" and not seen:
                seen.append(self.kit.paths.launch_agent_plist.read_bytes())
            return answer(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=watched)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        self.install()
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            plistlib.loads(seen[0])["Label"], self.kit.layout.launchd_label
        )

    def test_the_verify_is_strict_and_on_the_staged_bundle(self) -> None:
        self.install()
        (verify,) = [
            call
            for call in self.kit.tools.calls
            if call[:2] == ["codesign", "--verify"]
        ]
        self.assertEqual(
            verify[:4], ["codesign", "--verify", "--strict", "--verbose=2"]
        )
        self.assertEqual(Path(verify[4]).parent.name, f".staging-{fx.PID}")

    def test_the_swap_leaves_no_staging_or_old_bundle_behind(self) -> None:
        self.kit.install_app()
        self.install()
        names = sorted(path.name for path in self.kit.paths.data_dir.iterdir())
        # The scratch folder stays: it is SwiftPM's incremental build cache.
        self.assertEqual(names, [".scratch", "Example.app", "logs", "settings.json"])

    def test_the_settings_are_written_as_given_and_private(self) -> None:
        self.install()
        self.assertEqual(self.kit.paths.settings_file.read_bytes(), SETTINGS)
        mode = stat.S_IMODE(self.kit.paths.settings_file.stat().st_mode)
        self.assertEqual(mode, mk_agent.SETTINGS_MODE)
        self.assertEqual(mode, 0o600)

    def test_a_settings_file_outside_the_data_folder_gets_its_folder(self) -> None:
        # The settings folder is made privately before the old agent is stopped.
        self.kit.layout = dataclasses.replace(
            self.kit.layout, settings_file="Library/Other/example/settings.json"
        )
        self.kit.paths = self.kit.layout.paths(self.kit.home)
        self.kit.install_app()
        self.kit.paths.settings_file.unlink()
        self.kit.paths.settings_file.parent.rmdir()
        self.assertEqual(self.install(), 0)
        self.assertEqual(self.kit.paths.settings_file.read_bytes(), SETTINGS)
        folder = self.kit.paths.settings_file.parent
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_the_report_names_the_app_and_login(self) -> None:
        self.install()
        said = self.kit.out.getvalue()
        self.assertIn(str(self.kit.paths.app_bundle), said)
        self.assertIn("login", said)

    def test_the_identity_never_reaches_any_output(self) -> None:
        self.install()
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class AgentPlistTest(AgentCase):
    """The agent: the app at login, restarted after a crash, Quit staying quit."""

    def plist(self, **environment: str) -> dict[str, object]:
        """The installed agent's plist."""
        self.install(**environment)
        document: dict[str, object] = plistlib.loads(
            self.kit.paths.launch_agent_plist.read_bytes()
        )
        return document

    def test_it_runs_the_installed_apps_executable_alone(self) -> None:
        self.assertEqual(self.plist()["ProgramArguments"], [str(self.kit.executable())])

    def test_the_agent_names_its_own_app(self) -> None:
        # Login Items lists the tray under its own name, not the signing certificate's.
        self.assertEqual(
            self.plist()["AssociatedBundleIdentifiers"], [self.kit.layout.bundle_id]
        )

    def test_it_restarts_only_after_a_failure_with_the_throttle(self) -> None:
        plist = self.plist()
        self.assertEqual(plist["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(plist["ThrottleInterval"], 10)
        self.assertIs(plist["RunAtLoad"], True)

    def test_it_runs_as_an_interactive_job(self) -> None:
        # A menu people click must not get launchd's background resource limits.
        self.assertEqual(self.plist()["ProcessType"], "Interactive")

    def test_its_label_folder_logs_and_path_are_the_layouts(self) -> None:
        plist = self.plist()
        paths = self.kit.paths
        self.assertEqual(plist["Label"], "local.example.menubar")
        self.assertEqual(plist["WorkingDirectory"], str(paths.data_dir))
        self.assertEqual(plist["StandardOutPath"], str(paths.out_log))
        self.assertEqual(plist["StandardErrorPath"], str(paths.err_log))
        self.assertEqual(
            plist["EnvironmentVariables"],
            {
                "PATH": (
                    "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
                )
            },
        )
        self.assertTrue(paths.logs_dir.is_dir())

    def test_the_apps_environment_rides_beside_the_path(self) -> None:
        plist = self.plist(EXAMPLE_HOME="/invented/state")
        self.assertEqual(
            plist["EnvironmentVariables"],
            {"PATH": mk_agent.PATH_VALUE, "EXAMPLE_HOME": "/invented/state"},
        )

    def test_agent_plist_is_built_from_the_layout_and_paths(self) -> None:
        document = plistlib.loads(
            mk_agent.agent_plist(self.kit.layout, self.kit.paths, {})
        )
        self.assertEqual(document["Label"], self.kit.layout.launchd_label)
        self.assertEqual(
            document["EnvironmentVariables"], {"PATH": mk_agent.PATH_VALUE}
        )

    def test_extra_path_prepends_and_deduplicates_without_dropping_defaults(
        self,
    ) -> None:
        extra = ("/opt/custom/bin", "/opt/homebrew/bin", "/opt/custom/bin")
        spec = dataclasses.replace(self.spec(), extra_path=extra)
        document = plistlib.loads(
            mk_agent.agent_plist(
                self.kit.layout,
                self.kit.paths,
                spec.environment,
                extra_path=spec.extra_path,
            )
        )
        self.assertEqual(
            document["EnvironmentVariables"]["PATH"],
            f"/opt/custom/bin:{mk_agent.PATH_VALUE}",
        )

    def test_extra_path_refuses_invalid_entries(self) -> None:
        bad_entries = (
            "", "relative/bin", "/opt/a:/opt/b", "/opt/a\nb", "/opt/a\rb",
            "/opt/a\0b", "/opt/a\x01b", "/opt/a\x7fb", "/opt/a\u202eb", "/opt/a\ufffeb",
        )  # fmt: skip
        for bad in bad_entries:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dataclasses.replace(self.spec(), extra_path=(bad,))
            with self.subTest(plist_bad=bad), self.assertRaises(ValueError):
                mk_agent.agent_plist(
                    self.kit.layout, self.kit.paths, {}, extra_path=(bad,)
                )
        for bare in ("/", b"/"):
            with self.subTest(bare=bare), self.assertRaises(ValueError):
                mk_agent.build_agent_path(bare)  # type: ignore[arg-type]
            with self.subTest(plist_bare=bare), self.assertRaises(ValueError):
                mk_agent.agent_plist(
                    self.kit.layout,
                    self.kit.paths,
                    {},
                    extra_path=bare,  # type: ignore[arg-type]
                )

    def test_launchctl_is_called_by_absolute_path(self) -> None:
        calls: list[str] = []
        answer = self.kit.host.launchctl.run

        def watched(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            calls.append(argv[0])
            return answer(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=watched)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        self.install()
        self.assertEqual(set(calls), {"/bin/launchctl"})


class InstallFailureTest(AgentCase):
    """A failure partway leaves the running app untouched, or is one clean error."""

    def test_an_unexpected_launchd_answer_stops_before_the_swap(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.kit.launchd.unknown.add(self.kit.layout.launchd_label)
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn("left untouched", str(caught.exception))
        self.assertNotIn("swap", self.kit.log)
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_failed_build_leaves_the_old_app_and_no_staging_folder(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.kit.tools.build_rc = 1
        with self.assertRaises(mk_bundle.BuildFailed):
            self.install()
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)
        self.assertNotIn("bootout", self.kit.log)
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_staging_folder_this_pid_left_is_replaced(self) -> None:
        leftover = self.kit.paths.data_dir / f".staging-{fx.PID}" / "junk"
        leftover.mkdir(parents=True)
        self.assertEqual(self.install(), 0)
        self.assertFalse(leftover.exists())

    @unittest.skipIf(sys.platform == "win32", "install_app requires POSIX")
    def test_a_symlinked_staging_path_is_refused(self) -> None:
        (target := self.kit.home.parent / "outside-staging").mkdir()
        (sentinel := target / "keep.txt").write_bytes(b"keep")
        self.kit.paths.data_dir.mkdir(parents=True, exist_ok=True)
        (staging := self.kit.paths.data_dir / f".staging-{fx.PID}").symlink_to(target)
        with self.assertRaisesRegex(mk_bundle.Refused, "symlinked staging path"):
            self.install()
        state = (staging.is_symlink(), staging.resolve(), sentinel.read_bytes())
        self.assertEqual(state, (True, target.resolve(), b"keep"))
        self.assertNotIn("build", self.kit.log)

    def test_a_dead_installs_staging_folder_is_swept(self) -> None:
        dead = self.kit.paths.data_dir / f".staging-{fx.DEAD_PID}"
        dead.mkdir(parents=True)
        self.install()
        self.assertFalse(dead.exists())

    def test_a_swap_that_fails_keeps_the_old_app(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        with self.failing_swap(), self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("could not swap", str(caught.exception))
        self.assertIn(STOPPED_NOTE, str(caught.exception))
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)

    def test_a_first_install_that_fails_stopped_nothing(self) -> None:
        with self.failing_swap(), self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.install()
        self.assertNotIn(STOPPED_NOTE, str(caught.exception))

    def test_an_old_app_that_cannot_be_removed_is_a_warning(self) -> None:
        self.kit.install_app()
        real_rmtree = mk_agent.shutil.rmtree
        calls: list[Path] = []

        def first_fails(path: str | os.PathLike[str], **kwargs: object) -> None:
            calls.append(Path(path))
            if len(calls) == 1 and not kwargs:
                raise OSError("invented")
            real_rmtree(path, ignore_errors=True)

        with mock.patch.object(mk_agent.shutil, "rmtree", first_fails):
            self.assertEqual(self.install(), 0)
        self.assertIn("WARNING", self.kit.err.getvalue())

    def test_a_settings_write_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        real_replace = mk_agent.atomic_write.replace_bytes

        def settings_fail(path: Path, data: bytes, *, mode: int) -> None:
            if path == self.kit.paths.settings_file:
                raise OSError("invented")
            real_replace(path, data, mode=mode)

        with (
            mock.patch.object(mk_agent.atomic_write, "replace_bytes", settings_fail),
            self.assertRaises(mk_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertIn("install failed: OSError", str(caught.exception))
        self.assertIn(STOPPED_NOTE, str(caught.exception))

    def test_a_plist_that_cannot_be_written_stops_nothing(self) -> None:
        self.kit.install_app()
        with (
            mock.patch.object(
                mk_agent.atomic_write, "replace_bytes", side_effect=OSError("invented")
            ),
            self.assertRaises(mk_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertNotIn(STOPPED_NOTE, str(caught.exception))
        self.assertNotIn("bootout", self.kit.log)

    def test_a_load_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        self.kit.launchd.on_bootstrap = lambda: self.kit.launchd.loaded.discard(
            self.kit.layout.launchd_label
        )
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn(STOPPED_NOTE, str(caught.exception))
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)

    def test_a_file_system_failure_is_one_build_failure(self) -> None:
        self.kit.paths.data_dir.parent.mkdir(parents=True)
        atomic_write.replace_text(self.kit.paths.data_dir, "a file, not a folder")
        with self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("install failed", str(caught.exception))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
