"""mk_layout: a tray's layout file read and refused, and every path derived from it.

Every path is derived under an invented home, never the real one, and every refusal is
read from an invented layout file in a temporary folder.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - puts the kit's modules on sys.path
import _mk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import atomic_write  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_layout  # noqa: E402 - on sys.path once _mk_fixtures is imported

SAMPLE = fx.SAMPLE
#: Every base key, restated so a dropped key fails a test.
_KEYS = frozenset(
    {
        "version",
        "bundle_id",
        "launchd_label",
        "display_name",
        "app_name",
        "executable",
        "data_dir",
        "settings_file",
        "signing_config",
        "launch_agents_dir",
    }
)
#: An invented home; nothing is ever made under it.
_HOME = Path("/invented/home")
#: The sample's one declared extra.
_EXTRA = {"helper_label": "local.example.helper"}
_NAME_EXTRA = frozenset({"helper_label"})


def _sample_document() -> dict[str, str]:
    """The sample layout file's own JSON object."""
    document: dict[str, str] = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return document


class LoadLayoutTests(unittest.TestCase):
    """The base keys and the declared extras load; anything else is refused."""

    def load(self, document: object, **keys: frozenset[str]) -> mk_layout.Layout:
        """Load `document` written to a temporary layout file."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "layout.json"
            atomic_write.replace_text(path, json.dumps(document))
            return mk_layout.load_layout(path, **keys)

    def refused(self, document: object, **keys: frozenset[str]) -> str:
        """The LayoutError's text for `document`."""
        with self.assertRaises(mk_layout.LayoutError) as caught:
            self.load(document, **keys)
        return str(caught.exception)

    def test_the_base_keys_are_the_documented_ones(self) -> None:
        self.assertEqual(mk_layout.BASE_KEYS, _KEYS)
        self.assertEqual(mk_layout.OPTIONAL_KEYS, frozenset({"app_dir"}))
        self.assertEqual(frozenset(_sample_document()), _KEYS)

    def test_optional_app_dir_loads_and_is_checked_as_a_path(self) -> None:
        layout = self.load({**_sample_document(), "app_dir": "Applications"})
        self.assertEqual(layout.app_dir, "Applications")
        self.assertEqual(dict(layout.extras), {})

    def test_bad_app_dir_is_refused_naming_app_dir(self) -> None:
        for value in ("/abs", "~/x", "a/../b"):
            with self.subTest(value=value):
                text = self.refused({**_sample_document(), "app_dir": value})
                self.assertIn("app_dir", text)

    def test_base_keys_and_declared_extras_load(self) -> None:
        layout = self.load(
            {**_sample_document(), **_EXTRA}, name_keys=frozenset({"helper_label"})
        )
        self.assertEqual("local.example.menubar", layout.launchd_label)
        self.assertEqual(_EXTRA, dict(layout.extras))

    def test_the_sample_loads_with_no_extras(self) -> None:
        layout = mk_layout.load_layout(SAMPLE)
        self.assertEqual(layout.bundle_id, "local.example.menubar")
        self.assertEqual(layout.display_name, "Example")
        self.assertEqual(layout.executable, "example-menubar")
        self.assertEqual(dict(layout.extras), {})

    def test_the_extras_are_read_only(self) -> None:
        layout = mk_layout.load_layout(SAMPLE)
        with self.assertRaises(TypeError):
            layout.extras["x"] = "y"  # type: ignore[index] # proves the mapping is read-only

    def test_a_path_key_extra_loads_as_a_relative_path(self) -> None:
        document = {**_sample_document(), "cache_dir": "Library/Caches/example"}
        layout = self.load(document, path_keys=frozenset({"cache_dir"}))
        self.assertEqual(dict(layout.extras), {"cache_dir": "Library/Caches/example"})

    def test_an_undeclared_key_is_refused(self) -> None:
        with self.assertRaisesRegex(mk_layout.LayoutError, "helper_label"):
            self.load({**_sample_document(), **_EXTRA})

    def test_a_declared_key_the_file_lacks_is_refused(self) -> None:
        text = self.refused(_sample_document(), name_keys=_NAME_EXTRA)
        self.assertIn("missing key(s): helper_label", text)

    def test_a_missing_base_key_is_refused(self) -> None:
        document = _sample_document()
        del document["executable"]
        self.assertIn("missing key(s): executable", self.refused(document))

    def test_a_path_key_must_be_relative(self) -> None:
        for value in ("/abs", "~/invented"):
            with self.subTest(value=value):
                text = self.refused({**_sample_document(), "data_dir": value})
                self.assertIn("relative to the home folder", text)

    def test_a_dot_dot_path_is_refused(self) -> None:
        text = self.refused({**_sample_document(), "settings_file": "a/../../b"})
        self.assertIn("must not hold a .. part", text)

    def test_a_name_key_refuses_a_slash(self) -> None:
        for key in ("app_name", "launchd_label", "executable", "helper_label"):
            for value in ("a/b", ".", ".."):
                with self.subTest(key=key, value=value):
                    document = {**_sample_document(), **_EXTRA, key: value}
                    text = self.refused(document, name_keys=_NAME_EXTRA)
                    self.assertIn("one path part", text)

    def test_an_unreadable_file(self) -> None:
        with self.assertRaises(mk_layout.LayoutError) as caught:
            mk_layout.load_layout(Path("/invented/missing/layout.json"))
        self.assertIn("cannot read", str(caught.exception))

    def test_not_json(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "layout.json"
            atomic_write.replace_text(path, "{")
            with self.assertRaises(mk_layout.LayoutError) as caught:
                mk_layout.load_layout(path)
        self.assertIn("not JSON", str(caught.exception))

    def test_not_an_object(self) -> None:
        self.assertIn("one JSON object", self.refused([]))

    def test_an_unknown_key(self) -> None:
        text = self.refused({**_sample_document(), "invented": "x"})
        self.assertIn("unknown key(s): invented", text)

    def test_a_value_that_is_not_a_string(self) -> None:
        text = self.refused({**_sample_document(), "version": 1})
        self.assertIn("must be a string", text)

    def test_an_empty_value(self) -> None:
        self.assertIn("is empty", self.refused({**_sample_document(), "version": ""}))


class CheckValueFuzzTests(unittest.TestCase):
    """`_check_value` never raises anything but LayoutError, and what it keeps is safe."""

    @given(
        st.sampled_from(sorted(_KEYS | {"app_dir"})),
        st.one_of(st.text(), st.integers(), st.none()),
    )
    def test_fuzz__check_value(self, key: str, value: object) -> None:
        # A value is returned unchanged or refused with LayoutError, never anything else,
        # and one returned for a path key can neither be absolute nor climb out.
        try:
            kept = mk_layout._check_value(key, value, frozenset(), frozenset())
        except mk_layout.LayoutError:
            return
        self.assertEqual(kept, value)
        if key in {
            "app_dir",
            "data_dir",
            "settings_file",
            "signing_config",
            "launch_agents_dir",
        }:
            self.assertFalse(Path(kept).is_absolute())
            self.assertNotIn("..", Path(kept).parts)
        if key in {"app_name", "launchd_label", "executable"}:
            self.assertNotIn("/", kept)


class PathsTests(unittest.TestCase):
    """Every path the tray uses sits under the home a caller names."""

    def test_paths_sit_under_the_given_home(self) -> None:
        paths = mk_layout.load_layout(SAMPLE).paths(Path("/home-x"))
        self.assertEqual(
            Path("/home-x/Library/LaunchAgents/local.example.menubar.plist"),
            paths.launch_agent_plist,
        )
        self.assertEqual(paths.data_dir / "logs" / "err.log", paths.err_log)

    def test_every_path_is_under_the_home(self) -> None:
        layout = mk_layout.load_layout(SAMPLE)
        self.assertIsNone(layout.app_dir)
        paths = layout.paths(_HOME)
        data = _HOME / "Library/Application Support/example/menubar"
        self.assertEqual(paths.data_dir, data)
        self.assertEqual(paths.app_dir, data)
        self.assertEqual(paths.settings_file, data / "settings.json")
        self.assertEqual(paths.app_bundle, data / "Example.app")
        self.assertEqual(paths.legacy_bundle, data / "Example.app")
        self.assertEqual(paths.logs_dir, data / "logs")
        self.assertEqual(paths.out_log, data / "logs" / "out.log")
        self.assertEqual(
            paths.signing_config, _HOME / ".config/swift_gate/signing.toml"
        )
        self.assertEqual(paths.launch_agents_dir, _HOME / "Library/LaunchAgents")

    def test_paths_with_app_dir_put_the_bundle_there_and_keep_legacy_in_data(
        self,
    ) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "layout.json"
            atomic_write.replace_text(
                path, json.dumps({**_sample_document(), "app_dir": "Applications"})
            )
            paths = mk_layout.load_layout(path).paths(_HOME)
        data = _HOME / "Library/Application Support/example/menubar"
        apps = _HOME / "Applications"
        self.assertEqual(paths.app_dir, apps)
        self.assertEqual(paths.app_bundle, apps / "Example.app")
        self.assertEqual(paths.legacy_bundle, data / "Example.app")
        self.assertEqual(paths.data_dir, data)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
