"""dk_app_install: build, sign, place, register and record the Dock app; and remove it.

Every test runs against signed_app's scripted host (``_dk_app_fixtures``): swift, codesign,
git, lsregister, inkscape, sips and iconutil are fakes, and the home, its Applications
folder and the state folder are temporary. Nothing is built, signed, registered with
LaunchServices or written outside the temporary folder.
"""

from __future__ import annotations

import dataclasses
import json
import os
import plistlib
import shutil
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))


from test_dk_app_open import link_check_fails  # noqa: E402 - 3.12's raising link check
from _dk_app_fixtures import (  # noqa: E402
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_TEAM,
    AppKit,
    done,
    make_app_kit,
)
import app_icon  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_app_install  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_roles  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
from app_bundle import BuildFailed, Refused  # noqa: E402

_PYTHON = sys.executable


def _entries(info: dict[str, object], key: str) -> list[dict[str, Any]]:
    """The list of dictionaries *info* holds under *key*, checked to be a list."""
    value = info[key]
    assert isinstance(value, list)
    return value


def _with_run(
    kit: AppKit, run: Callable[..., subprocess.CompletedProcess[str]]
) -> None:
    """Give *kit*'s host the runner *run*."""
    kit.host = dataclasses.replace(kit.host, run=run)


class InstallCase(unittest.TestCase):
    """A scripted host with the sample tool; `install` runs install_app on it."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)

    def install(self, pythons: dict[str, str] | None = None) -> Path:
        """Install the sample's app with *pythons* (this interpreter by default)."""
        return dk_app_install.install_app(
            self.kit.manifest,
            self.kit.entry,
            pythons or {"": _PYTHON},
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )

    def refused(self, pythons: dict[str, str] | None = None) -> str:
        """The Refused message installing with *pythons* raises."""
        with self.assertRaises(Refused) as caught:
            self.install(pythons)
        return str(caught.exception)

    def info(self, bundle: Path) -> dict[str, object]:
        """*bundle*'s Info.plist."""
        data = (bundle / "Contents" / "Info.plist").read_bytes()
        return dict(plistlib.loads(data))

    def use_manifest(self, document: dict[str, object]) -> None:
        """Rewrite the sample manifest as *document* and reload it."""
        self.kit.manifest_path.write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )
        self.kit.manifest = dk_manifest.load_manifest(self.kit.manifest_path)

    def sample_document(self) -> dict[str, object]:
        """The sample manifest as a document."""
        return dict(json.loads(self.kit.manifest_path.read_text(encoding="utf-8")))


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class InstallTest(InstallCase):
    """A clean install: the bundle, its plist, its resources, its records."""

    def test_the_app_lands_in_the_home_applications_folder(self) -> None:
        installed = self.install()
        self.assertEqual(installed, self.kit.installed())
        self.assertTrue((installed / "Contents" / "MacOS" / "dock-kit-app").is_file())

    def test_the_plist_is_a_dock_app_with_a_scheme_and_document_types(self) -> None:
        info = self.info(self.install())
        self.assertNotIn("LSUIElement", info)
        self.assertEqual(info["CFBundleIdentifier"], "local.dockkit.example-tool")
        self.assertEqual(info["CFBundleIconFile"], app_icon.ICON_FILE_KEY)
        (url_type,) = _entries(info, "CFBundleURLTypes")
        self.assertEqual(url_type["CFBundleURLSchemes"], ["example-tool-dock"])
        (document,) = _entries(info, "CFBundleDocumentTypes")
        self.assertEqual(document["LSHandlerRank"], "None")

    def test_the_settings_and_icon_are_resources(self) -> None:
        resources = self.install() / "Contents" / "Resources"
        settings = json.loads((resources / "dock-app.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["interpreter"], _PYTHON)
        self.assertEqual(settings["entry"], str(self.kit.entry.resolve()))
        self.assertEqual(settings["scheme"], "example-tool-dock")
        self.assertTrue((resources / app_icon.ICNS_NAME).is_file())

    def test_the_icon_is_built_from_both_drawings(self) -> None:
        self.install()
        drawings = {
            Path(part).name
            for argv in self.kit.icons.calls
            if Path(argv[0]).name == "inkscape"
            for part in argv
            if part.endswith(".svg")
        }
        self.assertEqual(drawings, {"app-icon.svg", "app-icon-small.svg"})

    def test_app_json_names_the_bundle_and_the_scheme(self) -> None:
        installed = self.install()
        record = json.loads((self.kit.state / dk_handoff.APP_FILE).read_text("utf-8"))
        self.assertEqual(
            record, {"bundle": str(installed), "scheme": "example-tool-dock"}
        )
        self.assertEqual(
            os.stat(self.kit.state / dk_handoff.APP_FILE).st_mode & 0o777, 0o600
        )

    def test_roles_json_records_the_named_roles_only(self) -> None:
        self.install()
        self.assertEqual(dk_roles.read_roles(self.kit.state), {})

    def test_steps_run_in_order(self) -> None:
        self.install()
        steps = [step for step in self.kit.log if step != "git"]
        self.assertEqual(
            steps,
            [
                "build",
                "sign",
                "verify",
                "lsregister -f Example Tool.app",
                "verify",
            ],
        )
        # The icon is drawn after the build and before the signature.
        self.assertTrue(self.kit.icons.calls)

    def test_a_staging_folder_this_pid_left_is_replaced(self) -> None:
        leftover = self.kit.state / f".staging-{self.kit.host.pid}"
        leftover.mkdir(parents=True)
        (leftover / "stale").write_bytes(b"left by an earlier run")
        self.install()
        self.assertFalse(leftover.exists())

    def test_a_staging_folder_that_will_not_go_is_a_warning(self) -> None:
        real_rmtree = shutil.rmtree

        # shutil is one module, so tempfile's own cleanup comes through here too.
        def stubborn(path: Path, **options: Any) -> None:
            staging = Path(path).name.startswith(".staging-")
            if staging and not options.get("ignore_errors"):
                raise PermissionError("invented")
            real_rmtree(path, **options)

        with mock.patch.object(dk_app_install.shutil, "rmtree", stubborn):
            installed = self.install()
        self.assertTrue(installed.exists())
        self.assertIn("could not remove the staging", self.kit.base.err.getvalue())

    def test_no_staging_folder_is_left(self) -> None:
        self.install()
        left = [entry.name for entry in self.kit.state.iterdir()]
        self.assertFalse([name for name in left if name.startswith(".staging-")])

    def test_it_prints_the_path_and_the_notification_hint(self) -> None:
        code = dk_app_install.run_install(
            self.kit.manifest,
            self.kit.entry,
            [],
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )
        self.assertEqual(code, 0)
        out = self.kit.base.out.getvalue()
        self.assertIn(f"installed {self.kit.installed()}", out)
        self.assertIn("notifications", out)

    def test_the_bundle_is_signed_with_the_hardened_runtime(self) -> None:
        # The hardened runtime makes the loader ignore DYLD_ variables and refuses a
        # debugger's attach, whether or not the app sends Apple events.
        inner = self.kit.host.run
        signs: list[list[str]] = []

        def recording(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if argv[0] == "codesign" and "--sign" in argv:
                signs.append(list(argv))
            return inner(argv, cwd=cwd, timeout=timeout)

        _with_run(self.kit, recording)
        self.install()
        (sign,) = signs
        self.assertIn("--options", sign)
        at = sign.index("--options")
        self.assertEqual(sign[at + 1], "runtime")
        self.assertNotIn("--entitlements", sign)

    def test_the_identity_never_reaches_the_output(self) -> None:
        self.kit.base.tools.sign_rc = 1
        self.kit.base.tools.sign_output = f"error for {FAKE_IDENTITY}"
        code = dk_app_install.run_install(
            self.kit.manifest,
            self.kit.entry,
            [],
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )
        self.assertEqual(code, 1)
        for secret in (FAKE_NAME, FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class UpgradeTest(InstallCase):
    """A second install swaps the new bundle in over the kit's own old one."""

    def test_a_second_install_replaces_the_first(self) -> None:
        first = self.install()
        marker = first / "Contents" / "old-marker"
        marker.write_text("old", encoding="utf-8", newline="\n")
        second = self.install()
        self.assertEqual(first, second)
        self.assertFalse(marker.exists())

    def test_another_apps_bundle_at_the_path_is_refused(self) -> None:
        foreign = self.kit.installed() / "Contents"
        foreign.mkdir(parents=True)
        (foreign / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": "com.example.other"})
        )
        self.assertIn("another app", self.refused())
        self.assertNotIn("build", self.kit.log)

    def test_a_link_at_the_path_is_refused(self) -> None:
        self.kit.applications.mkdir(mode=0o700)
        os.symlink(self.kit.base.home, self.kit.installed())
        self.assertIn("another app", self.refused())

    def test_a_link_check_that_cannot_answer_is_refused(self) -> None:
        # Python 3.12 raises where newer versions answer False: never read as "no link".
        first = self.install()
        self.kit.log.clear()
        with link_check_fails(first):
            self.assertIn("another app", self.refused())
        self.assertNotIn("build", self.kit.log)
        self.assertTrue(first.is_dir())


class RefusalTest(InstallCase):
    """Each refusal comes before anything is built."""

    def assert_nothing_built(self) -> None:
        self.assertNotIn("build", self.kit.log)
        self.assertFalse((self.kit.applications / "Example Tool.app").exists())
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())

    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        self.assertIn("linked git worktree", self.refused())
        self.assert_nothing_built()

    def test_a_manifest_without_an_app_is_refused(self) -> None:
        document = self.sample_document()
        del document["app"]
        self.use_manifest(document)
        self.assertIn("no app section", self.refused())
        self.assert_nothing_built()

    @unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
    def test_a_missing_named_role_is_allowed(self) -> None:
        document = self.sample_document()
        actions = document["actions"]
        assert isinstance(actions, dict)
        actions["sync"] = dict(actions["undo"], command=["{python:sync}", "{item}"])
        self.use_manifest(document)
        installed = self.install()
        self.assertTrue(installed.is_dir())

    def test_a_missing_default_role_is_refused(self) -> None:
        with self.assertRaises(Refused) as caught:
            dk_app_install.check_pythons(self.kit.manifest, {})
        self.assertIn("default role", str(caught.exception))

    def test_a_role_the_manifest_does_not_name_is_refused(self) -> None:
        message = self.refused({"": _PYTHON, "sync": _PYTHON})
        self.assertIn("names no role 'sync'", message)
        self.assert_nothing_built()

    @unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
    def test_a_path_that_is_not_an_executable_file_is_refused(self) -> None:
        plain = self.kit.base.home / "plain.txt"
        plain.write_text("", encoding="utf-8", newline="\n")
        for path in (str(plain), str(self.kit.base.home), "/no/such/python"):
            with self.subTest(path=path):
                self.assertIn("not an executable file", self.refused({"": path}))
        self.assert_nothing_built()

    def test_no_signing_identity_is_refused_before_the_build(self) -> None:
        self.kit.signing_config.unlink()
        self.assertIn("no signing identity", self.refused())
        self.assert_nothing_built()

    def test_run_install_answers_2_for_a_refusal(self) -> None:
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        code = dk_app_install.run_install(
            self.kit.manifest,
            self.kit.entry,
            [],
            self.kit.signing_config,
            self.kit.host,
            path_env=None,
        )
        self.assertEqual(code, 2)
        self.assertIn("could not install the app: ", self.kit.base.err.getvalue())


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class RecordedRolesTest(InstallCase):
    """A role the manifest names is recorded in roles.json, and the default is not."""

    def test_named_roles_are_recorded(self) -> None:
        document = self.sample_document()
        actions = document["actions"]
        assert isinstance(actions, dict)
        actions["sync"] = dict(actions["undo"], command=["{python:sync}", "{item}"])
        self.use_manifest(document)
        self.install({"": _PYTHON, "sync": _PYTHON})
        self.assertEqual(dk_roles.read_roles(self.kit.state), {"sync": _PYTHON})


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class FailureTest(InstallCase):
    """A failed step leaves no record, and a failed confirm leaves app.json unwritten."""

    def test_a_failed_build_leaves_nothing(self) -> None:
        self.kit.base.tools.build_rc = 1
        with self.assertRaises(BuildFailed):
            self.install()
        self.assertFalse(self.kit.installed().exists())
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())
        staging = [
            p for p in self.kit.state.iterdir() if p.name.startswith(".staging-")
        ]
        self.assertEqual(staging, [])

    def test_a_failed_icon_leaves_nothing(self) -> None:
        self.kit.icons.fail("iconutil")
        with self.assertRaises(BuildFailed):
            self.install()
        self.assertFalse(self.kit.installed().exists())

    def test_app_json_is_written_only_after_the_installed_bundle_verifies(self) -> None:
        applications = str(self.kit.applications)
        inner = self.kit.host.run

        def failing_verify(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if (
                argv[0] == "codesign"
                and "--verify" in argv
                and applications in argv[-1]
            ):
                return done(argv, 1, err="invented: a sealed resource is missing\n")
            return inner(argv, cwd=cwd, timeout=timeout)

        _with_run(self.kit, failing_verify)
        with self.assertRaises(BuildFailed) as caught:
            self.install()
        self.assertIn("did not verify", str(caught.exception))
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())
        self.assertFalse((self.kit.state / dk_roles.ROLES_FILE).exists())

    def test_a_verify_that_cannot_run_fails(self) -> None:
        inner = self.kit.host.run
        calls = {"verify": 0}

        def vanishing(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if argv[0] == "codesign" and "--verify" in argv:
                calls["verify"] += 1
                if calls["verify"] == 2:
                    raise subprocess.TimeoutExpired(list(argv), timeout)
            return inner(argv, cwd=cwd, timeout=timeout)

        _with_run(self.kit, vanishing)
        with self.assertRaises(BuildFailed) as caught:
            self.install()
        self.assertIn("TimeoutExpired", str(caught.exception))

    def test_a_bundle_id_that_does_not_read_back_fails(self) -> None:
        real_swap = dk_app_install.swap_in

        def swap_then_spoil(staged: Path, final: Path) -> None:
            real_swap(staged, final)
            (final / "Contents" / "Info.plist").write_bytes(b"not a plist")

        with (
            mock.patch.object(dk_app_install, "swap_in", swap_then_spoil),
            self.assertRaises(BuildFailed) as caught,
        ):
            self.install()
        self.assertIn("does not read back", str(caught.exception))

    def test_a_swap_that_fails_is_build_failed(self) -> None:
        def broken(staged: Path, final: Path) -> None:
            raise PermissionError("invented")

        with (
            mock.patch.object(dk_app_install, "swap_in", broken),
            self.assertRaises(BuildFailed) as caught,
        ):
            self.install()
        self.assertIn("could not swap", str(caught.exception))
        self.assertFalse((self.kit.state / dk_handoff.APP_FILE).exists())

    def test_a_file_system_failure_is_one_line(self) -> None:
        self.kit.state.parent.mkdir(parents=True)
        self.kit.state.write_text(
            "a file, not a folder", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(BuildFailed) as caught:
            self.install()
        self.assertIn("install failed", str(caught.exception))
