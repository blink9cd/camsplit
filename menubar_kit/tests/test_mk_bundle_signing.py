"""mk_bundle's `signing_config`: a build that names its own identity file gets that one.

A release build names a Developer ID setting this way, so the layout's default setting
can stay on the development identity. Every tool is a fake from `_mk_fixtures`, every
path is under a temporary root, and both identities are invented.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: Why bundle-build tests skip on Windows.
_POSIX_BUILD = "building a macOS .app bundle requires POSIX private folders"


class NamedSigningConfigTest(unittest.TestCase):
    """`signing_config` names the file the identity is read from, for this build only."""

    #: An invented release identity, unlike the one the default setting holds.
    RELEASE = "Example Release Identity"

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"

    def named_build(self, signing_config: str, *, sign: bool = True) -> int:
        """Run the build with `signing_config` as its option's text."""
        return mk_bundle.run_build(
            self.kit.host,
            self.kit.layout,
            self.kit.package,
            self.out_dir,
            sign=sign,
            signing_config=signing_config,
        )

    def write_release(self) -> Path:
        """Write a release setting beside the default one, which names another identity."""
        self.kit.write_identity()
        release = self.kit.paths.signing_config.with_name("release-signing.toml")
        release.write_bytes(f'identity = "{self.RELEASE}"\n'.encode())
        return release

    def assert_signed_with_release(self) -> None:
        """The one signing call named the release identity."""
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign[sign.index("--sign") + 1], self.RELEASE)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_an_absolute_path_replaces_the_default_setting(self) -> None:
        self.assertEqual(self.named_build(str(self.write_release())), 0)
        self.assert_signed_with_release()

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_a_leading_tilde_is_the_hosts_home(self) -> None:
        relative = self.write_release().relative_to(self.kit.home)
        self.assertEqual(self.named_build(f"~/{relative.as_posix()}"), 0)
        self.assert_signed_with_release()

    def test_a_named_file_that_is_absent_is_refused_not_signed_ad_hoc(self) -> None:
        self.kit.write_identity()
        for named in (str(self.kit.home / "absent.toml"), "~/absent.toml"):
            with (
                self.subTest(named=named),
                self.assertRaisesRegex(mk_bundle.Refused, "no signing identity is set"),
            ):
                self.named_build(named)
        self.assertFalse(self.out_dir.exists())

    def test_a_named_file_needs_a_signed_build(self) -> None:
        release = str(self.write_release())
        with self.assertRaisesRegex(mk_bundle.Refused, "--signing-config"):
            self.named_build(release, sign=False)
        self.assertEqual(self.kit.tools.calls, [])

    def test_a_named_file_and_an_explicit_identity_are_refused_together(self) -> None:
        with self.assertRaisesRegex(mk_bundle.Refused, "not both"):
            mk_bundle.run_build(
                self.kit.host,
                self.kit.layout,
                self.kit.package,
                self.out_dir,
                sign=True,
                identity="-",
                signing_config=str(self.write_release()),
            )
        self.assertEqual(self.kit.tools.calls, [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
