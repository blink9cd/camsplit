"""app_bundle.assemble's `resources`, and the bound on read_identity's git queries.

Kept beside `test_app_bundle`, whose kit it shares. Every path is under a temporary root
and every name is invented.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import swgate_signing  # noqa: E402 - on sys.path once _app_fixtures is imported

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"


class ResourcesTest(unittest.TestCase):
    """With resources each is copied under its name; with none the bundle is as before."""

    def setUp(self) -> None:
        self.bundle_info = fx.InventedSpec()
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=self.bundle_info.executable
        )
        root = self.kit.home.parent
        self.out_dir = root / "out"
        self.out_dir.mkdir()
        self.built = app_bundle.swift_build(
            self.kit.host,
            self.kit.host.script.parent / "app",
            root / "scratch",
            self.bundle_info.executable,
        )
        self.icon = root / "invented.icns"
        self.icon.write_bytes(b"an invented icon\n")
        self.plist = app_bundle.info_plist(self.bundle_info)

    def assemble(self, **resources: Path) -> Path:
        """Assemble the invented bundle with `resources`."""
        return app_bundle.assemble(
            self.bundle_info, self.out_dir, self.built, self.plist, resources=resources
        )

    def test_a_resource_is_copied_under_its_name(self) -> None:
        bundle = self.assemble(**{"AppIcon.icns": self.icon})
        copied = bundle / "Contents" / "Resources" / "AppIcon.icns"
        self.assertEqual(copied.read_bytes(), b"an invented icon\n")

    def test_no_resources_makes_no_resources_folder(self) -> None:
        bundle = app_bundle.assemble(
            self.bundle_info, self.out_dir, self.built, self.plist
        )
        self.assertFalse((bundle / "Contents" / "Resources").exists())

    def test_a_name_that_is_not_one_file_name_is_refused(self) -> None:
        for name in ("a/b.icns", ".", "..", ""):
            with self.subTest(name=name), self.assertRaises(app_bundle.Refused):
                self.assemble(**{name: self.icon})
        self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_a_resource_that_cannot_be_copied_fails(self) -> None:
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            self.assemble(**{"AppIcon.icns": self.icon.parent / "absent.icns"})
        self.assertIn("could not assemble", str(caught.exception))

    def test_a_directory_resource_is_copied_recursively(self) -> None:
        web = self.icon.parent / "web"
        (web / "assets" / "deep").mkdir(parents=True)
        (web / "index.html").write_bytes(b"<h1>hello</h1>\n")
        (web / "assets" / "app.js").write_bytes(b"console.log(1);\n")
        (web / "assets" / "deep" / "style.css").write_bytes(b"body {}\n")
        bundle = self.assemble(web=web)
        dest = bundle / "Contents" / "Resources" / "web"
        self.assertEqual(
            (dest / "index.html").read_text(encoding="utf-8"), "<h1>hello</h1>\n"
        )
        self.assertEqual(
            (dest / "assets" / "app.js").read_text(encoding="utf-8"),
            "console.log(1);\n",
        )
        self.assertEqual(
            (dest / "assets" / "deep" / "style.css").read_text(encoding="utf-8"),
            "body {}\n",
        )

    def test_an_empty_directory_resource_creates_the_empty_folder(self) -> None:
        empty = self.icon.parent / "empty_dir"
        empty.mkdir()
        bundle = self.assemble(empty_dir=empty)
        dest = bundle / "Contents" / "Resources" / "empty_dir"
        self.assertTrue(dest.is_dir())
        self.assertEqual(list(dest.iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_a_symlink_file_resource_is_refused(self) -> None:
        link = self.icon.parent / "link.icns"
        link.symlink_to(self.icon)
        with self.assertRaisesRegex(app_bundle.Refused, "symlink"):
            self.assemble(**{"AppIcon.icns": link})
        self.assertEqual(list(self.out_dir.iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_a_symlink_directory_resource_is_refused(self) -> None:
        real_dir = self.icon.parent / "real_web"
        real_dir.mkdir()
        link_dir = self.icon.parent / "link_web"
        link_dir.symlink_to(real_dir)
        with self.assertRaisesRegex(app_bundle.Refused, "symlink"):
            self.assemble(web=link_dir)
        self.assertEqual(list(self.out_dir.iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_a_symlink_inside_a_directory_resource_is_refused(self) -> None:
        cases = ("file_link", "dir_link", "broken_link")
        for kind in cases:
            with self.subTest(kind=kind):
                web = self.icon.parent / f"web_{kind}"
                sub = web / "sub"
                sub.mkdir(parents=True)
                (web / "index.html").write_bytes(b"ok")
                if kind == "file_link":
                    (sub / "linked.txt").symlink_to(self.icon)
                elif kind == "dir_link":
                    other = self.icon.parent / "other_dir"
                    other.mkdir(exist_ok=True)
                    (sub / "linked_dir").symlink_to(other)
                else:
                    (sub / "broken").symlink_to(self.icon.parent / "nonexistent")
                with self.assertRaisesRegex(app_bundle.Refused, "symlink"):
                    self.assemble(web=web)
                self.assertEqual(list(self.out_dir.iterdir()), [])


class AdhocIdentityTest(unittest.TestCase):
    """read_identity with allow_adhoc=True falls back to '-' only when unconfigured."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.setting = self.kit.home / ".config" / "invented" / "signing.toml"

    def write_setting(self, text: str) -> None:
        """Write `text` as the signing setting."""
        self.setting.parent.mkdir(parents=True, exist_ok=True)
        self.setting.write_text(text, encoding="utf-8", newline="\n")

    def test_missing_setting_with_allow_adhoc_returns_dash(self) -> None:
        identity = app_bundle.read_identity(
            self.kit.host, self.setting, allow_adhoc=True
        )
        self.assertEqual(identity, "-")
        self.assertEqual(identity, app_bundle.ADHOC_IDENTITY)

    def test_missing_setting_with_allow_adhoc_emits_warning(self) -> None:
        warnings: list[str] = []
        identity = app_bundle.read_identity(
            self.kit.host, self.setting, allow_adhoc=True, warn=warnings.append
        )
        self.assertEqual(identity, app_bundle.ADHOC_IDENTITY)
        self.assertEqual(len(warnings), 1)
        self.assertIn("~/.config/invented/signing.toml", warnings[0])
        self.assertIn("ad-hoc", warnings[0])

    def test_configured_setting_with_allow_adhoc_returns_identity_silently(
        self,
    ) -> None:
        self.write_setting(f'identity = "{fx.FAKE_IDENTITY}"\n')
        warnings: list[str] = []
        identity = app_bundle.read_identity(
            self.kit.host, self.setting, allow_adhoc=True, warn=warnings.append
        )
        self.assertEqual(identity, fx.FAKE_IDENTITY)
        self.assertEqual(warnings, [])

    def test_malformed_setting_with_allow_adhoc_is_still_refused(self) -> None:
        self.write_setting(f"identity = 7 # {fx.FAKE_TEAM}\n")
        warnings: list[str] = []
        with self.assertRaises(app_bundle.Refused) as caught:
            app_bundle.read_identity(
                self.kit.host, self.setting, allow_adhoc=True, warn=warnings.append
            )
        self.assertNotIn(fx.FAKE_TEAM, str(caught.exception))
        self.assertEqual(warnings, [])

    def test_setting_inside_checkout_with_allow_adhoc_is_still_refused(self) -> None:
        self.write_setting(f'identity = "{fx.FAKE_IDENTITY}"\n')
        self.kit.tools.repos.append(self.kit.home)
        warnings: list[str] = []
        with self.assertRaises(app_bundle.Refused) as caught:
            app_bundle.read_identity(
                self.kit.host, self.setting, allow_adhoc=True, warn=warnings.append
            )
        self.assertIn("outside every checkout", str(caught.exception))
        self.assertEqual(warnings, [])


class IdentityGitBoundTest(unittest.TestCase):
    """read_identity's git queries are bounded by swift_gate's one git timeout."""

    def test_every_git_query_takes_the_shared_bound(self) -> None:
        kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        setting = kit.home / ".config" / "invented" / "signing.toml"
        setting.parent.mkdir(parents=True)
        setting.write_bytes(f'identity = "{fx.FAKE_IDENTITY}"\n'.encode())
        app_bundle.read_identity(kit.host, setting)
        self.assertTrue(kit.tools.git_timeouts)
        self.assertEqual(
            set(kit.tools.git_timeouts), {swgate_signing.GIT_TIMEOUT_SECONDS}
        )


if __name__ == "__main__":
    unittest.main()
