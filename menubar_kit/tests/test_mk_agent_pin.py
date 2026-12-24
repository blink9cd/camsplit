"""mk_agent's settings_for and bundle options: the signer pinned, the options built in.

`AppInstall.settings_for` makes the settings document from the designated requirement
of the bundle install has just built and signed, read before anything running is
touched; `AppInstall.bundle` carries the app's `BundleOptions` into that build. Every
tool and launchd are fakes from `_mk_fixtures`; the requirement is signed_app's invented
one, which names the invented identity, so it must reach no output.
"""

from __future__ import annotations

import json
import plistlib
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The bytes an earlier install left as the app's executable.
OLD_BYTES = b"the earlier install\n"
#: The swap itself, kept before each test logs it.
REAL_SWAP = mk_agent.swap_in
#: The app's note for an install that stopped the old app and then failed.
STOPPED_NOTE = "Example is stopped until the next login or a re-run of install"


def pinned_settings(requirement: str) -> bytes:
    """An invented settings document recording `requirement`."""
    return json.dumps({"requirement": requirement}).encode("utf-8") + b"\n"


class PinCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting, and the swap logged."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()
        self.seen: list[str] = []

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            REAL_SWAP(staged, final)

        patcher = mock.patch.object(mk_agent, "swap_in", logged_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings_for(self, requirement: str) -> bytes:
        """Note the requirement install hands over, and make the document from it."""
        self.seen.append(requirement)
        return pinned_settings(requirement)

    def spec(
        self, *, options: mk_bundle.BundleOptions = mk_bundle.DEFAULT_OPTIONS
    ) -> mk_agent.AppInstall:
        """An install that pins its signer, building with `options`."""
        return mk_agent.AppInstall(
            settings_for=self.settings_for,
            environment={},
            stopped_note=STOPPED_NOTE,
            bundle=options,
        )

    def install(self, spec: mk_agent.AppInstall | None = None) -> int:
        """Run install against the kit, pinning the signer unless `spec` says otherwise."""
        return mk_agent.install_app(
            self.kit.host, self.kit.layout, self.kit.package, spec or self.spec()
        )


_POSIX_INSTALL = "install_app requires POSIX private folders"


class SettingsForTest(PinCase):
    """The settings are made from the staged bundle's designated requirement."""

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_the_staged_bundles_requirement_makes_the_settings(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertEqual(self.seen, [fx.FAKE_REQUIREMENT])
        self.assertEqual(
            self.kit.paths.settings_file.read_bytes(),
            pinned_settings(fx.FAKE_REQUIREMENT),
        )
        mode = stat.S_IMODE(self.kit.paths.settings_file.stat().st_mode)
        self.assertEqual(mode, 0o600)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_the_requirement_is_read_from_the_staged_bundle(self) -> None:
        self.install()
        (display,) = [call for call in self.kit.tools.calls if "-d" in call]
        self.assertEqual(display[:3], ["codesign", "-d", "-r-"])
        self.assertEqual(Path(display[-1]).parent.name, f".staging-{fx.PID}")

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_it_is_read_after_the_verify_and_before_the_old_agent_stops(self) -> None:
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
                "display",
                "bootout",
                "swap",
                "lsregister -f Example.app",
                "bootout",
                "bootstrap",
            ],
        )

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_requirement_that_cannot_be_read_keeps_the_old_app(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.kit.tools.display_rc = 1
        with self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("designated requirement", str(caught.exception))
        self.assertNotIn(STOPPED_NOTE, str(caught.exception))
        self.assertNotIn("bootout", self.kit.log)
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)
        self.assertEqual(self.kit.paths.settings_file.read_bytes(), b"{}\n")
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_the_requirement_never_reaches_any_output(self) -> None:
        self.install()
        for secret in (
            fx.FAKE_REQUIREMENT,
            fx.FAKE_IDENTITY,
            fx.FAKE_NAME,
            fx.FAKE_TEAM,
        ):
            self.assertNotIn(secret, self.kit.output())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_plain_settings_read_no_requirement(self) -> None:
        # An install with plain settings: no codesign display at all.
        spec = mk_agent.AppInstall(
            settings=b'{"format": 1}\n', environment={}, stopped_note=STOPPED_NOTE
        )
        self.assertEqual(self.install(spec), 0)
        self.assertNotIn("display", self.kit.log)
        self.assertEqual(self.seen, [])

    def test_a_spec_takes_exactly_one_settings_source(self) -> None:
        with self.assertRaises(ValueError):
            mk_agent.AppInstall(environment={}, stopped_note=STOPPED_NOTE)
        with self.assertRaises(ValueError):
            mk_agent.AppInstall(
                settings=b"{}\n",
                settings_for=self.settings_for,
                environment={},
                stopped_note=STOPPED_NOTE,
            )


@unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
class BundleThroughInstallTest(PinCase):
    """The app's bundle options reach the bundle install builds and swaps in."""

    def test_the_hardened_runtime_reaches_the_installs_signature(self) -> None:
        options = mk_bundle.BundleOptions(hardened_runtime=True)
        self.assertEqual(self.install(self.spec(options=options)), 0)
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign[sign.index("--options") + 1], "runtime")

    def test_the_plist_keys_and_resources_reach_the_installed_bundle(self) -> None:
        def icon(_host: object, scratch: Path) -> dict[str, Path]:
            made = scratch / "Example.icns"
            made.write_bytes(b"invented icon\n")
            return {"Example.icns": made}

        options = mk_bundle.BundleOptions(
            plist_extra={"CFBundleIconFile": "Example"}, resources=icon
        )
        self.assertEqual(self.install(self.spec(options=options)), 0)
        contents = self.kit.paths.app_bundle / "Contents"
        plist = plistlib.loads((contents / "Info.plist").read_bytes())
        self.assertEqual(plist["CFBundleIconFile"], "Example")
        icns = contents / "Resources" / "Example.icns"
        self.assertEqual(icns.read_bytes(), b"invented icon\n")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
