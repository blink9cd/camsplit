"""The manifest's ``accepts``: what a drop takes, and how a dropped folder is expanded."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import sample_document  # noqa: E402 - puts the kit's src/ on sys.path
from _dk_settings_fixtures import FOLDER, SWITCH  # noqa: E402 - shared declarations
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported

_ALBUMS: dict[str, object] = {
    "folders": True,
    "extensions": [],
    "expand": "albums",
    "album_extensions": [".mp3"],
}


class AcceptsCase(unittest.TestCase):
    """Parses a sample manifest whose accepts is the value under test."""

    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tool_dir = Path(work.name)

    def accepts(
        self, value: dict[str, object], settings: list[dict[str, object]] | None = None
    ) -> dk_manifest.Accepts:
        """The Accepts parsed from a manifest with *value* and, if any, *settings*."""
        document = sample_document(accepts=value)
        if settings is not None:
            document["settings"] = settings
            command = document["command"]
            assert isinstance(command, list)
            document["command"] = [*command, "{settings}"]
        return dk_manifest.parse_manifest(document, self.tool_dir).accepts

    def refused(
        self, value: dict[str, object], settings: list[dict[str, object]] | None = None
    ) -> str:
        """The refusal message for a manifest with *value* as its accepts."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.accepts(value, settings)
        return str(caught.exception)


class ExpandFieldTest(AcceptsCase):
    """accepts.expand: a mode's name, or the older true and false."""

    def test_left_out_null_and_false_all_mean_no_expansion(self) -> None:
        plain: dict[str, object] = {"folders": True, "extensions": []}
        for value in (plain, plain | {"expand": None}, plain | {"expand": False}):
            with self.subTest(value=value):
                self.assertIsNone(self.accepts(value).expand)

    def test_true_is_read_as_files(self) -> None:
        for value in (True, "files"):
            with self.subTest(value=value):
                loaded = self.accepts(
                    {"folders": True, "extensions": [".mov"], "expand": value}
                )
                self.assertEqual(loaded, dk_manifest.Accepts(True, (".mov",), "files"))

    def test_files_recursive_loads(self) -> None:
        loaded = self.accepts(
            {"folders": True, "extensions": [".mov"], "expand": "files-recursive"}
        )
        self.assertEqual(loaded.expand, "files-recursive")

    def test_any_other_value_is_refused(self) -> None:
        for value in (1, "true", "", "Albums", ["files"]):
            with self.subTest(value=value):
                self.assertIn(
                    "accepts.expand must be true, false, "
                    "files, files-recursive or albums",
                    self.refused(
                        {"folders": True, "extensions": [".mov"], "expand": value}
                    ),
                )

    def test_every_mode_needs_folders(self) -> None:
        for mode in (True, "files", "files-recursive", "albums"):
            with self.subTest(mode=mode):
                self.assertIn(
                    "accepts.expand needs folders: true",
                    self.refused(
                        {"folders": False, "extensions": [".mov"], "expand": mode}
                    ),
                )

    def test_the_file_modes_need_extensions(self) -> None:
        for mode in (True, "files", "files-recursive"):
            with self.subTest(mode=mode):
                self.assertIn(
                    "accepts.expand needs extensions",
                    self.refused({"folders": True, "extensions": [], "expand": mode}),
                )


class SkipFoldersTest(AcceptsCase):
    """accepts.skip_folders_holding, for files-recursive alone."""

    def test_the_names_load(self) -> None:
        fields: dict[str, object] = {
            "folders": True,
            "extensions": [".mov"],
            "expand": "files-recursive",
        }
        self.assertEqual(self.accepts(fields).skip_folders_holding, ())
        fields["skip_folders_holding"] = [".mark", "plan.json"]
        self.assertEqual(
            self.accepts(fields).skip_folders_holding, (".mark", "plan.json")
        )

    def test_a_name_is_one_path_part(self) -> None:
        for name in ("", "a/b", ".."):
            with self.subTest(name=name):
                self.assertIn(
                    "accepts.skip_folders_holding",
                    self.refused(
                        {
                            "folders": True,
                            "extensions": [".mov"],
                            "expand": "files-recursive",
                            "skip_folders_holding": [name],
                        }
                    ),
                )

    def test_it_goes_with_files_recursive_only(self) -> None:
        for fields in (
            _ALBUMS,
            {"folders": True, "extensions": [".mov"], "expand": "files"},
            {"folders": True, "extensions": [".mov"]},
        ):
            with self.subTest(expand=fields.get("expand")):
                self.assertIn(
                    "accepts.skip_folders_holding goes with expand: files-recursive only",
                    self.refused(fields | {"skip_folders_holding": [".mark"]}),
                )


class AlbumFieldsTest(AcceptsCase):
    """accepts.album_extensions and accepts.library_setting, for albums alone."""

    def test_albums_loads_with_no_accepted_file(self) -> None:
        loaded = self.accepts(_ALBUMS)
        self.assertEqual(loaded.expand, "albums")
        self.assertEqual(loaded.extensions, ())
        self.assertEqual(loaded.album_extensions, (".mp3",))
        self.assertIsNone(loaded.library_setting)

    def test_albums_needs_album_extensions(self) -> None:
        missing: tuple[list[str] | None, ...] = (None, [])
        for value in missing:
            with self.subTest(value=value):
                self.assertIn(
                    "accepts.expand albums needs album_extensions",
                    self.refused(_ALBUMS | {"album_extensions": value}),
                )

    def test_an_album_extension_is_checked_as_an_extension_is(self) -> None:
        self.assertIn("MP3", self.refused(_ALBUMS | {"album_extensions": [".MP3"]}))

    def test_the_two_keys_go_with_albums_only(self) -> None:
        for key, value in (("album_extensions", [".mp3"]), ("library_setting", "work")):
            for mode in (None, "files-recursive"):
                with self.subTest(key=key, mode=mode):
                    fields: dict[str, object] = {
                        "folders": True,
                        "extensions": [".mov"],
                        "expand": mode,
                        key: value,
                    }
                    self.assertIn(
                        f"accepts.{key} goes with expand: albums only",
                        self.refused(fields),
                    )

    def test_library_setting_names_a_declared_folder_setting(self) -> None:
        naming = _ALBUMS | {"library_setting": FOLDER["key"]}
        self.assertEqual(self.accepts(naming, [FOLDER]).library_setting, FOLDER["key"])
        self.assertIn(
            "accepts.library_setting names no setting", self.refused(naming, [SWITCH])
        )
        self.assertIn(
            "accepts.library_setting names a switch setting, not a folder",
            self.refused(_ALBUMS | {"library_setting": SWITCH["key"]}, [SWITCH]),
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
