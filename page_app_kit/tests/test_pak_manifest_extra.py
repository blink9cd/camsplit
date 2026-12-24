"""pak_manifest's three optional client keys: ``root``, ``menu_items`` and ``web_extra``.

``root`` names the client's project folder, which must contain the manifest;
``menu_items`` adds File menu items after Close; ``web_extra`` copies single files from
anywhere inside ``root`` into the bundle's ``web/``. Each client is invented and written
under a temporary folder: the manifest's folder is ``app/`` inside it, so ``..`` is a root
that contains it, and ``shared/`` beside ``app/`` holds the extra files.
"""

from __future__ import annotations

import json
import string
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    client_document,
    write_client,
    write_document,
)
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest_extra  # noqa: E402 - on sys.path once _pak_fixtures is imported
from pak_manifest import ManifestError, MenuItem  # noqa: E402

#: The kit's own fixture manifest using all three keys.
_FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "samples"
    / "manifests"
    / "menu-and-extra.page-app.json"
)
_EXPORT = {"item": "export-svg", "title": "Export SVG…", "key": "e"}


class ExtraCase(unittest.TestCase):
    """The invented client in ``app/`` under a temporary folder, ``shared/`` beside it."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.app = self.base / "app"
        self.app.mkdir()
        write_client(self.app)
        for name in ("review.js", "storage.js"):
            self.write(self.base / "shared" / name)

    def write(self, path: Path, text: str = "export {};\n") -> Path:
        """Write *text* at *path*, making its folder; the path."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def document(self, **extra: object) -> dict[str, Any]:
        """The client's document with *extra* keys set."""
        return {**client_document(), **extra}

    def load(self, document: object) -> pak_manifest.Manifest:
        """Write *document* as the manifest in ``app/`` and load it."""
        return pak_manifest.load_manifest(write_document(self.app, document))

    def refused(self, document: object) -> str:
        """The ManifestError message loading *document* raises."""
        with self.assertRaises(ManifestError) as caught:
            self.load(document)
        return str(caught.exception)


class DefaultsTest(ExtraCase):
    """A manifest stating none of the three keys loads as before."""

    def test_the_defaults(self) -> None:
        manifest = self.load(client_document())
        self.assertEqual(manifest.root, self.app)
        self.assertEqual(manifest.menu_items, ())
        self.assertEqual(dict(manifest.web_extra), {})

    def test_the_kits_fixture_loads(self) -> None:
        manifest = pak_manifest.load_manifest(_FIXTURE)
        self.assertEqual(manifest.root, _FIXTURE.parent.parent.resolve())
        self.assertEqual(
            manifest.menu_items,
            (
                MenuItem(item="export-svg", title="Export SVG…", key="e"),
                MenuItem(item="hand-over", title="Hand Over Files…", key=""),
            ),
        )
        extra = _FIXTURE.parent / "extra"
        self.assertEqual(
            dict(manifest.web_extra),
            {
                "vendor/greeting.txt": (extra / "greeting.txt").resolve(),
                "vendor/data.json": (extra / "data.json").resolve(),
            },
        )


class RootTest(ExtraCase):
    """``root`` is a relative folder that contains the manifest."""

    def test_a_root_containing_the_manifest_loads(self) -> None:
        for value, expected in (
            (".", self.app),
            ("./", self.app),
            ("..", self.base),
            ("../app/..", self.base),
        ):
            with self.subTest(value=value):
                self.assertEqual(self.load(self.document(root=value)).root, expected)

    def test_a_root_not_containing_the_manifest_is_refused(self) -> None:
        (self.base / "other").mkdir()
        for value in ("./web", "../other", "../shared"):
            with self.subTest(value=value):
                self.assertIn(
                    "contain the manifest", self.refused(self.document(root=value))
                )

    def test_a_root_may_climb_two_levels_and_no_more(self) -> None:
        self.assertEqual(self.load(self.document(root="../..")).root, self.base.parent)
        (self.app / "up").symlink_to(self.base.parent.parent)
        for value in ("../../..", "./up", "../../../" + self.base.parent.name):
            with self.subTest(value=value):
                self.assertIn("two levels", self.refused(self.document(root=value)))

    def test_a_root_holding_nul_is_a_manifest_error(self) -> None:
        for value in ("a\x00", "..\x00/x"):
            with self.subTest(value=value):
                self.assertIn("NUL", self.refused(self.document(root=value)))

    def test_a_root_that_is_absolute_or_not_a_folder_is_refused(self) -> None:
        for value, words in (
            (str(self.base), "relative"),
            ("../absent", "folder"),
            ("./web/index.html", "folder"),
            ("", "nonempty"),
            (3, "nonempty"),
        ):
            with self.subTest(value=value):
                self.assertIn(words, self.refused(self.document(root=value)))


class MenuItemsTest(ExtraCase):
    """``menu_items``: at most 8 distinct items, each id, title and key checked."""

    def items(self, *items: object) -> dict[str, Any]:
        """The client's document with *items* as its menu items."""
        return self.document(menu_items=list(items))

    def item(self, **changes: object) -> dict[str, object]:
        """The export item with *changes*."""
        return {**_EXPORT, **changes}

    def test_items_load_in_order(self) -> None:
        manifest = self.load(self.items(_EXPORT, self.item(item="hand-over", key="")))
        self.assertEqual(
            [(i.item, i.title, i.key) for i in manifest.menu_items],
            [("export-svg", "Export SVG…", "e"), ("hand-over", "Export SVG…", "")],
        )

    def test_the_bounds_load(self) -> None:
        eight = [self.item(item=f"item-{n}", key="") for n in range(8)]
        self.assertEqual(len(self.load(self.items(*eight)).menu_items), 8)
        long_id = "a" + "b" * 31
        loaded = self.load(self.items(self.item(item=long_id, title="t" * 40)))
        self.assertEqual(loaded.menu_items[0].item, long_id)

    def test_more_than_eight_is_refused(self) -> None:
        nine = [self.item(item=f"item-{n}", key="") for n in range(9)]
        self.assertIn("at most 8", self.refused(self.items(*nine)))

    def test_a_list_of_the_wrong_shape_is_refused(self) -> None:
        values: tuple[object, ...] = ({}, "export-svg", [["export-svg"]])
        for value in values:
            with self.subTest(value=value):
                self.assertIn(
                    "menu_items", self.refused(self.document(menu_items=value))
                )

    def test_missing_or_unknown_item_keys_are_refused(self) -> None:
        missing = {"item": "export-svg", "title": "Export SVG…"}
        self.assertIn("key", self.refused(self.items(missing)))
        self.assertIn("'icon'", self.refused(self.items(self.item(icon="x"))))

    def test_a_bad_id_is_refused(self) -> None:
        for value in ("Export", "1st", "-x", "", "a" * 33, "a_b", 7):
            with self.subTest(value=value):
                self.assertIn("item", self.refused(self.items(self.item(item=value))))

    def test_a_reserved_id_is_refused(self) -> None:
        for value in ("new", "open", "open-recent", "close"):
            with self.subTest(value=value):
                message = self.refused(self.items(self.item(item=value)))
                self.assertIn("fixed", message)

    def test_a_duplicate_id_or_key_is_refused(self) -> None:
        twice = self.refused(self.items(_EXPORT, self.item(key="")))
        self.assertIn("twice", twice)
        same_key = self.refused(self.items(_EXPORT, self.item(item="other")))
        self.assertIn("'e'", same_key)

    def test_a_bad_title_is_refused(self) -> None:
        for value in (
            "",
            "t" * 41,
            "Export\nSVG",
            "Tab\there",
            "Bell\x07",
            "C1\x85",
            "Zero\u200bwidth",
            "Over\u202eride",
            "Iso\u2066late",
            3,
        ):
            with self.subTest(value=value):
                self.assertIn("title", self.refused(self.items(self.item(title=value))))

    def test_a_bad_key_is_refused(self) -> None:
        for value in ("E", "ee", "1", "é", " ", None):
            with self.subTest(value=value):
                self.assertIn("key", self.refused(self.items(self.item(key=value))))

    def test_a_fixed_menus_key_letter_is_refused(self) -> None:
        """Every letter the fixed menus already use, and only those, is refused."""
        for value in pak_manifest_extra.FIXED_MENU_KEYS:
            with self.subTest(value=value):
                message = self.refused(self.items(self.item(key=value)))
                self.assertIn(f"key {value!r}", message)
                self.assertIn("fixed menu", message)
        free = sorted(
            set(string.ascii_lowercase) - set(pak_manifest_extra.FIXED_MENU_KEYS)
        )
        for start in range(0, len(free), pak_manifest_extra.MAX_MENU_ITEMS):
            keys = free[start : start + pak_manifest_extra.MAX_MENU_ITEMS]
            items = [self.item(item=f"i-{key}", key=key) for key in keys]
            loaded = self.load(self.items(*items))
            self.assertEqual([i.key for i in loaded.menu_items], keys)


class WebExtraTest(ExtraCase):
    """``web_extra``: up to 16 files from inside ``root``, placed outside ``web_include``."""

    def extra(self, mapping: object, root: str = "..") -> dict[str, Any]:
        """The client's document with *mapping* as its extras and *root*."""
        return self.document(root=root, web_extra=mapping)

    def test_extras_load_resolved(self) -> None:
        manifest = self.load(
            self.extra(
                {
                    "vendor/review.js": "../shared/review.js",
                    "vendor/deep/storage.js": "./../shared/storage.js",
                    "top.js": "../shared/review.js",
                    "vendor/run.py": "./backend/run.py",
                    "vendor/plain.py": "backend/run.py",
                }
            )
        )
        shared = self.base / "shared"
        self.assertEqual(
            dict(manifest.web_extra),
            {
                "vendor/review.js": shared / "review.js",
                "vendor/deep/storage.js": shared / "storage.js",
                "top.js": shared / "review.js",
                "vendor/run.py": self.app / "backend" / "run.py",
                "vendor/plain.py": self.app / "backend" / "run.py",
            },
        )

    def test_a_source_inside_a_linked_folder_inside_root_loads(self) -> None:
        (self.base / "alias").symlink_to(self.base / "shared")
        manifest = self.load(self.extra({"vendor/a.js": "../alias/review.js"}))
        self.assertEqual(
            manifest.web_extra["vendor/a.js"], self.base / "shared" / "review.js"
        )

    def test_sixteen_load_and_seventeen_are_refused(self) -> None:
        sixteen = {f"vendor/{n}.js": "../shared/review.js" for n in range(16)}
        self.assertEqual(len(self.load(self.extra(sixteen)).web_extra), 16)
        seventeen = {**sixteen, "vendor/16.js": "../shared/review.js"}
        self.assertIn("at most 16", self.refused(self.extra(seventeen)))

    def test_a_mapping_of_the_wrong_shape_is_refused(self) -> None:
        values: tuple[object, ...] = (
            [],
            "vendor",
            {"vendor/a.js": 3},
            {"vendor/a.js": ""},
        )
        for value in values:
            with self.subTest(value=value):
                self.assertIn("web_extra", self.refused(self.extra(value)))

    def test_a_bad_bundle_path_is_refused(self) -> None:
        for key in (
            "vendor/../index.html",
            "../vendor/a.js",
            "/vendor/a.js",
            "vendor//a.js",
            "vendor/a.js/",
            "./vendor/a.js",
            "vendor\\a.js",
            "vendor/a\x00.js",
            "",
        ):
            with self.subTest(key=key):
                message = self.refused(self.extra({key: "../shared/review.js"}))
                self.assertIn("bundle path", message)

    def test_a_bundle_path_under_a_web_include_entry_is_refused(self) -> None:
        for key in ("lib/review.js", "index.html", "app.js/x.js"):
            with self.subTest(key=key):
                message = self.refused(self.extra({key: "../shared/review.js"}))
                self.assertIn("web_include", message)

    def test_a_bundle_path_inside_another_is_refused(self) -> None:
        mapping = {
            "vendor/a.js": "../shared/review.js",
            "vendor/a.js/b.js": "../shared/review.js",
        }
        self.assertIn("inside", self.refused(self.extra(mapping)))
        reversed_order = dict(reversed(list(mapping.items())))
        self.assertIn("inside", self.refused(self.extra(reversed_order)))

    def test_a_source_outside_root_is_refused(self) -> None:
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        far = self.write(Path(outside.name).resolve() / "far.js")
        (self.app / "out-dir").symlink_to(far.parent)
        for value, root in (
            ("../shared/review.js", "."),
            (str(far), ".."),
            ("../../" + far.parent.name + "/far.js", ".."),
            ("./out-dir/far.js", "."),
            ("./out-dir/far.js", ".."),
        ):
            with self.subTest(value=value, root=root):
                message = self.refused(self.extra({"vendor/a.js": value}, root))
                self.assertTrue(
                    "outside root" in message or "relative" in message, message
                )

    def test_a_bundle_path_under_web_include_in_another_case_is_refused(self) -> None:
        for key in ("Index.html", "LIB/review.js", "App.JS/x.js"):
            with self.subTest(key=key):
                message = self.refused(self.extra({key: "../shared/review.js"}))
                self.assertIn("web_include", message)

    def test_bundle_paths_differing_only_in_case_or_form_are_refused(self) -> None:
        for first, second, words in (
            ("vendor/a.js", "Vendor/A.js", "twice"),
            ("vendor/\u00e9.js", "vendor/e\u0301.js", "twice"),
            ("vendor/a", "VENDOR/A/b.js", "inside"),
        ):
            with self.subTest(first=first, second=second):
                mapping = {first: "../shared/review.js", second: "../shared/storage.js"}
                self.assertIn(words, self.refused(self.extra(mapping)))

    def test_a_source_holding_nul_is_a_manifest_error(self) -> None:
        message = self.refused(self.extra({"vendor/a.js": "../shared/a\x00.js"}))
        self.assertIn("NUL", message)

    def test_a_source_that_is_a_link_is_refused(self) -> None:
        (self.base / "shared" / "alias.js").symlink_to("review.js")
        message = self.refused(self.extra({"vendor/a.js": "../shared/alias.js"}))
        self.assertIn("link", message)

    def test_a_source_that_is_a_folder_or_absent_is_refused(self) -> None:
        for value in ("../shared", "../shared/absent.js", "../shared//review.js"):
            with self.subTest(value=value):
                message = self.refused(self.extra({"vendor/a.js": value}))
                self.assertTrue(
                    "regular file" in message or "plain relative" in message, message
                )


class BakedMenuTest(ExtraCase):
    """The baked settings carry the menu items; the root and extras stay install's."""

    def bake(self, document: object) -> dict[str, Any]:
        """The baked settings for *document*, through JSON."""
        manifest = self.load(document)
        baked = pak_manifest.baked_settings(manifest, Path("/invented/bin/python3"))
        return dict(json.loads(json.dumps(baked)))

    def test_the_menu_items_are_baked(self) -> None:
        baked = self.bake(self.document(menu_items=[_EXPORT]))
        self.assertEqual(baked["menu_items"], [_EXPORT])
        self.assertNotIn("web_extra", baked)
        self.assertNotIn("root", baked)

    def test_no_menu_items_bake_an_empty_list(self) -> None:
        self.assertEqual(self.bake(client_document())["menu_items"], [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
