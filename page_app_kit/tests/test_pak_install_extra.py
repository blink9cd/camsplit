"""pak_install with ``web_extra``: the extra files ship in the bundle's ``web/``.

Every test runs against signed_app's scripted host (``_pak_fixtures``): nothing is built,
signed or registered. The invented client sits in ``tool/app/`` of the scripted checkout,
its manifest names ``..`` (``tool/``) as its root, and ``tool/shared/`` holds the extras.
"""

from __future__ import annotations

import dataclasses
import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    InstallKit,
    client_document,
    make_install_kit,
    write_document,
)
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_web  # noqa: E402 - on sys.path once _pak_fixtures is imported
from app_bundle import BuildFailed, Refused  # noqa: E402

_EXTRA = {
    "vendor/review.js": "../shared/review.js",
    "vendor/deep/storage.js": "../shared/storage.js",
}
_MENU = [{"item": "export-svg", "title": "Export SVG…", "key": "e"}]


class ExtraInstallCase(unittest.TestCase):
    """The scripted host, its client given extras from ``tool/shared/``."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)
        client = self.kit.manifest_path.parent
        self.shared = client.parent / "shared"
        self.shared.mkdir()
        for name in ("review.js", "storage.js"):
            (self.shared / name).write_text(
                f"// {name}\n", encoding="utf-8", newline="\n"
            )
        document = {
            **client_document(),
            "root": "..",
            "menu_items": _MENU,
            "web_extra": _EXTRA,
        }
        write_document(client, document)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name).resolve() / "bundle"

    def build(self, manifest: pak_manifest.Manifest | None = None) -> Path:
        """A dry bundle of *manifest* (the client's when None); the bundle's path."""
        return pak_install.install_app(
            self.kit.manifest() if manifest is None else manifest,
            self.kit.python,
            self.kit.signing_config,
            self.kit.host,
            dry_bundle=self.out,
        )

    def refused(self, manifest: pak_manifest.Manifest) -> str:
        """The Refused message building *manifest* raises; nothing is built."""
        with self.assertRaises(Refused) as caught:
            self.build(manifest)
        self.assertFalse(self.out.exists())
        return str(caught.exception)

    def with_extra(self, extra: dict[str, Path]) -> pak_manifest.Manifest:
        """The client's loaded manifest with *extra* in place of its extras."""
        return dataclasses.replace(
            self.kit.manifest(), web_extra=MappingProxyType(extra)
        )


class DryBundleExtraTest(ExtraInstallCase):
    """The extras land under ``web/`` beside the included entries, and are signed."""

    def test_the_extras_are_copied_into_web(self) -> None:
        web = self.build() / "Contents" / "Resources" / "web"
        self.assertEqual(
            (web / "vendor" / "review.js").read_text(encoding="utf-8"),
            "// review.js\n",
        )
        self.assertEqual(
            (web / "vendor" / "deep" / "storage.js").read_text(encoding="utf-8"),
            "// storage.js\n",
        )
        self.assertFalse((web / "vendor" / "review.js").is_symlink())
        self.assertEqual(
            sorted(p.name for p in web.iterdir()),
            ["app.js", "index.html", "lib", "vendor"],
        )

    def test_the_bundle_is_signed_and_verified_after_the_copy(self) -> None:
        self.build()
        self.assertEqual(
            [s for s in self.kit.log if s != "git"][-2:], ["sign", "verify"]
        )

    def test_the_settings_carry_the_menu_items(self) -> None:
        settings = self.build() / "Contents" / "Resources" / "page-app.json"
        baked = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(baked["menu_items"], _MENU)

    def test_install_emits_cfbundle_document_types_for_file_kind(self) -> None:
        client = self.kit.manifest_path.parent
        doc = {
            **client_document(),
            "document": {"kind": "file", "new_title": "New Document"},
            "accept_extensions": [".pdf", ".docx", ".txt"],
        }
        write_document(client, doc)
        bundle = self.build()
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(
            plist["CFBundleDocumentTypes"][0]["CFBundleTypeExtensions"],
            ["pdf", "docx", "txt"],
        )


class ExtraRefusalTest(ExtraInstallCase):
    """Install refuses an extra that changed since loading, or that would collide."""

    def test_a_source_made_a_link_after_loading_is_refused(self) -> None:
        manifest = self.kit.manifest()
        source = self.shared / "review.js"
        source.unlink()
        source.symlink_to("storage.js")
        self.assertIn("link", self.refused(manifest))

    def test_a_source_gone_after_loading_is_refused(self) -> None:
        manifest = self.kit.manifest()
        os.remove(self.shared / "storage.js")
        self.assertIn("regular file", self.refused(manifest))

    def swap_shared_for_a_link(self, inside: bool) -> None:
        """Replace ``tool/shared/`` with a link to a look-alike folder, after loading.

        The look-alike lies outside the root, or inside it under another name; the
        stored sources then lead through the link to files never checked.
        """
        if inside:
            elsewhere = self.shared.parent / "elsewhere"
        else:
            outside = tempfile.TemporaryDirectory()
            self.addCleanup(outside.cleanup)
            elsewhere = Path(outside.name).resolve() / "planted"
        elsewhere.mkdir()
        for name in ("review.js", "storage.js"):
            (elsewhere / name).write_bytes(b"// planted\n")
        moved = self.shared.parent / "shared-was"
        self.shared.rename(moved)
        self.shared.symlink_to(elsewhere)

    def test_a_parent_folder_made_a_link_after_loading_is_refused(self) -> None:
        for inside in (False, True):
            with self.subTest(inside=inside):
                manifest = self.kit.manifest()
                self.swap_shared_for_a_link(inside)
                self.assertIn("no longer", self.refused(manifest))
                self.shared.unlink()
                (self.shared.parent / "shared-was").rename(self.shared)

    def test_the_copy_refuses_a_parent_made_a_link_after_the_checks(self) -> None:
        manifest = self.kit.manifest()
        self.swap_shared_for_a_link(inside=False)
        web = self.out / "web"
        self.out.mkdir()
        with self.assertRaises(Refused) as caught:
            pak_web.copy_web(manifest, web)
        self.assertIn("no longer", str(caught.exception))
        self.assertFalse((web / "vendor" / "review.js").exists())

    def test_a_collision_with_an_included_entry_is_refused(self) -> None:
        manifest = self.with_extra({"lib/review.js": self.shared / "review.js"})
        self.assertIn("web_include", self.refused(manifest))

    def test_a_collision_between_extras_is_refused(self) -> None:
        source = self.shared / "review.js"
        manifest = self.with_extra({"vendor/a": source, "vendor/a/b.js": source})
        self.assertIn("inside", self.refused(manifest))

    def test_the_copy_never_overwrites_an_entry(self) -> None:
        manifest = self.with_extra({"index.html": self.shared / "review.js"})
        web = self.out / "web"
        self.out.mkdir()
        with self.assertRaises(BuildFailed) as caught:
            pak_web.copy_web(manifest, web)
        self.assertIn("already", str(caught.exception))
        self.assertEqual(
            (web / "index.html").read_text(encoding="utf-8"),
            "<!doctype html>\n<title>x</title>\n",
        )


@unittest.skipIf(sys.platform == "win32", "install_app requires POSIX private folders")
class StagingRefusalTest(unittest.TestCase):
    """Install refuses a symlinked staging path, live or dangling."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)

    def test_a_symlinked_staging_path_is_refused(self) -> None:
        target = self.kit.base.home.parent / "outside-staging"
        target.mkdir()
        sentinel = target / "keep.txt"
        sentinel.write_bytes(b"keep")
        state = pak_install.state_dir(self.kit.manifest(), self.kit.base.home)
        state.mkdir(parents=True, exist_ok=True)
        staging = state / f".staging-{self.kit.host.pid}"
        staging.symlink_to(target)

        with self.assertRaisesRegex(Refused, "symlinked staging path"):
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
            )
        self.assertTrue(staging.is_symlink())
        self.assertEqual(staging.resolve(), target.resolve())
        self.assertEqual(sentinel.read_bytes(), b"keep")
        self.assertNotIn("build", self.kit.log)
        self.assertFalse(self.kit.installed().exists())

        staging.unlink()
        dangling_target = self.kit.base.home.parent / "missing-staging"
        staging.symlink_to(dangling_target)
        self.assertTrue(os.path.lexists(staging))
        self.assertFalse(staging.exists())
        with self.assertRaisesRegex(Refused, "symlinked staging path"):
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
            )
        self.assertTrue(staging.is_symlink())
        self.assertNotIn("build", self.kit.log)
        self.assertFalse(self.kit.installed().exists())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
