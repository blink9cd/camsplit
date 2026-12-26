"""page_app_kit's CLI: the three modes, their options, and the two ways in.

`main` is what a client's own entry script calls, naming its manifest and itself;
`direct_main` is the kit run by hand, taking both as named options. Every app mode runs
on signed_app's scripted host (``_pak_fixtures``), never the real one.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    SIGNING,
    InstallKit,
    client_document,
    make_install_kit,
    write_client,
)
import app_bundle  # noqa: E402 - on sys.path once _pak_fixtures is imported
import page_app_kit  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported


_POSIX_INSTALL = "install_app requires POSIX private folders"


def run_quietly(call: object) -> tuple[int, str, str]:
    """*call*'s exit code (SystemExit's included), stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            assert callable(call)
            code = int(call())
        except SystemExit as stop:
            code = int(stop.code or 0)
    return code, out.getvalue(), err.getvalue()


class CheckManifestTest(unittest.TestCase):
    """--mode check-manifest reports a manifest, or why it is refused."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.manifest = write_client(self.folder)
        self.entry = self.folder / "app.py"

    def check(self, *extra: str) -> tuple[int, str, str]:
        """Run check-manifest through `main`; its exit code and output."""
        return run_quietly(
            lambda: page_app_kit.main(
                ["--mode", "check-manifest", *extra],
                manifest=self.manifest,
                entry=self.entry,
            )
        )

    def test_a_valid_manifest_is_reported(self) -> None:
        code, out, _ = self.check()
        self.assertEqual(code, 0)
        self.assertIn("manifest OK: example-pages", out)
        self.assertIn("bundle id: local.pageappkit.example-pages", out)
        self.assertIn("  fill: timeout 900s, cancelable", out)
        self.assertIn("  gaps: timeout 60s, not cancelable", out)
        self.assertNotIn(str(self.folder), out)

    def test_a_refused_manifest_exits_two_and_says_why(self) -> None:
        document = client_document()
        document["name"] = "Bad Name"
        write_client(self.folder, document)
        code, out, err = self.check()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("manifest refused", err)
        self.assertIn("name must match", err)

    def test_an_install_option_with_another_mode_is_a_usage_error(self) -> None:
        for option in (
            ["--python", "/invented/python"],
            ["--signing-config", "/invented/signing.toml"],
            ["--dry-bundle", "/invented/out"],
        ):
            with self.subTest(option=option[0]):
                code, _, err = self.check(*option)
                self.assertEqual(code, 2)
                self.assertIn("install-app", err)

    def test_direct_main_takes_the_manifest_and_entry_as_options(self) -> None:
        code, out, _ = run_quietly(
            lambda: page_app_kit.direct_main(
                [
                    "--mode",
                    "check-manifest",
                    "--manifest",
                    str(self.manifest),
                    "--entry",
                    str(self.entry),
                ]
            )
        )
        self.assertEqual(code, 0)
        self.assertIn("manifest OK", out)

    def test_direct_main_requires_both_options(self) -> None:
        code, _, err = run_quietly(
            lambda: page_app_kit.direct_main(["--mode", "check-manifest"])
        )
        self.assertEqual(code, 2)
        self.assertIn("--manifest", err)

    def test_help_shows_the_defaults_and_the_prerequisites(self) -> None:
        code, out, _ = run_quietly(lambda: page_app_kit.direct_main(["--help"]))
        self.assertEqual(code, 0)
        self.assertIn("~/.config/swift_gate/signing.toml", out)
        self.assertIn("Prerequisites", out)


class AppModesTest(unittest.TestCase):
    """install-app and uninstall-app, on the scripted host."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)

    def run_mode(self, *args: str) -> int:
        """Run `main` with *args* on the kit's host; its exit code."""
        return page_app_kit.main(
            list(args),
            manifest=self.kit.manifest_path,
            entry=self.kit.entry,
            home=self.kit.base.home,
            host=self.kit.host,
        )

    def install(self, *extra: str) -> int:
        """Run install-app with the kit's interpreter and *extra* options."""
        return self.run_mode(
            "--mode", "install-app", "--python", str(self.kit.python), *extra
        )

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_install_app_installs_and_prints_the_path(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertIn(f"installed {self.kit.installed()}", self.kit.output())

    def test_the_signing_config_default_is_under_the_given_home(self) -> None:
        with mock.patch.object(pak_install, "run_install", return_value=0) as run:
            self.assertEqual(self.install(), 0)
        self.assertEqual(run.call_args.args[2], self.kit.base.home / SIGNING)

    def test_a_signing_config_given_is_used_as_given(self) -> None:
        other = self.kit.base.home / "elsewhere.toml"
        with mock.patch.object(pak_install, "run_install", return_value=0) as run:
            self.install("--signing-config", str(other))
        self.assertEqual(run.call_args.args[2], other)

    def test_the_python_default_is_this_interpreter(self) -> None:
        with mock.patch.object(pak_install, "run_install", return_value=0) as run:
            self.run_mode("--mode", "install-app")
        self.assertEqual(run.call_args.args[1], Path(sys.executable))

    def test_a_refused_install_exits_two(self) -> None:
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        self.assertEqual(self.install(), 2)
        self.assertIn("could not install the app", self.kit.output())

    def test_a_failed_install_exits_one(self) -> None:
        self.kit.base.tools.build_rc = 1
        self.assertEqual(self.install(), 1)

    def test_a_dry_bundle_is_built_and_not_installed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder).resolve() / "out"
            self.assertEqual(self.install("--dry-bundle", str(out)), 0)
            self.assertTrue((out / "Example Pages.app").is_dir())
        self.assertFalse(self.kit.installed().exists())
        self.assertIn("built (not installed)", self.kit.output())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_uninstall_app_removes_the_app(self) -> None:
        self.install()
        self.assertEqual(self.run_mode("--mode", "uninstall-app"), 0)
        self.assertFalse(self.kit.installed().exists())
        self.assertIn(f"removed {self.kit.installed()}", self.kit.output())

    def test_uninstall_reports_what_went_and_what_would_not(self) -> None:
        gone = self.kit.installed()
        with mock.patch.object(pak_install, "uninstall_app", return_value=[gone]):
            self.assertEqual(self.run_mode("--mode", "uninstall-app"), 0)
        self.assertIn(f"removed {gone}", self.kit.output())
        failure = app_bundle.BuildFailed("invented")
        with mock.patch.object(pak_install, "uninstall_app", side_effect=failure):
            self.assertEqual(self.run_mode("--mode", "uninstall-app"), 1)

    def test_uninstall_with_nothing_installed_says_so(self) -> None:
        self.assertEqual(self.run_mode("--mode", "uninstall-app"), 0)
        self.assertIn("no app installed", self.kit.output())

    def test_uninstall_of_another_apps_bundle_exits_two(self) -> None:
        (self.kit.installed() / "Contents").mkdir(parents=True)
        self.assertEqual(self.run_mode("--mode", "uninstall-app"), 2)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_uninstall_that_cannot_move_the_bundle_exits_one(self) -> None:
        self.install()
        with mock.patch("os.rename", side_effect=OSError("x")):
            self.assertEqual(self.run_mode("--mode", "uninstall-app"), 1)

    def test_an_app_mode_on_a_refused_manifest_exits_two(self) -> None:
        (self.kit.manifest().web_root / "index.html").unlink()
        code, _, err = run_quietly(lambda: self.run_mode("--mode", "uninstall-app"))
        self.assertEqual(code, 2)
        self.assertIn("index.html", err)

    def test_without_a_host_the_real_one_is_made_from_the_entry(self) -> None:
        made: list[Path] = []

        def factory(entry: Path) -> object:
            made.append(entry)
            return self.kit.host

        with mock.patch.object(pak_install, "real_host_for", factory):
            code = page_app_kit.main(
                ["--mode", "uninstall-app"],
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
            )
        self.assertEqual((code, made), (0, [self.kit.entry]))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
