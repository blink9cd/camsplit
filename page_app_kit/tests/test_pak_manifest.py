"""pak_manifest: load a page app manifest, refuse what the app would not trust, bake it.

Every client is invented and written under a temporary folder (``_pak_fixtures``).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _pak_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _pak_fixtures import (  # noqa: E402
    MANIFEST_NAME,
    client_document,
    write_client,
)
from _pak_manifest_case import ClientCase, with_key, without_key  # noqa: E402
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
from pak_manifest import ManifestError  # noqa: E402

#: Any JSON value, small enough to keep the property quick.
_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)
#: Keys a mutation may write: every real one, and an unknown one.
_KEYS = st.sampled_from(
    [
        "name",
        "display_name",
        "icon",
        "small_icon",
        "web_root",
        "web_include",
        "document",
        "actions",
        "python_floor",
        "root",
        "menu_items",
        "web_extra",
        "settings_menu",
        "open_file_extensions",
        "secrets",
        "doctor_action",
        "accept_extensions",
        "quick_action",
        "unknown",
    ]
)


class LoadTest(ClientCase):
    """A valid manifest loads into its fields."""

    def test_the_fields_load(self) -> None:
        manifest = pak_manifest.load_manifest(self.path)
        self.assertEqual(manifest.name, "example-pages")
        self.assertEqual(manifest.display_name, "Example Pages")
        self.assertEqual(manifest.icon, self.folder / "icon" / "app-icon.svg")
        self.assertEqual(
            manifest.small_icon, self.folder / "icon" / "app-icon-small.svg"
        )
        self.assertEqual(manifest.web_root, self.folder / "web")
        self.assertEqual(manifest.document_kind, "folder")
        self.assertEqual(manifest.new_title, "New Example")
        self.assertEqual(manifest.folder, self.folder)
        self.assertEqual(manifest.python_floor, (3, 12))

    def test_the_actions_load(self) -> None:
        manifest = pak_manifest.load_manifest(self.path)
        self.assertEqual(list(manifest.actions), ["fill", "gaps"])
        fill = manifest.actions["fill"]
        self.assertEqual(fill.name, "fill")
        self.assertEqual(
            fill.command,
            (
                "{python}",
                "./backend/run.py",
                "--action",
                "fill",
                "--request",
                "{request}",
            ),
        )
        self.assertEqual(fill.timeout_seconds, 900.0)
        self.assertIs(fill.cancelable, True)
        self.assertIs(manifest.actions["gaps"].cancelable, False)

    def test_the_bundle_names_derive_from_the_manifest(self) -> None:
        manifest = pak_manifest.load_manifest(self.path)
        self.assertEqual(manifest.bundle_id, "local.pageappkit.example-pages")
        self.assertEqual(manifest.app_name, "Example Pages.app")

    def test_a_stated_python_floor_loads(self) -> None:
        manifest = self.load(self.edited(lambda d: d.update(python_floor=[3, 13])))
        self.assertEqual(manifest.python_floor, (3, 13))

    def test_the_timeout_bounds_are_inclusive(self) -> None:
        for seconds in (1, 3600, 2.5):
            with self.subTest(seconds=seconds):
                document = self.edited_action(with_key("timeout_seconds", seconds))
                fill = self.load(document).actions["fill"]
                self.assertEqual(fill.timeout_seconds, float(seconds))


class KeysTest(ClientCase):
    """Unknown keys are refused, and every required key must be there."""

    def test_an_unknown_top_level_key_is_refused(self) -> None:
        message = self.refused(self.edited(lambda d: d.update(theme="dark")))
        self.assertIn("theme", message)

    def test_an_unknown_action_key_is_refused(self) -> None:
        message = self.refused(self.edited_action(lambda a: a.update(retries=3)))
        self.assertIn("retries", message)

    def test_an_unknown_document_key_is_refused(self) -> None:
        document = self.edited(
            lambda d: d.update(document={"kind": "folder", "new_title": "x", "y": 1})
        )
        self.assertIn("'y'", self.refused(document))

    def test_each_missing_top_level_key_is_refused(self) -> None:
        for key in client_document():
            with self.subTest(key=key):
                message = self.refused(self.edited(without_key(key)))
                self.assertIn(key, message)

    def test_each_missing_action_key_is_refused(self) -> None:
        for key in ("command", "timeout_seconds", "cancelable"):
            with self.subTest(key=key):
                message = self.refused(self.edited_action(without_key(key)))
                self.assertIn(key, message)

    def test_a_section_that_is_not_an_object_is_refused(self) -> None:
        for edit in (
            lambda d: d.update(document=[]),
            lambda d: d.update(actions=[]),
            lambda d: d["actions"].update(fill="run"),
        ):
            with self.subTest(edit=edit):
                self.assertIn("object", self.refused(self.edited(edit)))


class NamesTest(ClientCase):
    """The app's name, display name and action names."""

    def test_a_name_outside_the_pattern_is_refused(self) -> None:
        for name in ("a", "Example", "9lives", "x" * 42, "two words", 7):
            with self.subTest(name=name):
                self.refused(self.edited(with_key("name", name)))

    def test_a_display_name_that_is_not_one_file_name_is_refused(self) -> None:
        for shown in ("", "a/b", ".hidden", "tab\there", 3, "x" * 65):
            with self.subTest(shown=shown):
                self.refused(self.edited(with_key("display_name", shown)))

    def test_an_action_named_like_a_native_action_is_refused(self) -> None:
        for native in pak_manifest.NATIVE_ACTIONS:
            with self.subTest(native=native):
                document = client_document()
                actions = document["actions"]
                assert isinstance(actions, dict)
                actions[native] = actions["fill"]
                self.assertIn("native", self.refused(document))

    def test_the_native_actions_are_the_contracts(self) -> None:
        self.assertEqual(
            set(pak_manifest.NATIVE_ACTIONS),
            {
                "choose-folder",
                "choose-file",
                "save-file",
                "reveal",
                "open-recent",
                "cancel",
                "confirm",
                "open-file",
                "open-settings",
                "sync-window",
                "open-secret-sheet",
                "secret-status",
                "render-pdf",
            },
        )

    def test_an_action_name_outside_the_pattern_is_refused(self) -> None:
        for name in ("Fill", "", "-fill", "fill now"):
            with self.subTest(name=name):
                document = client_document()
                actions = document["actions"]
                assert isinstance(actions, dict)
                actions[name] = actions.pop("fill")
                self.refused(document)

    def test_no_action_at_all_is_refused(self) -> None:
        self.assertIn(
            "action", self.refused(self.edited(lambda d: d.update(actions={})))
        )


class CommandTest(ClientCase):
    """The command template: {python} and {request} once each, as whole elements."""

    def command(self, command: object) -> str:
        """The refusal for the ``fill`` action holding *command*."""
        return self.refused(self.edited_action(lambda a: a.update(command=command)))

    def test_a_missing_request_is_refused(self) -> None:
        self.assertIn("{request}", self.command(["{python}", "./backend/run.py"]))

    def test_a_request_given_twice_is_refused(self) -> None:
        self.assertIn("{request}", self.command(["{python}", "{request}", "{request}"]))

    def test_a_missing_python_is_refused(self) -> None:
        self.assertIn("{python}", self.command(["./backend/run.py", "{request}"]))

    def test_a_python_given_twice_is_refused(self) -> None:
        self.assertIn("{python}", self.command(["{python}", "{python}", "{request}"]))

    def test_a_placeholder_inside_a_longer_element_is_refused(self) -> None:
        for command in (
            ["{python}", "--request={request}", "{request}"],
            ["{python}", "--request={request}"],
            ["{python}x", "{python}", "{request}"],
        ):
            with self.subTest(command=command):
                self.assertIn("whole", self.command(command))

    def test_a_command_that_is_not_a_list_of_strings_is_refused(self) -> None:
        for command in (
            "{python} {request}",
            [],
            ["{python}", 3, "{request}"],
            ["{python}", "", "{request}"],
        ):
            with self.subTest(command=command):
                self.command(command)

    def test_a_relative_part_naming_nothing_is_refused(self) -> None:
        message = self.command(["{python}", "./backend/absent.py", "{request}"])
        self.assertIn("absent.py", message)

    def test_a_relative_part_climbing_out_is_refused(self) -> None:
        self.assertIn("..", self.command(["{python}", "./../run.py", "{request}"]))


class NumbersTest(ClientCase):
    """The timeout, the cancel flag and the floor."""

    def test_a_timeout_outside_its_bounds_or_not_a_number_is_refused(self) -> None:
        for seconds in (0, 0.5, 3601, True, "60", None, float("nan")):
            with self.subTest(seconds=seconds):
                self.refused(self.edited_action(with_key("timeout_seconds", seconds)))

    def test_a_cancelable_that_is_not_a_boolean_is_refused(self) -> None:
        for flag in (1, "true", None):
            with self.subTest(flag=flag):
                self.refused(self.edited_action(with_key("cancelable", flag)))

    def test_a_bad_python_floor_is_refused(self) -> None:
        for floor in ([2, 7], "3.12", [3], [3, True], [3, -1], [3, 12, 1]):
            with self.subTest(floor=floor):
                self.refused(self.edited(with_key("python_floor", floor)))


class FilesTest(ClientCase):
    """The icons and the web root are files inside the client's folder."""

    def test_a_web_root_without_an_index_is_refused(self) -> None:
        (self.folder / "web" / "index.html").unlink()
        self.assertIn("index.html", self.refused(client_document()))

    def test_a_path_not_relative_to_the_manifest_is_refused(self) -> None:
        for key, value in (
            ("web_root", str(self.folder / "web")),
            ("icon", "icon/app-icon.svg"),
            ("small_icon", "./../icon/app-icon-small.svg"),
            ("web_root", 4),
        ):
            with self.subTest(key=key, value=value):
                self.refused(self.edited(with_key(key, value)))

    def test_an_icon_that_is_not_a_drawing_is_refused(self) -> None:
        (self.folder / "icon" / "app-icon.png").write_bytes(b"png")
        message = self.refused(
            self.edited(lambda d: d.update(icon="./icon/app-icon.png"))
        )
        self.assertIn(".svg", message)

    def test_an_icon_that_is_missing_is_refused(self) -> None:
        (self.folder / "icon" / "app-icon-small.svg").unlink()
        self.assertIn("app-icon-small.svg", self.refused(client_document()))

    def test_a_document_that_is_not_a_known_kind_is_refused(self) -> None:
        for document in (
            {"kind": "archive", "new_title": "x"},
            {"kind": "folder", "new_title": ""},
            {"kind": "file", "new_title": "x"},
        ):
            with self.subTest(document=document):
                self.refused(self.edited(with_key("document", document)))

    def test_file_document_manifest_accepts_extensions_and_quick_action(self) -> None:
        document = self.edited(
            lambda d: d.update(
                document={"kind": "file", "new_title": "New Document"},
                accept_extensions=[".pdf", ".docx", ".txt"],
                quick_action={
                    "title": "Inspect with Example Pages",
                    "utis": ["com.adobe.pdf", "public.plain-text"],
                },
            )
        )
        manifest = self.load(document)
        self.assertEqual(manifest.document_kind, "file")
        self.assertEqual(manifest.accept_extensions, (".pdf", ".docx", ".txt"))
        assert manifest.quick_action is not None
        self.assertEqual(manifest.quick_action.title, "Inspect with Example Pages")
        self.assertEqual(
            manifest.quick_action.utis, ("com.adobe.pdf", "public.plain-text")
        )
        report = "\n".join(pak_manifest.describe(manifest))
        self.assertIn("accept extensions: .pdf, .docx, .txt", report)
        self.assertIn("quick action: Inspect with Example Pages", report)

    def test_invalid_accept_extensions_or_quick_action_is_refused(self) -> None:
        bad_cases: tuple[dict[str, object], ...] = (
            {"accept_extensions": "pdf"},
            {"accept_extensions": ["pdf"]},
            {"accept_extensions": [".PDF"]},
            {"accept_extensions": [".pdf", ".pdf"]},
            {"accept_extensions": [f".e{i}" for i in range(17)]},
            {"quick_action": "bad"},
            {"quick_action": {"title": "a/b", "utis": ["com.adobe.pdf"]}},
            {"quick_action": {"title": "   ", "utis": ["com.adobe.pdf"]}},
            {"quick_action": {"title": "Inspect", "utis": []}},
            {"quick_action": {"title": "Inspect", "utis": ["bad uti"]}},
            {
                "quick_action": {
                    "title": "Inspect",
                    "utis": ["com.adobe.pdf", "com.adobe.pdf"],
                }
            },
            {
                "quick_action": {
                    "title": "Inspect",
                    "utis": [f"a.b{i}" for i in range(17)],
                }
            },
        )
        for extra in bad_cases:
            with self.subTest(extra=extra):
                self.refused({**client_document(), **extra})


class ReadTest(ClientCase):
    """What cannot be read as one JSON object is refused before it is checked."""

    def write_raw(self, raw: bytes) -> Path:
        """Write *raw* as the manifest; its path."""
        path = self.folder / MANIFEST_NAME
        path.write_bytes(raw)
        return path

    def assert_refused(self, path: Path, words: str) -> None:
        """Loading *path* raises a ManifestError holding *words*."""
        with self.assertRaises(ManifestError) as caught:
            pak_manifest.load_manifest(path)
        self.assertIn(words, str(caught.exception))

    def test_a_missing_file_is_refused(self) -> None:
        self.assert_refused(self.folder / "absent.json", "could not read")

    def test_an_oversize_file_is_refused(self) -> None:
        raw = b" " * (pak_manifest.MAX_MANIFEST_BYTES + 1)
        self.assert_refused(self.write_raw(raw), "larger")

    def test_text_that_is_not_json_is_refused(self) -> None:
        for raw in (b"{", b"\xff\xfe", b"[]", b'{"name": NaN}'):
            with self.subTest(raw=raw):
                self.assert_refused(self.write_raw(raw), "JSON")

    def test_a_key_given_twice_is_refused(self) -> None:
        raw = b'{"name": "example-pages", "name": "other-pages"}'
        self.assert_refused(self.write_raw(raw), "twice")


class BakedSettingsTest(ClientCase):
    """The page-app.json the Swift app reads."""

    def bake(self, document: object | None = None) -> dict[str, Any]:
        """The baked settings for *document* (the client's own when None)."""
        manifest = self.load(client_document() if document is None else document)
        baked = pak_manifest.baked_settings(manifest, Path("/invented/bin/python3"))
        return dict(json.loads(json.dumps(baked)))

    def test_the_keys_are_the_swift_contracts(self) -> None:
        baked = self.bake()
        expected = set(
            (
                "name display_name python actions menu_items settings_menu "
                "open_file_extensions secrets doctor_action document_kind "
                "new_title accept_extensions"
            ).split()
        )
        self.assertEqual(set(baked), expected)
        self.assertEqual(baked["name"], "example-pages")
        self.assertEqual(baked["display_name"], "Example Pages")
        self.assertEqual(baked["python"], str(Path("/invented/bin/python3").absolute()))
        self.assertIs(baked["settings_menu"], False)
        self.assertEqual(baked["open_file_extensions"], [])
        self.assertEqual(baked["secrets"], [])
        self.assertIsNone(baked["doctor_action"])
        self.assertEqual(baked["document_kind"], "folder")
        self.assertEqual(baked["new_title"], "New Example")
        self.assertEqual(baked["accept_extensions"], [])
        for action in baked["actions"].values():
            self.assertEqual(set(action), {"command", "timeout_seconds", "cancelable"})

    def test_a_relative_part_resolves_against_the_manifest_folder(self) -> None:
        fill = self.bake()["actions"]["fill"]
        self.assertEqual(
            fill["command"],
            [
                "{python}",
                str(self.folder / "backend" / "run.py"),
                "--action",
                "fill",
                "--request",
                "{request}",
            ],
        )
        self.assertEqual(fill["timeout_seconds"], 900.0)
        self.assertIs(fill["cancelable"], True)

    def test_a_nested_subpath_resolves_too(self) -> None:
        script = self.folder / "cw_app" / "cw_app.py"
        script.parent.mkdir()
        script.write_text("\n", encoding="utf-8", newline="\n")
        document = self.edited_action(
            lambda a: a.update(command=["{python}", "./cw_app/cw_app.py", "{request}"])
        )
        command = self.bake(document)["actions"]["fill"]["command"]
        self.assertEqual(command, ["{python}", str(script), "{request}"])

    def test_a_relative_python_is_made_absolute(self) -> None:
        manifest = pak_manifest.load_manifest(self.path)
        baked = pak_manifest.baked_settings(manifest, Path("venv/bin/python"))
        self.assertTrue(Path(str(baked["python"])).is_absolute())


class FuzzTest(unittest.TestCase):
    """Whatever a manifest holds, the parser answers a Manifest or a ManifestError."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        write_client(self.folder)

    @given(st.one_of(_JSON, st.tuples(_KEYS, _JSON)))
    # Seeds: a NUL reaching os.path.realpath once raised a bare ValueError.
    @example(("root", "a\x00"))
    @example(("web_extra", {"vendor/a.js": "a\x00"}))
    def test_fuzz_parse_manifest(self, drawn: object) -> None:
        if isinstance(drawn, tuple):
            key, value = drawn
            document: object = {**client_document(), key: value}
        else:
            document = drawn
        try:
            manifest = pak_manifest.parse_manifest(document, self.folder)
        except ManifestError:
            return
        self.assertIsInstance(manifest, pak_manifest.Manifest)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
