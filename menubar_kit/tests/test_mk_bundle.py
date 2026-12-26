"""mk_bundle: the build, the bundle it assembles, its Info.plist, and the identity's handling.

Every tool is a fake from `_mk_fixtures`, every path is under a temporary root, and the
signing identity is an invented one that must appear in no output. The generic steps'
own failures (a failed compile, codesign, an unwritable bundle, a refused setting, a
private folder) are tested in signed_app's suites, beside the code that holds them.
"""

from __future__ import annotations

import json
import plistlib
import stat
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The bundle folder's name.
_APP = "Example.app"


class BundleCase(unittest.TestCase):
    """A fresh kit per test, and an output folder under its root."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()

    def build(
        self,
        *,
        sign: bool = False,
        options: mk_bundle.BundleOptions = mk_bundle.DEFAULT_OPTIONS,
    ) -> int:
        """Run the build command against the kit, with the app's `options`."""
        return mk_bundle.run_build(
            self.kit.host,
            self.kit.layout,
            self.kit.package,
            self.out_dir,
            sign=sign,
            options=options,
        )

    def assert_identity_hidden(self) -> None:
        """Neither the fake identity's name nor its team ID reached any output."""
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class InfoPlistTest(BundleCase):
    """The Info.plist: a menu-bar app, and nothing it does not need."""

    def test_the_property_list_holds_exactly_its_keys(self) -> None:
        layout = self.kit.layout
        self.assertEqual(
            plistlib.loads(mk_bundle.info_plist(layout)),
            {
                "CFBundleIdentifier": "local.example.menubar",
                "CFBundleName": "Example",
                "CFBundleDisplayName": "Example",
                "CFBundleExecutable": "example-menubar",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": layout.version,
                "CFBundleVersion": layout.version,
                "LSMinimumSystemVersion": "14.0",
                # A menu-bar app: no Dock icon and no app menu.
                "LSUIElement": True,
            },
        )

    def test_no_apple_events_or_network_key(self) -> None:
        # The kit states neither reason; an app that needs one adds it itself.
        text = mk_bundle.info_plist(self.kit.layout).decode("utf-8")
        for key in (
            "NSAppleEventsUsageDescription",
            "NSAppTransportSecurity",
            "NSAllowsLocalNetworking",
            "NSLocalNetworkUsageDescription",
        ):
            with self.subTest(key=key):
                self.assertNotIn(key, text)


_POSIX_BUILD = "building a macOS .app bundle requires POSIX private folders"


class BuildTest(BundleCase):
    """`build` compiles outside the checkout and assembles the bundle exactly."""

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_bundle_holds_the_executable_and_the_property_list(self) -> None:
        self.assertEqual(self.build(), 0)
        bundle = self.out_dir / _APP
        self.assertEqual((bundle / fx.EXECUTABLE).read_bytes(), fx.BUILT_BYTES)
        self.assertEqual(
            (bundle / "Contents" / "Info.plist").read_bytes(),
            mk_bundle.info_plist(self.kit.layout),
        )
        self.assertIn(str(bundle), self.kit.out.getvalue())
        self.assertEqual(self.kit.log, ["build"])

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_package_is_the_one_the_caller_names(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        package = Path(swift[swift.index("--package-path") + 1])
        self.assertEqual(package, self.kit.package)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_bin_path_is_asked_of_swift(self) -> None:
        self.build()
        self.assertIn("--show-bin-path", self.kit.tools.calls[1])

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_scratch_folder_is_private_and_in_the_data_folder(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        scratch = Path(swift[swift.index("--scratch-path") + 1])
        self.assertEqual(
            scratch,
            mk_bundle.scratch_path(self.kit.host, self.kit.layout, self.kit.package),
        )
        self.assertEqual(scratch.parent, self.kit.paths.data_dir / ".scratch")
        for folder in (scratch.parent.parent, scratch.parent, scratch):
            with self.subTest(folder=folder):
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_two_packages_scratch_apart(self) -> None:
        other = fx.make_kit(self)
        mine = mk_bundle.scratch_path(self.kit.host, self.kit.layout, self.kit.package)
        theirs = mk_bundle.scratch_path(other.host, self.kit.layout, other.package)
        self.assertNotEqual(mine.name, theirs.name)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_sign_signs_verifies_and_never_prints_the_identity(self) -> None:
        self.kit.write_identity()
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])
        self.assertIn("signed and verified", self.kit.out.getvalue())
        self.assert_identity_hidden()

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_verify_is_strict(self) -> None:
        self.kit.write_identity()
        self.build(sign=True)
        self.assertEqual(
            self.kit.tools.calls[-1][:3], ["codesign", "--verify", "--strict"]
        )

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_sign_without_a_setting_falls_back_to_adhoc_with_warning(self) -> None:
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])
        (sign_call,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign_call[sign_call.index("--sign") + 1], "-")
        self.assertIn("ad-hoc", self.kit.err.getvalue())

    def test_sign_with_a_malformed_setting_is_refused_before_building(self) -> None:
        self.kit.paths.signing_config.parent.mkdir(parents=True, exist_ok=True)
        self.kit.paths.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(mk_bundle.Refused):
            self.build(sign=True)
        self.assertEqual(self.kit.log, [])

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_build_bundle_without_an_identity_leaves_the_bundle_unsigned(self) -> None:
        bundle = mk_bundle.build_bundle(
            self.kit.host, self.kit.layout, self.kit.package, self.out_dir, None
        )
        self.assertEqual(bundle, self.out_dir / _APP)
        self.assertEqual(self.kit.log, ["build"])


@unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
class HardenedRuntimeTest(BundleCase):
    """The hardened runtime is the app's choice, and off unless it asks."""

    def sign_call(self) -> list[str]:
        """The one codesign call that signed."""
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        return sign

    def test_a_plain_build_signs_without_the_hardened_runtime(self) -> None:
        self.kit.write_identity()
        self.assertEqual(self.build(sign=True), 0)
        self.assertNotIn("--options", self.sign_call())

    def test_an_app_that_asks_is_signed_with_the_hardened_runtime(self) -> None:
        # The loader then ignores DYLD_ variables and loads only Apple's or the app's
        # own team's libraries into the app.
        self.kit.write_identity()
        options = mk_bundle.BundleOptions(hardened_runtime=True)
        self.assertEqual(self.build(sign=True, options=options), 0)
        sign = self.sign_call()
        self.assertEqual(sign[sign.index("--options") + 1], "runtime")


class BundleOptionsTest(BundleCase):
    """An app's Info.plist keys and resources reach the bundle; the defaults add none."""

    def test_the_default_property_list_is_signed_apps_plain_one(self) -> None:
        # The bytes every tray built before options existed.
        self.assertEqual(
            mk_bundle.info_plist(self.kit.layout),
            app_bundle.info_plist(self.kit.layout),
        )

    def test_the_prompt_and_extra_keys_reach_the_property_list(self) -> None:
        options = mk_bundle.BundleOptions(
            automation_prompt="Example drives no other app.",
            plist_extra={
                "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
                "CFBundleIconFile": "Example",
            },
        )
        made = plistlib.loads(mk_bundle.info_plist(self.kit.layout, options))
        self.assertEqual(
            made["NSAppleEventsUsageDescription"], "Example drives no other app."
        )
        self.assertEqual(
            made["NSAppTransportSecurity"], {"NSAllowsLocalNetworking": True}
        )
        self.assertEqual(made["CFBundleIconFile"], "Example")
        self.assertIs(made["LSUIElement"], True)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_resources_are_made_after_the_compile_and_copied(self) -> None:
        seen: list[Path] = []

        def icon(_host: object, scratch: Path) -> Mapping[str, Path]:
            # The compile has already put its product in the scratch folder.
            built = scratch / "release" / self.kit.layout.executable
            self.assertEqual(built.read_bytes(), fx.BUILT_BYTES)
            seen.append(scratch)
            made = scratch / "Example.icns"
            made.write_bytes(b"invented icon\n")
            return {"Example.icns": made}

        options = mk_bundle.BundleOptions(resources=icon)
        self.assertEqual(self.build(options=options), 0)
        resource = self.out_dir / _APP / "Contents" / "Resources" / "Example.icns"
        self.assertEqual(resource.read_bytes(), b"invented icon\n")
        scratch = mk_bundle.scratch_path(
            self.kit.host, self.kit.layout, self.kit.package
        )
        self.assertEqual(seen, [scratch])

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_the_default_bundle_has_no_resources_folder(self) -> None:
        self.assertEqual(self.build(), 0)
        self.assertFalse((self.out_dir / _APP / "Contents" / "Resources").exists())

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_explicit_identity_signs_without_signing_config(self) -> None:
        self.assertFalse(self.kit.paths.signing_config.exists())
        code = mk_bundle.run_build(
            self.kit.host,
            self.kit.layout,
            self.kit.package,
            self.out_dir,
            sign=False,
            identity="-",
        )
        self.assertEqual(code, 0)
        self.assertIn("signed and verified", self.kit.out.getvalue())


class PortableBundleOptionsTest(BundleCase):
    """Entitlements, secure_timestamp, and homebrew-runtime.json handling."""

    def sign_call(self) -> list[str]:
        """The one codesign call that signed."""
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        return sign

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_entitlements_and_secure_timestamp_forward_to_codesign(self) -> None:
        self.kit.write_identity()
        entitlements = self.kit.home / "entitlements.plist"
        entitlements.write_text(
            "<plist version='1.0'><dict/></plist>\n",
            encoding="utf-8",
            newline="\n",
        )
        options = mk_bundle.BundleOptions(
            hardened_runtime=True,
            entitlements=entitlements,
            secure_timestamp=True,
        )
        self.assertEqual(self.build(sign=True, options=options), 0)
        sign = self.sign_call()
        self.assertIn("--timestamp", sign)
        self.assertNotIn("--timestamp=none", sign)
        self.assertEqual(sign[sign.index("--entitlements") + 1], str(entitlements))

    def test_secure_timestamp_with_adhoc_identity_is_refused_before_build(self) -> None:
        options = mk_bundle.BundleOptions(secure_timestamp=True)
        with self.assertRaises(mk_bundle.Refused):
            self.build(sign=True, options=options)
        self.assertEqual(self.kit.log, [])
        self.assertFalse(
            any(c[0] in ("swift", "codesign") for c in self.kit.tools.calls)
        )

    def test_validate_notarize_profile_accepts_and_rejects_tokens(self) -> None:
        self.assertEqual(
            mk_bundle.validate_notarize_profile("release.profile_1-ok"),
            "release.profile_1-ok",
        )
        for bad in ("", "-leading-dash", "has space", "a" * 65, "bad/slash"):
            with self.subTest(bad=bad), self.assertRaises(mk_bundle.Refused):
                mk_bundle.validate_notarize_profile(bad)

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_homebrew_runtime_writes_sorted_ascii_json_resource(self) -> None:
        self.kit.write_identity()
        options = mk_bundle.BundleOptions(
            hardened_runtime=True,
            homebrew_runtime={
                "formula": "example-tool",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/menubar/menubar.py",
                "scripts": {"helper": "libexec/helper/helper.py"},
                "tap": "example-owner/tap",
            },
        )
        self.assertEqual(self.build(sign=True, options=options), 0)
        runtime_file = (
            self.out_dir
            / _APP
            / "Contents"
            / "Resources"
            / mk_bundle.HOMEBREW_RUNTIME_RESOURCE
        )
        self.assertTrue(runtime_file.is_file())
        parsed = json.loads(runtime_file.read_text(encoding="utf-8"))
        self.assertEqual(
            parsed,
            {
                "formula": "example-tool",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/menubar/menubar.py",
                "scripts": {"helper": "libexec/helper/helper.py"},
                "tap": "example-owner/tap",
            },
        )

    def test_homebrew_runtime_accepts_what_a_formula_ships(self) -> None:
        runtime: dict[str, object] = {
            "formula": "example-tool",
            "python_rel": "libexec/venv/bin/python",
            "script_rel": "libexec/menubar/menubar.py",
            "scripts": {"helper": "libexec/helper/helper.py"},
            "tap": "example-owner/tap",
        }
        self.assertEqual(mk_bundle.validate_homebrew_runtime(runtime), runtime)
        del runtime["tap"], runtime["scripts"]
        self.assertEqual(mk_bundle.validate_homebrew_runtime(runtime), runtime)

    def test_homebrew_runtime_rejects_invalid_metadata_before_building(self) -> None:
        bad_cases: list[Mapping[str, object]] = [
            {
                "formula": "../bad",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "foo_bar",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "foo.bar",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "foo--bar",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "foo-",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "1tool",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "good",
                "python_rel": "/usr/bin/python3",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "good",
                "python_rel": "libexec/../bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "good",
                "python_rel": "bin/python",
                "script_rel": "libexec/a.py",
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "",
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
                "extra": "nope",
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
                "scripts": {"bad key": "libexec/x.py"},
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
                "scripts": {"ok": "../escape.py"},
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
                "scripts": "not-a-map",
            },
            {
                "formula": "good",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
                "tap": "invalid",
            },
            {
                "formula": 123,
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/a.py",
            },
        ]
        for payload in bad_cases:
            with self.subTest(payload=payload):
                options = mk_bundle.BundleOptions(homebrew_runtime=payload)
                with self.assertRaises(mk_bundle.Refused):
                    self.build(options=options)
        self.assertEqual(self.kit.log, [])

    @unittest.skipIf(sys.platform == "win32", _POSIX_BUILD)
    def test_homebrew_runtime_refuses_colliding_resource_name(self) -> None:
        def colliding(_host: object, scratch: Path) -> Mapping[str, Path]:
            other = scratch / mk_bundle.HOMEBREW_RUNTIME_RESOURCE
            other.write_text("{}\n", encoding="utf-8", newline="\n")
            return {mk_bundle.HOMEBREW_RUNTIME_RESOURCE: other}

        options = mk_bundle.BundleOptions(
            resources=colliding,
            homebrew_runtime={
                "formula": "example-tool",
                "python_rel": "libexec/venv/bin/python",
                "script_rel": "libexec/menubar/menubar.py",
            },
        )
        with self.assertRaises(mk_bundle.Refused):
            self.build(options=options)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
