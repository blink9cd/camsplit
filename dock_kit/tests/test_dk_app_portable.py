"""dk_app_portable and CLI --mode build-portable: portable builds and notarization.

Every test runs against signed_app's scripted host (``_dk_app_fixtures``) so no real
swift build, codesign, notarytool, stapler, or spctl process runs and nothing outside
the temporary directory is touched.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, done, make_app_kit  # noqa: E402
from _dk_seams import FakeNotifier, FakeTool, fake_seams  # noqa: E402
import dk_app_install  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_app_portable  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dock_kit  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
from app_bundle import BuildFailed, Refused  # noqa: E402

_PROG = "example_entry.py"
_FAKE_SUBMISSION_ID = "11111111-2222-3333-4444-555555555555"
_FAKE_ZIP_BYTES = b"PK\x03\x04fake-notarized-app-archive"


def _add_notarize_tools(kit: AppKit) -> list[list[str]]:
    """Wrap *kit*'s host runner to handle ditto, xcrun, and spctl and record argvs."""
    base_run = kit.host.run
    recorded: list[list[str]] = []

    def run(
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        parts = list(argv)
        recorded.append(parts)
        tool = parts[0]
        if tool == "/usr/bin/ditto":
            Path(parts[-1]).write_bytes(_FAKE_ZIP_BYTES)
            return done(parts, 0)
        if tool == "/usr/bin/xcrun" and len(parts) > 1 and parts[1] == "notarytool":
            payload = json.dumps({"id": _FAKE_SUBMISSION_ID, "status": "Accepted"})
            return done(parts, 0, out=payload)
        if tool == "/usr/bin/xcrun" and len(parts) > 1 and parts[1] == "stapler":
            return done(parts, 0)
        if tool == "/usr/sbin/spctl":
            return done(parts, 0)
        return base_run(argv, cwd=cwd, timeout=timeout)

    kit.host = dataclasses.replace(kit.host, run=run)
    return recorded


class PortableBuildTest(unittest.TestCase):
    """build_portable_app: portable settings, secure timestamp, optional notarization."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        self.out_dir = self.kit.base.home / "dist"
        self.out_dir.mkdir(mode=0o700)

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_builds_signed_portable_bundle_with_secure_timestamp(self) -> None:
        recorded = _add_notarize_tools(self.kit)
        result = dk_app_install.build_portable_app(
            self.kit.manifest,
            self.kit.entry,
            self.out_dir,
            self.kit.signing_config,
            self.kit.host,
            formula="example-tool",
        )
        self.assertIsNone(result.notarized)
        self.assertEqual(result.bundle, self.out_dir.resolve() / "Example Tool.app")
        self.assertTrue(
            (result.bundle / "Contents" / "MacOS" / "dock-kit-app").is_file()
        )
        settings_path = result.bundle / "Contents" / "Resources" / "dock-app.json"
        settings = json.loads(settings_path.read_text(encoding="ascii"))
        self.assertEqual(
            settings["homebrew"],
            {
                "formula": "example-tool",
                "python_rel": dk_app_portable.DEFAULT_PORTABLE_PYTHON_REL,
                "entry_rel": "libexec/dock/example_entry.py",
            },
        )
        self.assertNotIn("interpreter", settings)
        self.assertNotIn("entry", settings)
        self.assertNotIn("path", settings)
        # Signed with hardened runtime and secure timestamp.
        sign_calls = [a for a in recorded if a[:2] == ["codesign", "--force"]]
        self.assertEqual(len(sign_calls), 1)
        self.assertIn("--options", sign_calls[0])
        self.assertIn("runtime", sign_calls[0])
        self.assertIn("--timestamp", sign_calls[0])
        self.assertNotIn("--timestamp=none", sign_calls[0])
        # Skips ~/Applications, state_dir, and LaunchServices registration.
        self.assertFalse(self.kit.applications.exists())
        self.assertFalse(self.kit.state.exists())
        self.assertFalse(any("lsregister" in step for step in self.kit.log))

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_skips_linked_worktree_refusal(self) -> None:
        # Simulate a linked worktree where git-dir != git-common-dir and a stale staging dir.
        self.kit.base.tools.git_dir = ".git/worktrees/lane"
        stale = self.out_dir / f".staging-{self.kit.host.pid}"
        stale.mkdir()
        (stale / "leftover").write_text("old", encoding="utf-8", newline="\n")
        result = dk_app_portable.build_portable_app(
            self.kit.manifest,
            self.kit.entry,
            self.out_dir,
            self.kit.signing_config,
            self.kit.host,
            formula="example-tool",
            secure_timestamp=False,
        )
        self.assertTrue(result.bundle.is_dir())
        self.assertFalse(stale.exists())

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_secure_timestamp_false_uses_timestamp_none(self) -> None:
        recorded = _add_notarize_tools(self.kit)
        result = dk_app_portable.build_portable_app(
            self.kit.manifest,
            self.kit.entry,
            self.out_dir,
            self.kit.signing_config,
            self.kit.host,
            formula="example-tool",
            python_rel="libexec/custom/python",
            entry_rel="libexec/custom/run.py",
            secure_timestamp=False,
        )
        sign_calls = [a for a in recorded if a[:2] == ["codesign", "--force"]]
        self.assertIn("--timestamp=none", sign_calls[0])
        settings_path = result.bundle / "Contents" / "Resources" / "dock-app.json"
        settings = json.loads(settings_path.read_text(encoding="ascii"))
        self.assertEqual(
            settings["homebrew"],
            {
                "formula": "example-tool",
                "python_rel": "libexec/custom/python",
                "entry_rel": "libexec/custom/run.py",
            },
        )

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_notarizes_bundle_when_profile_is_given(self) -> None:
        _add_notarize_tools(self.kit)
        result = dk_app_portable.build_portable_app(
            self.kit.manifest,
            self.kit.entry,
            self.out_dir,
            self.kit.signing_config,
            self.kit.host,
            formula="example-tool",
            secure_timestamp=True,
            notarize_profile="notary-profile",
        )
        assert result.notarized is not None
        self.assertEqual(
            result.notarized.zip_path, self.out_dir.resolve() / "Example Tool.app.zip"
        )
        self.assertEqual(
            result.notarized.sha256, hashlib.sha256(_FAKE_ZIP_BYTES).hexdigest()
        )
        self.assertEqual(result.notarized.submission_id, _FAKE_SUBMISSION_ID)

    def test_refuses_notarization_without_secure_timestamp(self) -> None:
        with self.assertRaises(Refused) as caught:
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
                secure_timestamp=False,
                notarize_profile="notary-profile",
            )
        self.assertIn("secure_timestamp", str(caught.exception))

    def test_refuses_manifest_without_app_section(self) -> None:
        doc = json.loads(self.kit.manifest_path.read_text(encoding="utf-8"))
        del doc["app"]
        self.kit.manifest_path.write_text(
            json.dumps(doc), encoding="utf-8", newline="\n"
        )
        bare = dk_manifest.load_manifest(self.kit.manifest_path)
        with self.assertRaises(Refused):
            dk_app_portable.build_portable_app(
                bare,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
            )

    def test_refuses_invalid_formula_or_relpath(self) -> None:
        with self.assertRaises(Refused):
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="BAD_FORMULA",
            )
        with self.assertRaises(Refused):
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
                python_rel="../bin/python",
            )
        for bad_entry in ("libexec", "bin/dock.py", "../libexec/dock.py"):
            with self.subTest(entry_rel=bad_entry), self.assertRaises(Refused):
                dk_app_portable.build_portable_app(
                    self.kit.manifest,
                    self.kit.entry,
                    self.out_dir,
                    self.kit.signing_config,
                    self.kit.host,
                    formula="example-tool",
                    entry_rel=bad_entry,
                )

    def test_prevalidates_notarize_profile_and_out_zip_before_building(self) -> None:
        for bad_profile in ("", "-bad", "has space"):
            with self.subTest(profile=bad_profile), self.assertRaises(Refused):
                dk_app_portable.build_portable_app(
                    self.kit.manifest,
                    self.kit.entry,
                    self.out_dir,
                    self.kit.signing_config,
                    self.kit.host,
                    formula="example-tool",
                    notarize_profile=bad_profile,
                )
        self.assertNotIn("build", self.kit.log)

        bad_zip_dir = self.out_dir / "Example Tool.app.zip"
        bad_zip_dir.mkdir()
        with self.assertRaises(Refused):
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
                notarize_profile="notary-profile",
            )
        self.assertNotIn("build", self.kit.log)
        bad_zip_dir.rmdir()

        target = self.out_dir / "real.zip"
        target.write_bytes(b"zip")
        bad_zip_dir.symlink_to(target)
        with self.assertRaises(Refused):
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
                notarize_profile="notary-profile",
            )
        self.assertNotIn("build", self.kit.log)

    def test_refuses_symlinked_staging_path(self) -> None:
        staging = self.out_dir / f".staging-{self.kit.host.pid}"
        staging.symlink_to(self.out_dir)
        with self.assertRaises(Refused) as caught:
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
            )
        self.assertIn("symbolic link", str(caught.exception))
        self.assertNotIn("build", self.kit.log)

    def test_refuses_existing_bundle_in_out_dir(self) -> None:
        (self.out_dir / "Example Tool.app").mkdir()
        with self.assertRaises(Refused) as caught:
            dk_app_portable.build_portable_app(
                self.kit.manifest,
                self.kit.entry,
                self.out_dir,
                self.kit.signing_config,
                self.kit.host,
                formula="example-tool",
            )
        self.assertIn("already exists", str(caught.exception))

    def test_os_error_during_build_becomes_build_failed(self) -> None:
        with mock.patch("dk_app_portable.os.rename", side_effect=OSError("disk full")):
            with self.assertRaises(BuildFailed) as caught:
                dk_app_portable.build_portable_app(
                    self.kit.manifest,
                    self.kit.entry,
                    self.out_dir,
                    self.kit.signing_config,
                    self.kit.host,
                    formula="example-tool",
                )
        self.assertIn("portable build failed", str(caught.exception))


class PortableCliTest(unittest.TestCase):
    """CLI --mode build-portable: option checks, happy paths, and error exits."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        self.out_dir = self.kit.base.home / "dist"
        self.out_dir.mkdir(mode=0o700)

    def run_cli(self, *argv: str) -> int:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return dock_kit.main(
                list(argv),
                prog=_PROG,
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
                home=self.kit.base.home,
                seams=fake_seams(FakeTool(), FakeNotifier()),
                app_host=lambda _entry: self.kit.host,
            )

    def usage_error(self, *argv: str) -> str:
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

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_cli_build_portable_happy_path(self) -> None:
        code = self.run_cli(
            "--mode",
            "build-portable",
            "--out-dir",
            str(self.out_dir),
            "--formula",
            "example-tool",
            "--secure-timestamp",
        )
        self.assertEqual(code, 0)
        self.assertIn("built ", self.kit.base.out.getvalue())

    @unittest.skipIf(sys.platform == "win32", "macOS app build requires POSIX")
    def test_cli_build_portable_with_notarize_profile(self) -> None:
        recorded = _add_notarize_tools(self.kit)
        code = self.run_cli(
            "--mode",
            "build-portable",
            "--out-dir",
            str(self.out_dir),
            "--formula",
            "example-tool",
            "--entry-rel",
            "libexec/dock/custom.py",
            "--python-rel",
            "libexec/venv/bin/python",
            "--notarize-profile",
            "notary-profile",
        )
        self.assertEqual(code, 0)
        out_text = self.kit.base.out.getvalue()
        self.assertIn("notarized ", out_text)
        self.assertIn("sha256: ", out_text)
        sign_calls = [a for a in recorded if a[:2] == ["codesign", "--force"]]
        self.assertEqual(len(sign_calls), 1)
        self.assertIn("--timestamp", sign_calls[0])

    def test_cli_build_portable_reports_refused_and_build_failed(self) -> None:
        code = self.run_cli(
            "--mode",
            "build-portable",
            "--out-dir",
            str(self.out_dir),
            "--formula",
            "INVALID",
        )
        self.assertEqual(code, 2)
        self.assertIn("could not build portable app", self.kit.base.err.getvalue())

        with mock.patch("dk_app_portable.os.rename", side_effect=OSError("boom")):
            code = self.run_cli(
                "--mode",
                "build-portable",
                "--out-dir",
                str(self.out_dir),
                "--formula",
                "example-tool",
            )
        self.assertEqual(code, 1)

    def test_cli_option_combinations_enforced(self) -> None:
        self.assertIn(
            "--out-dir",
            self.usage_error("--mode", "build-portable", "--formula", "example-tool"),
        )
        self.assertIn(
            "--formula",
            self.usage_error(
                "--mode", "build-portable", "--out-dir", str(self.out_dir)
            ),
        )
        self.assertIn(
            "build-portable",
            self.usage_error("--mode", "status", "--out-dir", str(self.out_dir)),
        )
        self.assertIn(
            "build-portable",
            self.usage_error("--mode", "status", "--formula", "example-tool"),
        )
        self.assertIn(
            "build-portable",
            self.usage_error(
                "--mode", "status", "--python-rel", "libexec/venv/bin/python"
            ),
        )
        self.assertIn(
            "build-portable",
            self.usage_error("--mode", "status", "--entry-rel", "libexec/dock/dock.py"),
        )
        self.assertIn(
            "build-portable",
            self.usage_error("--mode", "status", "--secure-timestamp"),
        )
        self.assertIn(
            "build-portable",
            self.usage_error("--mode", "status", "--notarize-profile", "prof"),
        )

    def test_cli_build_portable_missing_signed_app_exits_2(self) -> None:
        with mock.patch.dict(sys.modules, {"dk_app_portable": None}):
            code = self.run_cli(
                "--mode",
                "build-portable",
                "--out-dir",
                str(self.out_dir),
                "--formula",
                "example-tool",
            )
        self.assertEqual(code, 2)


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
