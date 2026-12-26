"""Tests for `sa_notarize`: notarization, stapling, Gatekeeper check, and release zip.

Every external tool (`ditto`, `xcrun`, `spctl`) runs through a scripted fake `Host` so
no test touches Apple's notary service, Keychain, or real macOS binaries.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - puts src/ and shared libs on sys.path
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import sa_notarize  # noqa: E402 - on sys.path once _app_fixtures is imported

_SCRIPT, _PROFILE = "invented_tool/invented_tool.py", "inv-prof"
_SUBMISSION_ID = "11111111-2222-3333-4444-555555555555"
_SUBMIT_BYTES = b"PK\x03\x04submit-payload"
_RELEASE_BYTES = b"PK\x03\x04stapled-release-payload"
_DITTO, _XCRUN, _SPCTL = "/usr/bin/ditto", "/usr/bin/xcrun", "/usr/sbin/spctl"


class _FakeNotaryTools:
    """Scripted fake runner for `ditto`, `xcrun`, and `spctl`."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.ditto_count = 0
        self.ditto_rc = 0
        self.ditto_write: bytes | None = _SUBMIT_BYTES
        self.ditto_release_write: bytes | None = _RELEASE_BYTES
        self.ditto_make_symlink = False
        self.notary_rc = 0
        self.notary_stdout = json.dumps({"id": _SUBMISSION_ID, "status": "Accepted"})
        self.notary_stderr = ""
        self.staple_rc = 0
        self.staple_err = ""
        self.validate_rc = 0
        self.validate_err = ""
        self.spctl_rc = 0
        self.spctl_err = ""
        self.raise_on: dict[str, BaseException] = {}

    def _step_key(self, argv: Sequence[str]) -> str:
        if argv[0] == _XCRUN and len(argv) >= 3:
            return f"xcrun {argv[1]} {argv[2]}"
        return argv[0]

    def run(
        self, argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        args = list(argv)
        self.calls.append(args)
        self.timeouts.append(timeout)
        key = self._step_key(args)
        if key in self.raise_on:
            raise self.raise_on[key]
        if args[0] == _DITTO:
            return self._ditto(args)
        if key == "xcrun notarytool submit":
            return fx.done(
                args, self.notary_rc, out=self.notary_stdout, err=self.notary_stderr
            )
        if key == "xcrun stapler staple":
            return fx.done(args, self.staple_rc, err=self.staple_err)
        if key == "xcrun stapler validate":
            return fx.done(args, self.validate_rc, err=self.validate_err)
        if args[0] == _SPCTL:
            return fx.done(args, self.spctl_rc, err=self.spctl_err)
        raise AssertionError(f"unexpected tool call: {args!r}")

    def _ditto(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.ditto_count += 1
        if self.ditto_rc != 0:
            return fx.done(args, self.ditto_rc, err="ditto: invented archive error\n")
        target = Path(args[-1])
        if self.ditto_make_symlink:
            real = target.parent / "target.bin"
            real.write_bytes(b"real")
            target.symlink_to(real)
            return fx.done(args, 0)
        payload = (
            self.ditto_write if self.ditto_count == 1 else self.ditto_release_write
        )
        if payload is not None:
            target.write_bytes(payload)
        return fx.done(args, 0)


def _plain_folder(folder: Path) -> None:
    """`make_private` without the mode, which Windows does not have."""
    folder.mkdir(parents=True, exist_ok=True)


class NotarizeCase(unittest.TestCase):
    """Shared temporary bundle, output folder, and scripted host for notarization tests."""

    def setUp(self) -> None:
        # Only the private folder needs POSIX; every step around it is checked everywhere.
        if sys.platform == "win32":
            stand_in = mock.patch.object(sa_notarize, "make_private", _plain_folder)
            stand_in.start()
            self.addCleanup(stand_in.stop)
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=fx.InventedSpec().executable
        )
        self.fake = _FakeNotaryTools()
        self.host = dataclasses.replace(self.kit.host, run=self.fake.run)
        self.root = self.kit.home.parent
        self.out_dir = self.root / "out"
        self.out_dir.mkdir(mode=0o755)
        self.bundle = self.out_dir / "Invented Example.app"
        self.bundle.mkdir()
        self.out_zip = self.out_dir / "Invented-Example.app.zip"

    def run_notarize(
        self,
        *,
        bundle: Path | None = None,
        profile: str = _PROFILE,
        out_zip: Path | None = None,
        work_dir: Path | None = None,
    ) -> sa_notarize.NotarizeResult:
        return sa_notarize.notarize_bundle(
            self.host,
            self.bundle if bundle is None else bundle,
            keychain_profile=profile,
            out_zip=self.out_zip if out_zip is None else out_zip,
            work_dir=work_dir,
        )


class HappyPathTest(NotarizeCase):
    """Full notarization pipeline: archive, submit, staple, validate, spctl, release zip."""

    def test_happy_path_runs_all_steps_and_returns_result(self) -> None:
        self.out_zip.write_bytes(b"stale-zip")
        result = sa_notarize.notarize_bundle(
            self.host,
            self.bundle,
            keychain_profile=_PROFILE,
            out_zip=self.out_zip,
        )
        self.assertEqual(result.zip_path, self.out_zip.resolve())
        self.assertEqual(result.submission_id, _SUBMISSION_ID)
        self.assertEqual(result.sha256, hashlib.sha256(_RELEASE_BYTES).hexdigest())
        self.assertEqual(self.out_zip.read_bytes(), _RELEASE_BYTES)

        self.assertEqual(len(self.fake.calls), 6)
        bundle_str = str(self.bundle.resolve())
        self.assertEqual(
            self.fake.calls[0][:5],
            [_DITTO, "-c", "-k", "--keepParent", bundle_str],
        )
        submit_zip = self.fake.calls[0][5]
        self.assertEqual(
            self.fake.calls[1],
            [
                _XCRUN,
                "notarytool",
                "submit",
                submit_zip,
                "--keychain-profile",
                _PROFILE,
                "--wait",
                "--output-format",
                "json",
            ],
        )
        self.assertEqual(self.fake.calls[2], [_XCRUN, "stapler", "staple", bundle_str])
        self.assertEqual(
            self.fake.calls[3], [_XCRUN, "stapler", "validate", bundle_str]
        )
        self.assertEqual(
            self.fake.calls[4], [_SPCTL, "-a", "-vv", "-t", "exec", bundle_str]
        )
        self.assertEqual(
            self.fake.calls[5][:5],
            [_DITTO, "-c", "-k", "--keepParent", bundle_str],
        )
        self.assertEqual(
            self.fake.timeouts,
            [
                sa_notarize.DITTO_TIMEOUT_S,
                sa_notarize.NOTARIZE_TIMEOUT_S,
                sa_notarize.STAPLER_TIMEOUT_S,
                sa_notarize.STAPLER_TIMEOUT_S,
                sa_notarize.SPCTL_TIMEOUT_S,
                sa_notarize.DITTO_TIMEOUT_S,
            ],
        )
        # Staging directory inside out_dir is removed after completion.
        leftovers = [
            p for p in self.out_dir.iterdir() if p.name.startswith(".notarize-")
        ]
        self.assertEqual(leftovers, [])

    def test_explicit_work_dir_is_made_private_and_staging_cleaned(self) -> None:
        work = self.root / "work-stage"
        result = sa_notarize.notarize_bundle(
            self.host,
            self.bundle,
            keychain_profile="Release.Profile_1-ok",
            out_zip=self.out_zip,
            work_dir=work,
        )
        self.assertEqual(result.zip_path, self.out_zip.resolve())
        self.assertTrue(work.is_dir())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
        self.assertEqual(list(work.iterdir()), [])

    def test_relative_work_dir_is_anchored_to_absolute_path(self) -> None:
        prev = Path.cwd()
        os.chdir(self.root)
        try:
            res = sa_notarize.notarize_bundle(
                self.host,
                self.bundle,
                keychain_profile=_PROFILE,
                out_zip=self.out_zip,
                work_dir=Path("rel-work/nested"),
            )
        finally:
            os.chdir(prev)
        self.assertEqual(res.zip_path, self.out_zip.resolve())
        submit_arg = Path(self.fake.calls[0][5])
        expected = (self.root / "rel-work" / "nested").resolve()
        self.assertTrue(
            submit_arg.is_absolute() and submit_arg.is_relative_to(expected)
        )
        self.assertEqual(list(expected.iterdir()), [])


class RefusalTest(NotarizeCase):
    """Invalid inputs are refused before any external tool runs."""

    def test_invalid_keychain_profiles_are_refused(self) -> None:
        bad = ["", "-leading-dash", "has space", "has\nnewline", "has/slash", "a" * 65]
        for profile in bad:
            with self.subTest(profile=profile):
                with self.assertRaises(app_bundle.Refused) as caught:
                    self.run_notarize(profile=profile)
                if profile.strip():
                    self.assertNotIn(profile, str(caught.exception))
        self.assertEqual(self.fake.calls, [])

    @unittest.skipUnless(fx.CAN_SYMLINK, fx.NO_SYMLINKS_REASON)
    def test_symlink_bundle_is_refused(self) -> None:
        real = self.out_dir / "Real.app"
        real.mkdir()
        self.bundle.rmdir()
        self.bundle.symlink_to(real)
        with self.assertRaises(app_bundle.Refused):
            self.run_notarize()
        self.assertEqual(self.fake.calls, [])

    @unittest.skipIf(sys.platform == "win32", "POSIX modes do not exist on Windows")
    def test_insecure_output_folder_is_refused(self) -> None:
        self.out_dir.chmod(0o777)
        with self.assertRaises(app_bundle.Refused):
            self.run_notarize()
        self.assertEqual(self.fake.calls, [])

    @unittest.skipIf(sys.platform == "win32", "POSIX modes do not exist on Windows")
    def test_work_dir_under_writable_parent_is_refused(self) -> None:
        shared = self.root / "shared-parent"
        shared.mkdir()
        shared.chmod(0o775)
        with self.assertRaises(app_bundle.Refused):
            self.run_notarize(work_dir=shared / "nested" / "work")
        self.assertEqual(self.fake.calls, [])

    def test_bundle_with_empty_or_dot_name_is_refused(self) -> None:
        for bad in (Path("/"), Path("."), Path("..")):
            with self.subTest(bundle=bad), self.assertRaises(app_bundle.Refused):
                self.run_notarize(bundle=bad)
        self.assertEqual(self.fake.calls, [])

    def test_out_zip_as_directory_or_empty_name_is_refused(self) -> None:
        dir_target = self.out_dir / "already_dir.zip"
        dir_target.mkdir()
        for bad in (dir_target, Path("/")):
            with self.subTest(out_zip=bad), self.assertRaises(app_bundle.Refused):
                self.run_notarize(out_zip=bad)
        self.assertEqual(self.fake.calls, [])

    @unittest.skipUnless(fx.CAN_SYMLINK, fx.NO_SYMLINKS_REASON)
    def test_out_zip_as_symlink_is_refused(self) -> None:
        real = self.out_dir / "real.zip"
        real.write_bytes(b"zip")
        self.out_zip.symlink_to(real)
        with self.assertRaises(app_bundle.Refused):
            self.run_notarize()
        self.assertEqual(self.fake.calls, [])


class FailureAndRedactionTest(NotarizeCase):
    """Tool failures, bad JSON, timeouts, redaction, and BaseException cleanup."""

    def test_ditto_failure_missing_empty_or_symlink_output_fails(self) -> None:
        self.fake.ditto_rc = 1
        with self.assertRaisesRegex(app_bundle.BuildFailed, "ditto failed"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        self.fake.ditto_rc = 0
        self.fake.ditto_write = None
        self.fake.ditto_count = 0
        with self.assertRaisesRegex(app_bundle.BuildFailed, "empty or missing"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        self.fake.ditto_write = b""
        self.fake.ditto_count = 0
        with self.assertRaisesRegex(app_bundle.BuildFailed, "empty or missing"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        if sys.platform != "win32":
            self.fake.ditto_make_symlink = True
            self.fake.ditto_count = 0
            with self.assertRaisesRegex(app_bundle.BuildFailed, "empty or missing"):
                sa_notarize.notarize_bundle(
                    self.host,
                    self.bundle,
                    keychain_profile=_PROFILE,
                    out_zip=self.out_zip,
                )

    def test_notarytool_invalid_status_raises_with_id_and_redaction(self) -> None:
        self.fake.notary_stdout = json.dumps(
            {
                "id": _SUBMISSION_ID,
                "status": "Invalid",
                "message": (
                    f"profile {_PROFILE} failed for {fx.FAKE_IDENTITY} "
                    f"at {self.kit.home}/secret.app"
                ),
            }
        )
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )
        msg = str(caught.exception)
        self.assertIn(_SUBMISSION_ID, msg)
        self.assertIn("Invalid", msg)
        self.assertNotIn(_PROFILE, msg)
        self.assertNotIn(str(self.kit.home), msg)
        self.assertNotIn(fx.FAKE_TEAM, msg)
        self.assertNotIn(fx.FAKE_NAME, msg)

    def test_notarytool_nonzero_and_malformed_json_cases(self) -> None:
        self.fake.notary_rc = 1
        self.fake.notary_stdout = json.dumps(
            {"id": _SUBMISSION_ID, "status": "Invalid"}
        )
        self.fake.notary_stderr = f"Error: profile {_PROFILE} rejected\n"
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )
        self.assertIn(_SUBMISSION_ID, str(caught.exception))
        self.assertNotIn(_PROFILE, str(caught.exception))

        self.fake.notary_stdout = "not-json"
        self.fake.notary_stderr = ""
        with self.assertRaisesRegex(app_bundle.BuildFailed, "exit 1"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        self.fake.notary_rc = 0
        for bad in ("not-json", "[]", json.dumps({"status": "Accepted"})):
            self.fake.notary_stdout = bad
            self.fake.ditto_count = 0
            with self.subTest(stdout=bad):
                with self.assertRaises(app_bundle.BuildFailed):
                    sa_notarize.notarize_bundle(
                        self.host,
                        self.bundle,
                        keychain_profile=_PROFILE,
                        out_zip=self.out_zip,
                    )

    def test_stapler_and_spctl_failures_redact_output(self) -> None:
        for attr, err_attr, expected in (
            ("staple_rc", "staple_err", "xcrun stapler staple failed"),
            ("validate_rc", "validate_err", "xcrun stapler validate failed"),
            ("spctl_rc", "spctl_err", "spctl failed"),
        ):
            with self.subTest(step=attr):
                fake = _FakeNotaryTools()
                setattr(fake, attr, 3)
                setattr(
                    fake,
                    err_attr,
                    f"rejected {fx.FAKE_IDENTITY} in {self.kit.home}/app ({_PROFILE})\n",
                )
                host = dataclasses.replace(self.kit.host, run=fake.run)
                with self.assertRaises(app_bundle.BuildFailed) as caught:
                    sa_notarize.notarize_bundle(
                        host,
                        self.bundle,
                        keychain_profile=_PROFILE,
                        out_zip=self.out_zip,
                    )
                msg = str(caught.exception)
                self.assertIn(expected, msg)
                self.assertNotIn(str(self.kit.home), msg)
                self.assertNotIn(fx.FAKE_TEAM, msg)
                self.assertNotIn(_PROFILE, msg)

    def test_timeout_oserror_and_atomic_write_error_raise_build_failed(self) -> None:
        self.fake.raise_on["xcrun notarytool submit"] = subprocess.TimeoutExpired(
            ["xcrun"], sa_notarize.NOTARIZE_TIMEOUT_S
        )
        with self.assertRaisesRegex(app_bundle.BuildFailed, "timed out"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        self.fake.raise_on.clear()
        self.fake.ditto_count = 0
        self.fake.raise_on[_SPCTL] = FileNotFoundError("spctl")
        with self.assertRaisesRegex(app_bundle.BuildFailed, f"could not run {_SPCTL}"):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

        self.fake.raise_on.clear()
        self.fake.ditto_count = 0
        with (
            mock.patch.object(
                sa_notarize.atomic_write,
                "replace_bytes",
                side_effect=OSError("disk full"),
            ),
            self.assertRaisesRegex(app_bundle.BuildFailed, "could not write"),
        ):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )

    def test_staging_cleaned_up_on_keyboard_interrupt(self) -> None:
        self.fake.raise_on["xcrun notarytool submit"] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )
        leftovers = [
            p for p in self.out_dir.iterdir() if p.name.startswith(".notarize-")
        ]
        self.assertEqual(leftovers, [])

    def test_whitespace_stderr_falls_back_to_stdout_and_id_is_redacted(self) -> None:
        self.fake.notary_stdout = json.dumps(
            {"id": f"bad-{_PROFILE}-{self.kit.home}/secret", "status": "Invalid"}
        )
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            sa_notarize.notarize_bundle(
                self.host, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )
        self.assertNotIn(_PROFILE, str(caught.exception))
        self.assertNotIn(str(self.kit.home), str(caught.exception))

        fake2 = _FakeNotaryTools()

        def run_ws(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if argv[0] == _SPCTL:
                return fx.done(argv, 3, out="stdout-diagnostic-detail\n", err="   \n")
            return fake2.run(argv, cwd=cwd, timeout=timeout)

        host2 = dataclasses.replace(self.kit.host, run=run_ws)
        with self.assertRaisesRegex(app_bundle.BuildFailed, "stdout-diagnostic-detail"):
            sa_notarize.notarize_bundle(
                host2, self.bundle, keychain_profile=_PROFILE, out_zip=self.out_zip
            )


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
