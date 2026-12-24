"""The signing output folder's safety, and the system tools run by absolute path.

Regression tests for the security review of the signed-app build: `sign_bundle` refuses
to sign in an output folder another user could write in or owns, since a bundle there
could be swapped between assembly and signing; and codesign, sips and iconutil run from
``/usr/bin``, never whichever copy comes first on ``PATH``, while swift and git stay PATH
lookups. Every path is under a temporary root and every name is invented.
"""

from __future__ import annotations

import os
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_location  # noqa: E402 - on sys.path once _app_fixtures is imported

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"
_SHARED_READ_MODE = 0o755


def _another_uid() -> int:
    """A user id that is not the running user's; Windows has no POSIX uid to differ."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 1
    return os.getuid() + 1


class SignOutFolderTest(unittest.TestCase):
    """L4: an output folder of another user's, or one others may write, is never signed in."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=fx.InventedSpec().executable
        )
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()
        self.bundle = self.out_dir / "Invented Example.app"
        self.bundle.mkdir()

    def sign(self) -> None:
        """sign_bundle on the invented bundle with the fake identity."""
        app_bundle.sign_bundle(self.kit.host, self.bundle, fx.FAKE_IDENTITY)

    def refused(self) -> str:
        """The Refused message, asserting no codesign call was made."""
        with self.assertRaises(app_bundle.Refused) as caught:
            self.sign()
        self.assertEqual(self.kit.tools.calls, [])
        self.assertNotIn(fx.FAKE_IDENTITY, str(caught.exception))
        return str(caught.exception)

    def test_a_safe_output_folder_is_signed_in(self) -> None:
        self.out_dir.chmod(_SHARED_READ_MODE)
        self.sign()
        self.assertEqual(self.kit.log[-2:], ["sign", "verify"])

    @unittest.skipIf(
        sys.platform == "win32", "POSIX directory modes do not exist on Windows"
    )
    def test_a_group_or_other_writable_output_folder_is_refused(self) -> None:
        for mode in (0o775, 0o757, 0o1777):
            self.out_dir.chmod(mode)
            with self.subTest(mode=f"{mode:04o}"):
                text = self.refused()
                self.assertIn(f"mode {mode:04o}", text)
                self.assertIn("chmod go-w", text)

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_an_output_folder_of_another_user_is_refused(self) -> None:
        with mock.patch.object(app_bundle.os, "getuid", return_value=_another_uid()):
            self.assertIn("belongs to another user", self.refused())

    def test_an_output_folder_that_cannot_be_checked_is_refused(self) -> None:
        self.bundle.rmdir()
        self.out_dir.rmdir()
        self.assertIn("could not check the output folder", self.refused())

    def test_a_missing_bundle_is_refused(self) -> None:
        self.bundle.rmdir()
        self.assertIn("could not check bundle", self.refused())

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_a_bundle_of_another_user_is_refused(self) -> None:
        real_lstat = Path.lstat
        target = self.bundle.resolve()

        def fake_lstat(path: Path) -> os.stat_result:
            info = real_lstat(path)
            if path.resolve() == target:
                return os.stat_result(
                    (
                        info.st_mode,
                        info.st_ino,
                        info.st_dev,
                        info.st_nlink,
                        _another_uid(),
                        info.st_gid,
                        info.st_size,
                        info.st_atime,
                        info.st_mtime,
                        info.st_ctime,
                    )
                )
            return info

        with mock.patch.object(Path, "lstat", fake_lstat):
            self.assertIn("belongs to another user", self.refused())

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_a_symlinked_bundle_is_refused(self) -> None:
        real_bundle = self.out_dir / "Real.app"
        real_bundle.mkdir()
        self.bundle.rmdir()
        self.bundle.symlink_to(real_bundle)
        self.assertIn("not a real bundle folder", self.refused())

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_symlinked_entitlements_file_is_refused(self) -> None:
        real_ent = self.out_dir / "real.entitlements"
        real_ent.write_bytes(b"<plist/>")
        link_ent = self.out_dir / "link.entitlements"
        link_ent.symlink_to(real_ent)
        with self.assertRaises(app_bundle.Refused):
            app_bundle.sign_bundle(
                self.kit.host,
                self.bundle,
                fx.FAKE_IDENTITY,
                entitlements=link_ent,
            )

    def test_read_identity_rejects_adhoc_when_allow_adhoc_is_false(self) -> None:
        config = self.kit.home / "signing.toml"
        config.write_text('identity = "-"\n', encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(app_bundle.Refused, "ad-hoc"):
            app_bundle.read_identity(self.kit.host, config, allow_adhoc=False)

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_swift_build_refuses_symlinked_product(self) -> None:
        scratch = self.kit.home / "scratch"
        scratch.mkdir()
        release = scratch / "release"
        release.mkdir()
        real_bin = self.kit.home / "outside"
        real_bin.write_bytes(b"bin")
        product = release / fx.InventedSpec().executable

        def fake_run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> fx.subprocess.CompletedProcess[str]:
            if "--show-bin-path" in argv:
                return fx.done(argv, 0, f"{release}\n")
            if not product.exists() and not product.is_symlink():
                product.symlink_to(real_bin)
            return fx.done(argv, 0)

        host = fx.app_host.Host(
            home=self.kit.host.home,
            uid=self.kit.host.uid,
            pid=self.kit.host.pid,
            script=self.kit.host.script,
            now=self.kit.host.now,
            clock=self.kit.host.clock,
            sleep=self.kit.host.sleep,
            launchctl=self.kit.host.launchctl,
            run=fake_run,
            out=self.kit.host.out,
            err=self.kit.host.err,
            fstab=self.kit.host.fstab,
        )
        with self.assertRaises(app_bundle.BuildFailed):
            app_bundle.swift_build(
                host, self.kit.home / "pkg", scratch, fx.InventedSpec().executable
            )

    def test_swift_build_refuses_product_outside_scratch(self) -> None:
        scratch = self.kit.home / "scratch"
        scratch.mkdir()
        outside = self.kit.home / "outside-bin"
        outside.mkdir()
        (outside / fx.InventedSpec().executable).write_bytes(b"bin")

        def fake_run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> fx.subprocess.CompletedProcess[str]:
            if "--show-bin-path" in argv:
                return fx.done(argv, 0, f"{outside}\n")
            return fx.done(argv, 0)

        host = fx.app_host.Host(
            home=self.kit.host.home,
            uid=self.kit.host.uid,
            pid=self.kit.host.pid,
            script=self.kit.host.script,
            now=self.kit.host.now,
            clock=self.kit.host.clock,
            sleep=self.kit.host.sleep,
            launchctl=self.kit.host.launchctl,
            run=fake_run,
            out=self.kit.host.out,
            err=self.kit.host.err,
            fstab=self.kit.host.fstab,
        )
        with self.assertRaisesRegex(app_bundle.BuildFailed, "outside the scratch"):
            app_bundle.swift_build(
                host, self.kit.home / "pkg", scratch, fx.InventedSpec().executable
            )

    @unittest.skipIf(
        sys.platform == "win32", "POSIX directory modes do not exist on Windows"
    )
    def test_require_app_folder_refuses_group_writable_and_other_owner_ancestors(
        self,
    ) -> None:
        data_dir = self.kit.home / "data"
        data_dir.mkdir(mode=0o700)
        uid = data_dir.lstat().st_uid
        shared = self.kit.home / "shared"
        shared.mkdir()
        shared.chmod(0o775)
        apps = shared / "Applications"
        apps.mkdir(mode=0o755)
        with self.assertRaises(app_bundle.Refused):
            app_location.require_app_folder(apps, data_dir, uid)

        parent = self.kit.home / "other-owner"
        parent.mkdir(mode=0o755)
        apps2 = parent / "Applications"
        apps2.mkdir(mode=0o755)
        real_lstat = Path.lstat
        parent_resolved = parent.resolve()

        def fake_lstat(path: Path) -> os.stat_result:
            info = real_lstat(path)
            if path == parent_resolved:
                return os.stat_result(
                    (
                        info.st_mode,
                        info.st_ino,
                        info.st_dev,
                        info.st_nlink,
                        uid + 99,
                        info.st_gid,
                        info.st_size,
                        info.st_atime,
                        info.st_mtime,
                        info.st_ctime,
                    )
                )
            return info

        with (
            mock.patch.object(Path, "lstat", fake_lstat),
            self.assertRaisesRegex(app_bundle.Refused, "belongs to another user"),
        ):
            app_location.require_app_folder(apps2, data_dir, uid)


class SystemToolTest(unittest.TestCase):
    """L5: the real host runs codesign, sips and iconutil from /usr/bin."""

    def test_each_system_tool_is_pinned_to_usr_bin(self) -> None:
        for name in ("codesign", "sips", "iconutil"):
            with self.subTest(tool=name):
                self.assertEqual(
                    app_host.system_tool_argv([name, "-x"]), [f"/usr/bin/{name}", "-x"]
                )

    def test_swift_git_and_absolute_paths_are_left_as_given(self) -> None:
        for argv in (
            ["swift", "build"],
            ["git", "-C", "x"],
            ["/opt/x/codesign", "-v"],
        ):
            with self.subTest(tool=argv[0]):
                self.assertEqual(app_host.system_tool_argv(argv), argv)


class SecureTimestampTest(unittest.TestCase):
    """Secure timestamping for Developer ID notarization in sign_argv and sign_bundle."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=fx.InventedSpec().executable
        )
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()
        self.bundle = self.out_dir / "Invented Example.app"
        self.bundle.mkdir()

    def test_sign_argv_default_and_false_emit_timestamp_none(self) -> None:
        default_argv = app_bundle.sign_argv(self.bundle, fx.FAKE_IDENTITY)
        false_argv = app_bundle.sign_argv(
            self.bundle, fx.FAKE_IDENTITY, secure_timestamp=False
        )
        self.assertIn("--timestamp=none", default_argv)
        self.assertNotIn("--timestamp", default_argv)
        self.assertEqual(default_argv, false_argv)

    def test_sign_argv_secure_timestamp_emits_timestamp(self) -> None:
        argv = app_bundle.sign_argv(
            self.bundle,
            fx.FAKE_IDENTITY,
            hardened_runtime=True,
            secure_timestamp=True,
        )
        self.assertIn("--timestamp", argv)
        self.assertNotIn("--timestamp=none", argv)
        self.assertEqual(
            argv,
            [
                "codesign",
                "--force",
                "--sign",
                fx.FAKE_IDENTITY,
                "--timestamp",
                "--options",
                "runtime",
                str(self.bundle),
            ],
        )

    def test_sign_bundle_forwards_secure_timestamp(self) -> None:
        app_bundle.sign_bundle(
            self.kit.host,
            self.bundle,
            fx.FAKE_IDENTITY,
            hardened_runtime=True,
            secure_timestamp=True,
        )
        sign_call = self.kit.tools.calls[0]
        self.assertIn("--timestamp", sign_call)
        self.assertNotIn("--timestamp=none", sign_call)

    def test_sign_bundle_refuses_adhoc_identity_with_secure_timestamp(self) -> None:
        with self.assertRaisesRegex(app_bundle.Refused, "ad-hoc"):
            app_bundle.sign_bundle(
                self.kit.host,
                self.bundle,
                app_bundle.ADHOC_IDENTITY,
                secure_timestamp=True,
            )
        self.assertEqual(self.kit.tools.calls, [])


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
