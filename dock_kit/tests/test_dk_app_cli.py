"""dock_kit.main's app modes: install-app and uninstall-app, and their two options.

Also install-quick-action's menu image, drawn by the same host's Inkscape, and its
refresh of the Services cache. Every run hands main signed_app's scripted host
(``_dk_app_fixtures``) through ``app_host``, the kit's fake seams, and the same temporary
home, so nothing is built, signed, registered, drawn, refreshed, or written outside the
temporary folder.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, make_app_kit  # noqa: E402
from _dk_seams import FakeNotifier, FakeTool, fake_seams  # noqa: E402
import dock_kit  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_cli_modes  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_quick_action  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_app_fixtures is imported

_PROG = "example_entry.py"
#: An installing shell's PATH, invented.
_INSTALL_PATH = "/opt/x:/usr/bin"


class Recorder(FakeNotifier):
    """The kit's runner seam, recording every argv whole; exits *code* or raises *error*."""

    def __init__(self, code: int = 0, error: Exception | None = None) -> None:
        super().__init__(code)
        self.argvs: list[list[str]] = []
        self.error = error

    def __call__(self, argv: Sequence[str]) -> int:
        self.argvs.append(list(argv))
        if self.error is not None:
            raise self.error
        return super().__call__(argv)


class AppCliCase(unittest.TestCase):
    """main run on the scripted host, its streams kept."""

    def setUp(self) -> None:
        self.enterContext(mock.patch.object(dk_spool, "is_win32", return_value=False))
        self.kit: AppKit = make_app_kit(self)
        self.runner = Recorder()
        self.out = ""
        self.err = ""

    def run_cli(self, *argv: str) -> int:
        """Run main with *argv* on the kit's host, home and fake seams."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dock_kit.main(
                list(argv),
                prog=_PROG,
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
                home=self.kit.base.home,
                seams=fake_seams(FakeTool(), self.runner),
                app_host=lambda _entry: self.kit.host,
            )
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def usage_error(self, *argv: str) -> str:
        """The stderr of a run argparse refuses, after checking it exits 2."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            dock_kit.main(
                list(argv),
                prog=_PROG,
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
            )
        self.assertEqual(caught.exception.code, 2)
        return err.getvalue()

    def settings(self) -> dict[str, object]:
        """The installed app's baked settings."""
        path = self.kit.installed() / "Contents" / "Resources" / "dock-app.json"
        return dict(json.loads(path.read_text(encoding="utf-8")))


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class InstallAppModeTest(AppCliCase):
    """--mode install-app installs; the signing setting defaults under the home."""

    def test_install_with_the_default_signing_setting(self) -> None:
        self.assertEqual(self.run_cli("--mode", "install-app"), 0)
        self.assertIn(f"installed {self.kit.installed()}", self.kit.base.out.getvalue())
        self.assertEqual(self.settings()["interpreter"], sys.executable)

    def test_a_named_signing_setting(self) -> None:
        moved = self.kit.base.home / "signing-elsewhere.toml"
        self.kit.signing_config.rename(moved)
        self.assertEqual(
            self.run_cli("--mode", "install-app", "--signing-config", str(moved)), 0
        )

    def test_python_with_an_empty_role_names_the_interpreter(self) -> None:
        code = self.run_cli("--mode", "install-app", "--python", f"={sys.executable}")
        self.assertEqual(code, 0)
        self.assertEqual(self.settings()["interpreter"], sys.executable)

    def test_a_python_value_without_a_role_is_refused(self) -> None:
        code = self.run_cli("--mode", "install-app", "--python", sys.executable)
        self.assertEqual(code, 2)
        self.assertIn("<role>=<path>", self.kit.base.err.getvalue())

    def test_a_python_role_given_twice_is_refused(self) -> None:
        code = self.run_cli(
            "--mode",
            "install-app",
            "--python",
            f"={sys.executable}",
            "--python",
            f"={sys.executable}",
        )
        self.assertEqual(code, 2)
        self.assertIn("more than once", self.kit.base.err.getvalue())

    def test_a_python_role_that_is_not_a_role_is_refused(self) -> None:
        code = self.run_cli(
            "--mode", "install-app", "--python", f"Bad Role={sys.executable}"
        )
        self.assertEqual(code, 2)
        self.assertIn("not a role", self.kit.base.err.getvalue())

    def test_a_failed_build_exits_1(self) -> None:
        self.kit.base.tools.build_rc = 1
        self.assertEqual(self.run_cli("--mode", "install-app"), 1)
        self.assertIn("swift build failed", self.kit.base.err.getvalue())

    def test_without_signed_app_the_mode_could_not_run(self) -> None:
        with mock.patch.dict(sys.modules, {"dk_app_install": None}):
            self.assertEqual(self.run_cli("--mode", "install-app"), 2)
        self.assertIn("could not run: the app modes need signed_app", self.err)


class UninstallAppModeTest(AppCliCase):
    """--mode uninstall-app removes the app and its two files."""

    def test_without_signed_app_the_mode_could_not_run(self) -> None:
        with mock.patch.dict(sys.modules, {"dk_app_install": None}):
            self.assertEqual(self.run_cli("--mode", "uninstall-app"), 2)
        self.assertIn("could not run: the app modes need signed_app", self.err)

    @unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
    def test_uninstall_after_install(self) -> None:
        self.assertEqual(self.run_cli("--mode", "install-app"), 0)
        self.assertEqual(self.run_cli("--mode", "status-app"), 0)
        self.assertEqual(self.run_cli("--mode", "status-app", "--format", "json"), 0)
        self.assertEqual(json.loads(self.out)["verdict"], "healthy")
        self.assertEqual(self.run_cli("--mode", "uninstall-app"), 0)
        self.assertEqual(self.run_cli("--mode", "status-app"), 1)
        self.assertFalse(self.kit.installed().exists())
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class InstallPathTest(AppCliCase):
    """Both installs take the installing shell's PATH from one helper."""

    def script_line(self) -> str:
        """The installed Quick Action's Run Shell Script line."""
        bundle = dk_quick_action.workflow_path(self.kit.manifest, self.kit.base.home)
        document = plistlib.loads((bundle / dk_quick_action.DOCUMENT).read_bytes())
        (step,) = document["actions"]
        line: str = step["action"]["ActionParameters"]["COMMAND_STRING"]
        return line

    def test_install_path_env_is_none_for_an_empty_path(self) -> None:
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIsNone(dk_cli_modes.install_path_env())

    def test_install_path_env_is_none_for_an_unset_path(self) -> None:
        with mock.patch.dict(os.environ, clear=True):
            self.assertIsNone(dk_cli_modes.install_path_env())

    def test_install_path_env_is_the_shell_path(self) -> None:
        with mock.patch.dict(os.environ, {"PATH": _INSTALL_PATH}):
            self.assertEqual(dk_cli_modes.install_path_env(), _INSTALL_PATH)

    def test_both_installs_take_path_from_one_helper(self) -> None:
        helper = mock.patch.object(
            dk_cli_modes, "install_path_env", return_value=_INSTALL_PATH
        )
        with helper:
            self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
            self.assertEqual(self.run_cli("--mode", "install-app"), 0)
        self.assertTrue(self.script_line().startswith(f"PATH={_INSTALL_PATH} "))
        self.assertEqual(self.settings()["path"], _INSTALL_PATH)


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class QuickActionMenuImageTest(AppCliCase):
    """install-quick-action draws the manifest's menu icon, or keeps the system icon."""

    def name_menu_icon(self) -> None:
        """Give the sample's app section a menu icon: its small drawing."""
        path = self.kit.manifest_path
        document = json.loads(path.read_text(encoding="utf-8"))
        document["app"]["menu_icon"] = document["app"]["small_icon"]
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    def bundle(self) -> Path:
        """The installed Quick Action bundle."""
        manifest = dk_manifest.load_manifest(self.kit.manifest_path)
        return dk_quick_action.workflow_path(manifest, self.kit.base.home)

    def service(self) -> dict[str, Any]:
        """The installed bundle's one service entry."""
        info = plistlib.loads((self.bundle() / dk_quick_action.INFO_PLIST).read_bytes())
        (service,) = info["NSServices"]
        return dict(service)

    def menu_renders(self) -> list[list[str]]:
        """The Inkscape calls drawing the menu image: the 36-pixel ones."""
        return [call for call in self.kit.icons.calls if "--export-width=36" in call]

    def assert_system_icon_kept(self) -> None:
        """Installed, exit 0, the reason on stderr, the system icon and no image."""
        self.assertIn("menu image not drawn (", self.err)
        self.assertIn("); the Quick Action keeps the system icon\n", self.err)
        self.assertEqual(self.service()["NSIconName"], "NSActionTemplate")
        self.assertFalse((self.bundle() / dk_quick_action.CUSTOM_IMAGE_FILE).exists())

    def test_install_quick_action_draws_the_menu_icon(self) -> None:
        self.name_menu_icon()
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        (render,) = self.menu_renders()
        self.assertIn("--export-height=36", render)
        self.assertTrue(render[1].endswith("app-icon-small.svg"))
        image = self.bundle() / dk_quick_action.CUSTOM_IMAGE_FILE
        self.assertEqual(image.read_bytes(), b"inkscape output\n")
        self.assertEqual(self.service()["NSIconName"], "workflowCustomImageTemplate")

    def test_the_render_s_folder_is_removed(self) -> None:
        self.name_menu_icon()
        self.run_cli("--mode", "install-quick-action")
        (render,) = self.menu_renders()
        drawn = Path(render[-1].removeprefix("--export-filename="))
        self.assertFalse(drawn.parent.exists())

    def test_without_a_menu_icon_nothing_is_drawn(self) -> None:
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertEqual(self.menu_renders(), [])
        self.assertEqual(self.service()["NSIconName"], "NSActionTemplate")

    def test_install_quick_action_keeps_the_system_icon_when_drawing_fails(
        self,
    ) -> None:
        self.name_menu_icon()
        failing = mock.patch(
            "app_icon.render_png", side_effect=OSError("invented failure")
        )
        with failing:
            self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assert_system_icon_kept()
        self.assertIn("(invented failure)", self.err)

    def test_a_failed_render_keeps_the_system_icon(self) -> None:
        self.name_menu_icon()
        self.kit.icons.fail("inkscape")
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assert_system_icon_kept()
        self.assertIn("inkscape failed", self.err)

    def test_without_signed_app_the_system_icon_stays(self) -> None:
        self.name_menu_icon()
        with mock.patch.dict(sys.modules, {"app_icon": None}):
            self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assert_system_icon_kept()


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class QuickActionAppIconTest(AppCliCase):
    """install-quick-action gives the installed bundle the app's icon, or warns."""

    def bundle(self) -> Path:
        """The installed Quick Action bundle."""
        return dk_quick_action.workflow_path(self.kit.manifest, self.kit.base.home)

    def set_icon_calls(self) -> list[list[str]]:
        """Every osascript argv the runner was handed."""
        return [argv for argv in self.runner.argvs if argv[0] == "/usr/bin/osascript"]

    def test_the_installed_bundle_is_given_the_app_icon(self) -> None:
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        (argv,) = self.set_icon_calls()
        self.assertEqual(argv[-1], str(self.bundle()))
        self.assertEqual(Path(argv[-2]).name, "AppIcon.icns")
        self.assertNotIn("icon not set", self.err)

    def test_the_icon_is_set_after_the_bundle_is_in_and_before_the_refresh(
        self,
    ) -> None:
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertEqual(
            [Path(argv[0]).name for argv in self.runner.argvs], ["osascript", "pbs"]
        )

    def test_a_reinstall_sets_it_again(self) -> None:
        self.run_cli("--mode", "install-quick-action")
        self.run_cli("--mode", "install-quick-action")
        self.assertEqual(len(self.set_icon_calls()), 2)

    def test_a_failed_set_warns_and_still_installs(self) -> None:
        self.runner = Recorder(code=1)
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertIn(
            "Quick Action icon not set (osascript exited 1); the Quick Actions list"
            " shows Automator's icon\n",
            self.err,
        )
        self.assertTrue(self.bundle().is_dir())
        self.assertIn(f"installed {self.bundle()}", self.out)


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class ServicesRefreshTest(AppCliCase):
    """install-quick-action ends by refreshing the Services cache, never failing on it."""

    def test_install_quick_action_refreshes_the_services_cache(self) -> None:
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertEqual(
            self.runner.argvs[-1], ["/System/Library/CoreServices/pbs", "-update"]
        )
        self.assertNotIn("not refreshed", self.err)

    def test_a_failed_refresh_says_so_and_still_installs(self) -> None:
        for runner in (
            Recorder(code=1),
            Recorder(error=OSError("invented")),
            Recorder(error=subprocess.TimeoutExpired("pbs", 10)),
        ):
            with self.subTest(runner=runner.error or "exit 1"):
                self.runner = runner
                self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
                self.assertIn(
                    "the Services menu was not refreshed; log out and in to see "
                    "the change\n",
                    self.err,
                )
                self.assertTrue(self.bundle().is_dir())

    def bundle(self) -> Path:
        """The installed Quick Action bundle."""
        return dk_quick_action.workflow_path(self.kit.manifest, self.kit.base.home)

    def test_uninstall_does_not_refresh(self) -> None:
        self.run_cli("--mode", "install-quick-action")
        self.runner.argvs.clear()
        self.assertEqual(self.run_cli("--mode", "uninstall-quick-action"), 0)
        self.assertEqual(self.runner.argvs, [])


class AppOptionsTest(AppCliCase):
    """--python and --signing-config go with install-app only."""

    def test_python_beside_another_mode_is_a_usage_error(self) -> None:
        for mode in ("status", "uninstall-app"):
            with self.subTest(mode=mode):
                message = self.usage_error("--mode", mode, "--python", "=/x")
                self.assertIn("--python goes with --mode install-app only", message)

    def test_signing_config_beside_another_mode_is_a_usage_error(self) -> None:
        message = self.usage_error("--mode", "drain", "--signing-config", "/x.toml")
        self.assertIn(
            "--signing-config goes with --mode build-portable or install-app only",
            message,
        )

    def test_help_lists_the_app_modes_and_options(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            dock_kit.main(
                ["--help"],
                prog=_PROG,
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
            )
        for word in ("install-app", "uninstall-app", "--python", "--signing-config"):
            self.assertIn(word, out.getvalue())
        self.assertIn("~/.config/swift_gate/signing.toml", out.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
