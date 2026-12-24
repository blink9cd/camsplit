"""pak_manifest's path rules: no path leaves the client's folder, and the web whitelist.

A ``./`` path must be a plain relative path (no absolute remainder, no empty part) whose
real location, every link followed, is inside the manifest's folder. ``web_include``
names the web root's top-level entries that ship, and nothing else does. Every client is
invented and written under a temporary folder (``_pak_fixtures``).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_manifest_case import ClientCase, with_key  # noqa: E402


class EscapeTest(ClientCase):
    """A ``./`` path that leads out of the manifest's folder is refused."""

    def setUp(self) -> None:
        super().setUp()
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.outside = Path(outside.name).resolve()
        (self.outside / "index.html").write_text("x\n", encoding="utf-8", newline="\n")
        (self.outside / "art.svg").write_text(
            "<svg/>\n", encoding="utf-8", newline="\n"
        )
        (self.outside / "run.py").write_text("\n", encoding="utf-8", newline="\n")

    def command(self, part: str) -> str:
        """The refusal for the ``fill`` action naming *part* as its script."""
        return self.refused(
            self.edited_action(
                with_key("command", ["{python}", part, "--request", "{request}"])
            )
        )

    def test_an_absolute_remainder_is_refused_as_a_command_element(self) -> None:
        self.assertIn("plain relative", self.command(".//etc/hosts"))

    def test_an_absolute_remainder_is_refused_as_web_root_and_icon(self) -> None:
        for key, value in (
            ("web_root", f"./{self.outside}"),
            ("icon", f"./{self.outside / 'art.svg'}"),
            ("small_icon", ".//etc/hosts"),
            ("web_root", ".//etc"),
        ):
            with self.subTest(key=key, value=value):
                message = self.refused(self.edited(with_key(key, value)))
                self.assertIn("plain relative", message)

    def test_an_empty_part_is_refused(self) -> None:
        for value in ("./icon//app-icon.svg", "./", "./icon/"):
            with self.subTest(value=value):
                message = self.refused(self.edited(with_key("icon", value)))
                self.assertIn("plain relative", message)

    def test_an_in_folder_link_pointing_outside_is_refused(self) -> None:
        (self.folder / "backend" / "escape.py").symlink_to(self.outside / "run.py")
        self.assertIn("outside", self.command("./backend/escape.py"))

    def test_a_linked_web_root_or_icon_pointing_outside_is_refused(self) -> None:
        (self.folder / "webout").symlink_to(self.outside)
        (self.folder / "icon" / "out.svg").symlink_to(self.outside / "art.svg")
        for key, value in (("web_root", "./webout"), ("icon", "./icon/out.svg")):
            with self.subTest(key=key):
                message = self.refused(self.edited(with_key(key, value)))
                self.assertIn("outside", message)

    def test_a_dangling_link_is_refused(self) -> None:
        (self.folder / "backend" / "gone.py").symlink_to(self.outside / "absent.py")
        self.assertIn("outside", self.command("./backend/gone.py"))

    def test_a_link_staying_inside_the_folder_is_accepted(self) -> None:
        (self.folder / "backend" / "alias.py").symlink_to("run.py")
        document = self.edited_action(
            with_key("command", ["{python}", "./backend/alias.py", "{request}"])
        )
        command = self.load(document).actions["fill"].command
        self.assertEqual(command[1], "./backend/alias.py")


class WebIncludeTest(ClientCase):
    """``web_include``: the web root's top-level entries that ship."""

    def test_the_whitelist_loads_in_order(self) -> None:
        manifest = self.load(self.edited(lambda d: None))
        self.assertEqual(manifest.web_include, ("index.html", "app.js", "lib"))

    def test_a_whitelist_that_is_not_a_nonempty_list_of_names_is_refused(self) -> None:
        for value in ("index.html", [], ["index.html", 3], ["index.html", ""]):
            with self.subTest(value=value):
                message = self.refused(self.edited(with_key("web_include", value)))
                self.assertIn("web_include", message)

    def test_a_name_that_is_not_one_plain_entry_is_refused(self) -> None:
        for name in ("lib/tests", "..", ".", "/etc", "a\\b", "x\x00"):
            with self.subTest(name=name):
                value = ["index.html", name]
                message = self.refused(self.edited(with_key("web_include", value)))
                self.assertIn("web_include", message)

    def test_a_name_given_twice_is_refused(self) -> None:
        value = ["index.html", "app.js", "app.js"]
        self.assertIn(
            "twice", self.refused(self.edited(with_key("web_include", value)))
        )

    def test_a_whitelist_without_the_index_is_refused(self) -> None:
        value = ["app.js", "lib"]
        message = self.refused(self.edited(with_key("web_include", value)))
        self.assertIn("index.html", message)

    def test_a_name_the_web_root_lacks_is_refused(self) -> None:
        value = ["index.html", "absent.js"]
        message = self.refused(self.edited(with_key("web_include", value)))
        self.assertIn("absent.js", message)

    def test_an_entry_that_is_a_link_is_refused(self) -> None:
        (self.folder / "web" / "alias.js").symlink_to("app.js")
        value = ["index.html", "alias.js"]
        message = self.refused(self.edited(with_key("web_include", value)))
        self.assertIn("link", message)

    def test_an_index_that_is_not_a_file_is_refused(self) -> None:
        (self.folder / "web" / "index.html").unlink()
        (self.folder / "web" / "index.html").mkdir()
        self.assertIn("index.html", self.refused(self.edited(lambda d: None)))


class DisplayNameTest(ClientCase):
    """A display name must show something."""

    def test_a_blank_display_name_is_refused(self) -> None:
        for shown in (" ", "   ", " "):
            with self.subTest(shown=shown):
                message = self.refused(self.edited(with_key("display_name", shown)))
                self.assertIn("display_name", message)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
