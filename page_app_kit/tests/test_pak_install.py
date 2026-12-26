"""pak_install: build, sign, place and register a page app through signed_app; remove it.

Every test runs against signed_app's scripted host (``_pak_fixtures``): swift, codesign,
git, lsregister, inkscape, sips, iconutil and the interpreter probe are fakes, and the home
and its Applications folder are temporary. Nothing is built, signed, registered with
LaunchServices, or written outside the temporary folder.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    FAKE_IDENTITY,
    InstallKit,
    done,
    make_install_kit,
)
import app_bundle  # noqa: E402 - on sys.path once _pak_fixtures is imported
import app_icon  # noqa: E402 - on sys.path once _pak_fixtures is imported
import app_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import app_location  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
from app_bundle import BuildFailed, Refused  # noqa: E402

_POSIX_INSTALL = "install_app requires POSIX private folders"

#: The signed_app steps install takes, in the order it must take them.
_SEQUENCE = (
    (app_install, "refuse_linked_worktree"),
    (app_bundle, "read_identity"),
    (app_location, "require_app_folder"),
    (app_bundle, "swift_build"),
    (app_icon, "build_icns"),
    (app_bundle, "info_plist"),
    (app_bundle, "assemble"),
    (app_bundle, "sign_bundle"),
    (app_install, "swap_in"),
    (app_location, "register"),
)


@contextmanager
def recorded(calls: list[tuple[str, dict[str, Any]]]) -> Iterator[None]:
    """Each `_SEQUENCE` step, still run, with its name and keywords logged to *calls*."""
    with ExitStack() as stack:
        for module, name in _SEQUENCE:
            original = getattr(module, name)

            def step(
                *args: Any, _name: str = name, _real: Any = original, **kwargs: Any
            ) -> Any:
                calls.append((_name, kwargs))
                return _real(*args, **kwargs)

            stack.enter_context(mock.patch.object(module, name, step))
        yield


class InstallCase(unittest.TestCase):
    """A scripted host with the invented client; `install` runs install_app on it."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)

    def install(self, *, dry_bundle: Path | None = None) -> Path:
        """Install the client's app with the kit's interpreter; the bundle's path."""
        return pak_install.install_app(
            self.kit.manifest(),
            self.kit.python,
            self.kit.signing_config,
            self.kit.host,
            dry_bundle=dry_bundle,
        )

    def refused(self) -> str:
        """The Refused message installing raises."""
        with self.assertRaises(Refused) as caught:
            self.install()
        return str(caught.exception)

    def failed(self) -> str:
        """The BuildFailed message installing raises."""
        with self.assertRaises(BuildFailed) as caught:
            self.install()
        return str(caught.exception)

    def info(self, bundle: Path) -> dict[str, object]:
        """*bundle*'s Info.plist."""
        return dict(plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes()))

    def fake_bundle(self, path: Path, bundle_id: str) -> None:
        """A bundle folder at *path* whose Info.plist names *bundle_id*."""
        (path / "Contents").mkdir(parents=True)
        (path / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id})
        )


@unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
class SequenceTest(InstallCase):
    """The signed_app steps, in order, with the Dock app's settings."""

    def test_install_calls_the_signed_app_sequence_in_order(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []
        with recorded(calls):
            self.install()
        self.assertEqual([name for name, _ in calls], [name for _, name in _SEQUENCE])

    def test_the_app_is_a_dock_app_with_a_hardened_runtime(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []
        with recorded(calls):
            self.install()
        keywords = dict(calls)
        self.assertIs(keywords["info_plist"]["ui_element"], False)
        self.assertIs(keywords["sign_bundle"]["hardened_runtime"], True)

    def test_the_build_targets_the_kits_own_app_package(self) -> None:
        self.install()
        (build, *_) = [argv for argv in self.kit.base.tools.calls if argv[0] == "swift"]
        package = Path(build[build.index("--package-path") + 1])
        self.assertEqual(
            package, Path(pak_install.__file__).resolve().parents[1] / "app"
        )
        self.assertEqual(pak_install.APP_PACKAGE, package)

    def test_the_logged_steps_run_build_sign_register_then_confirm(self) -> None:
        self.install()
        steps = [step for step in self.kit.log if step != "git"]
        self.assertEqual(
            steps,
            ["build", "sign", "verify", "lsregister -f Example Pages.app", "verify"],
        )

    def test_the_identity_never_reaches_the_output(self) -> None:
        self.install()
        self.assertNotIn(FAKE_IDENTITY, self.kit.output())


@unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
class BundleTest(InstallCase):
    """The installed bundle: where it lands, its plist and its resources."""

    def test_the_app_lands_in_the_home_applications_folder(self) -> None:
        installed = self.install()
        self.assertEqual(installed, self.kit.installed())
        self.assertTrue((installed / "Contents" / "MacOS" / "page-app").is_file())

    def test_the_plist_names_the_app_and_omits_the_menu_bar_key(self) -> None:
        info = self.info(self.install())
        self.assertNotIn("LSUIElement", info)
        self.assertEqual(info["CFBundleIdentifier"], "local.pageappkit.example-pages")
        self.assertEqual(info["CFBundleDisplayName"], "Example Pages")
        self.assertEqual(info["CFBundleIconFile"], app_icon.ICON_FILE_KEY)

    def test_the_resources_hold_the_settings_the_web_root_and_the_icon(self) -> None:
        resources = self.install() / "Contents" / "Resources"
        self.assertTrue((resources / "page-app.json").is_file())
        self.assertTrue((resources / "web" / "index.html").is_file())
        self.assertTrue((resources / app_icon.ICNS_NAME).is_file())

    def test_the_settings_are_the_baked_settings(self) -> None:
        resources = self.install() / "Contents" / "Resources"
        settings = json.loads((resources / "page-app.json").read_text(encoding="utf-8"))
        expected = pak_manifest.baked_settings(self.kit.manifest(), self.kit.python)
        self.assertEqual(settings, json.loads(json.dumps(expected)))

    def test_the_icon_is_drawn_from_both_drawings(self) -> None:
        self.install()
        drawings = {
            Path(part).name
            for argv in self.kit.icons.calls
            if Path(argv[0]).name == "inkscape"
            for part in argv
            if part.endswith(".svg")
        }
        self.assertEqual(drawings, {"app-icon.svg", "app-icon-small.svg"})

    def test_a_reinstall_replaces_the_kits_own_bundle(self) -> None:
        first = self.install()
        (first / "Contents" / "Resources" / "stale").write_text(
            "x", encoding="utf-8", newline="\n"
        )
        second = self.install()
        self.assertEqual(first, second)
        self.assertFalse((second / "Contents" / "Resources" / "stale").exists())

    def test_the_state_folder_keeps_no_staging_after_an_install(self) -> None:
        self.install()
        state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)
        self.assertEqual(
            [p.name for p in state.iterdir() if p.name.startswith(".")], []
        )

    def test_a_staging_folder_left_by_this_pid_is_cleared_first(self) -> None:
        state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)
        left = state / f".staging-{self.kit.host.pid}" / "left"
        left.mkdir(parents=True)
        self.install()
        self.assertFalse(left.exists())


class RefusalTest(InstallCase):
    """Every refusal comes before anything is built."""

    def assert_nothing_built(self) -> None:
        """No swift build ran and nothing was installed."""
        self.assertNotIn("build", self.kit.log)
        self.assertFalse(self.kit.installed().exists())

    def test_install_refuses_a_linked_worktree(self) -> None:
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        self.assertIn("worktree", self.refused())
        self.assert_nothing_built()

    @unittest.skipIf(sys.platform == "win32", "Windows files have no execute bit")
    def test_an_interpreter_that_is_not_an_executable_file_is_refused(self) -> None:
        self.kit.python.chmod(0o644)
        self.assertIn("executable", self.refused())
        self.assert_nothing_built()

    def test_an_interpreter_that_is_not_there_is_refused(self) -> None:
        self.kit.python.unlink()
        self.assertIn("executable", self.refused())
        self.assert_nothing_built()

    def test_an_interpreter_below_the_floor_is_refused(self) -> None:
        self.kit.probe.answer = "(3, 11)\n"
        message = self.refused()
        self.assertIn("3.11", message)
        self.assertIn("3.12", message)
        self.assert_nothing_built()

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_the_probe_is_bounded(self) -> None:
        self.install()
        self.assertEqual(self.kit.probe.timeouts, [pak_install.PROBE_TIMEOUT_S])

    def test_an_interpreter_that_cannot_answer_is_refused(self) -> None:
        for raises in (OSError("invented"), subprocess.TimeoutExpired("python", 1)):
            with self.subTest(raises=type(raises).__name__):
                self.kit.probe.raises = raises
                self.assertIn(type(raises).__name__, self.refused())
        self.assert_nothing_built()

    def test_an_interpreter_that_answers_badly_is_refused(self) -> None:
        for rc, answer in ((1, "(3, 12)\n"), (0, "Python 3.12\n"), (0, "")):
            with self.subTest(rc=rc, answer=answer):
                self.kit.probe.rc, self.kit.probe.answer = rc, answer
                self.assertIn("version", self.refused())
        self.assert_nothing_built()

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_missing_signing_config_falls_back_to_adhoc_with_warning(self) -> None:
        self.kit.signing_config.unlink()
        installed = self.install()
        self.assertEqual(installed, self.kit.installed())
        (sign_call,) = [call for call in self.kit.base.tools.calls if "--sign" in call]
        self.assertEqual(sign_call[sign_call.index("--sign") + 1], "-")
        self.assertIn("ad-hoc", self.kit.base.err.getvalue())

    def test_a_malformed_signing_config_is_refused(self) -> None:
        self.kit.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        self.assertIn("signing", self.refused().lower())
        self.assert_nothing_built()

    def test_another_apps_bundle_at_the_path_is_refused(self) -> None:
        self.fake_bundle(self.kit.installed(), "local.invented.other")
        self.assertIn("another app", self.refused())
        self.assertNotIn("build", self.kit.log)

    def test_a_link_at_the_path_is_refused(self) -> None:
        target = self.kit.base.home / "elsewhere.app"
        self.fake_bundle(target, "local.pageappkit.example-pages")
        self.kit.applications.mkdir()
        self.kit.installed().symlink_to(target)
        self.assertIn("another app", self.refused())


class FailureTest(InstallCase):
    """A step that fails after the checks: BuildFailed, and nothing left half done."""

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_failed_build_installs_nothing_and_leaves_no_staging(self) -> None:
        self.kit.base.tools.build_rc = 1
        self.assertIn("swift build failed", self.failed())
        self.assertFalse(self.kit.installed().exists())
        state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)
        self.assertFalse(any(p.name.startswith(".staging") for p in state.iterdir()))

    def fail_second_verify(self) -> None:
        """Make the installed bundle's verify (the second one) exit nonzero."""
        verifies: list[int] = []
        base = self.kit.host.run

        def run(argv: list[str], *, cwd: Path, timeout: float) -> Any:
            if argv[0] == "codesign" and "--verify" in argv:
                verifies.append(1)
                if len(verifies) == 2:
                    return done(argv, 1, err="invented failure\n")
            return base(argv, cwd=cwd, timeout=timeout)

        self.kit.use_run(run)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_an_installed_bundle_that_does_not_verify_fails(self) -> None:
        self.fail_second_verify()
        self.assertIn("did not verify", self.failed())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_verify_that_cannot_run_fails(self) -> None:
        base = self.kit.host.run
        calls: list[int] = []

        def run(argv: list[str], *, cwd: Path, timeout: float) -> Any:
            if argv[0] == "codesign" and "--verify" in argv:
                calls.append(1)
                if len(calls) == 2:
                    raise subprocess.TimeoutExpired(argv, timeout)
            return base(argv, cwd=cwd, timeout=timeout)

        self.kit.use_run(run)
        self.assertIn("TimeoutExpired", self.failed())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_an_installed_bundle_that_reads_back_another_id_fails(self) -> None:
        base = self.kit.host.run

        def run(argv: list[str], *, cwd: Path, timeout: float) -> Any:
            if argv[0] == "lsregister":
                plist = Path(argv[2]) / "Contents" / "Info.plist"
                plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "x.y"}))
            return base(argv, cwd=cwd, timeout=timeout)

        self.kit.use_run(run)
        self.assertIn("read back", self.failed())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_swap_that_fails_is_build_failed(self) -> None:
        with mock.patch.object(app_install, "swap_in", side_effect=OSError("x")):
            self.assertIn("swap", self.failed())

    def test_an_os_error_in_a_step_is_build_failed(self) -> None:
        with mock.patch.object(shutil, "copytree", side_effect=OSError("x")):
            self.assertIn("OSError", self.failed())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_staging_folder_that_cannot_be_cleared_is_a_warning(self) -> None:
        real = shutil.rmtree
        state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)

        def rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
            if Path(path).parent == state and not kwargs.get("ignore_errors"):
                raise OSError("invented")
            real(path, *args, **kwargs)

        with mock.patch.object(shutil, "rmtree", rmtree):
            installed = self.install()
        self.assertTrue(installed.is_dir())
        self.assertIn("WARNING", self.kit.output())


class DryBundleTest(InstallCase):
    """--dry-bundle builds, signs and verifies into a folder, and installs nothing."""

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name).resolve() / "bundle"

    def test_the_bundle_is_built_into_the_folder_and_not_installed(self) -> None:
        bundle = self.install(dry_bundle=self.out)
        self.assertEqual(bundle, self.out / "Example Pages.app")
        self.assertTrue((bundle / "Contents" / "Resources" / "page-app.json").is_file())
        self.assertFalse(self.kit.installed().exists())
        self.assertNotIn("lsregister", " ".join(self.kit.log))
        self.assertEqual(
            [s for s in self.kit.log if s != "git"][-2:], ["sign", "verify"]
        )

    def test_it_stops_before_swap_in_and_register(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []
        with recorded(calls):
            self.install(dry_bundle=self.out)
        names = [name for name, _ in calls]
        self.assertNotIn("swap_in", names)
        self.assertNotIn("register", names)
        self.assertNotIn("require_app_folder", names)
        self.assertIn("sign_bundle", names)

    def test_a_linked_worktree_may_build_a_dry_bundle(self) -> None:
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        self.assertTrue(self.install(dry_bundle=self.out).is_dir())

    def test_the_dry_bundle_writes_nothing_under_the_home(self) -> None:
        before = sorted(p for p in self.kit.base.home.rglob("*"))
        self.install(dry_bundle=self.out)
        self.assertEqual(sorted(p for p in self.kit.base.home.rglob("*")), before)


class UninstallTest(InstallCase):
    """Uninstall unregisters and removes only the named bundle."""

    def uninstall(self) -> list[Path]:
        """Remove the client's app; the bundles removed."""
        return pak_install.uninstall_app(self.kit.manifest(), self.kit.host)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_uninstall_unregisters_and_removes_only_the_named_bundle(self) -> None:
        installed = self.install()
        other = self.kit.applications / "Other.app"
        self.fake_bundle(other, "local.pageappkit.other")
        self.assertEqual(self.uninstall(), [installed])
        self.assertFalse(installed.exists())
        self.assertTrue(other.is_dir())
        self.assertIn("lsregister -u Example Pages.app", self.kit.log)

    def test_the_kits_own_bundle_is_the_one_handed_on_for_removal(self) -> None:
        installed = self.kit.installed()
        self.fake_bundle(installed, "local.pageappkit.example-pages")
        with mock.patch.object(pak_install, "remove_bundle") as remove:
            self.assertEqual(self.uninstall(), [installed])
        self.assertEqual(remove.call_args.args[2], installed)

    def test_with_nothing_installed_nothing_is_removed(self) -> None:
        self.assertEqual(self.uninstall(), [])
        self.assertNotIn("lsregister", " ".join(self.kit.log))

    def test_another_apps_bundle_at_the_path_is_refused_and_kept(self) -> None:
        self.fake_bundle(self.kit.installed(), "local.invented.other")
        with self.assertRaises(Refused):
            self.uninstall()
        self.assertTrue(self.kit.installed().is_dir())

    def test_a_bundle_with_no_readable_plist_is_refused(self) -> None:
        (self.kit.installed() / "Contents").mkdir(parents=True)
        with self.assertRaises(Refused):
            self.uninstall()

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_bundle_that_cannot_be_moved_aside_fails(self) -> None:
        self.install()
        with mock.patch.object(os, "rename", side_effect=OSError("x")):
            with self.assertRaises(BuildFailed):
                self.uninstall()
        self.assertTrue(self.kit.installed().is_dir())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_bundle_moved_aside_but_not_deleted_is_a_warning(self) -> None:
        self.install()
        with mock.patch.object(shutil, "rmtree", side_effect=OSError("x")):
            self.assertEqual(self.uninstall(), [self.kit.installed()])
        self.assertFalse(self.kit.installed().exists())
        self.assertIn("WARNING", self.kit.output())


class LinkCheckTest(unittest.TestCase):
    """A path whose link check cannot be answered counts as a link."""

    def test_an_unanswered_link_check_is_a_link(self) -> None:
        failing: Callable[..., bool] = mock.Mock(side_effect=OSError("x"))
        with mock.patch.object(Path, "is_symlink", failing):
            self.assertTrue(pak_install.is_link_or_unreadable(Path("/invented")))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
