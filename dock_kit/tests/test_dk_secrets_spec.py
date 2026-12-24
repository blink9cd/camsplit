"""dk_secrets_spec: a manifest's declared secrets, accepted per format or refused."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _dk_seams  # noqa: E402, F401 - puts sibling libraries on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402
from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
import dk_app_layout  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_secrets_spec  # noqa: E402 - on sys.path once _dk_fixtures is imported

RAW_SECRET: dict[str, Any] = {
    "id": "api_token",
    "label": "API Token",
    "target": "~/.config/example-tool/token",
    "format": "raw",
}

ENV_SECRET: dict[str, Any] = {
    "id": "service_key",
    "label": "Service API Key",
    "help": "Stored in your local .env file.",
    "target": "~/.config/example-tool/.env",
    "format": "env",
    "env_key": "SERVICE_API_KEY",
}

TOML_SECRET: dict[str, Any] = {
    "id": "lyrics_token",
    "label": "Lyrics Provider Token",
    "help": "Paste your provider token.",
    "target": "~/.config/example-tool/config.toml",
    "format": "toml_key",
    "section": "provider.api",
    "key": "token",
}

TOML_TOP_SECRET: dict[str, Any] = {
    "id": "top_key",
    "label": "Top-level TOML Key",
    "target": "~/.config/example-tool/top.toml",
    "format": "toml_key",
    "key": "api_key",
}


def _with_secrets(*entries: dict[str, Any]) -> dict[str, Any]:
    """The sample manifest with *entries* as its `secrets` list."""
    doc = sample_document()
    doc["secrets"] = [copy.deepcopy(entry) for entry in entries]
    return doc


class AcceptSecretsTests(ManifestCase):
    """Valid secret declarations load into frozen SecretSpecs."""

    def test_omitted_or_null_secrets_is_empty(self) -> None:
        self.assertEqual(self.load(sample_document()).secrets, ())
        doc = sample_document()
        doc["secrets"] = None
        self.assertEqual(self.load(doc).secrets, ())

    def test_raw_secret(self) -> None:
        (spec,) = self.load(_with_secrets(RAW_SECRET)).secrets
        self.assertEqual(
            spec,
            dk_secrets_spec.SecretSpec(
                id="api_token",
                label="API Token",
                target="~/.config/example-tool/token",
                format="raw",
            ),
        )

    def test_env_secret(self) -> None:
        (spec,) = self.load(_with_secrets(ENV_SECRET)).secrets
        self.assertEqual(spec.id, "service_key")
        self.assertEqual(spec.format, "env")
        self.assertEqual(spec.env_key, "SERVICE_API_KEY")
        self.assertEqual(spec.help, "Stored in your local .env file.")

    def test_toml_secret_with_and_without_section(self) -> None:
        specs = self.load(_with_secrets(TOML_SECRET, TOML_TOP_SECRET)).secrets
        self.assertEqual(len(specs), 2)
        self.assertEqual((specs[0].section, specs[0].key), ("provider.api", "token"))
        self.assertEqual((specs[1].section, specs[1].key), (None, "api_key"))

    def test_null_optional_fields_read_as_absent(self) -> None:
        entry = {**RAW_SECRET, "help": None}
        (spec,) = self.load(_with_secrets(entry)).secrets
        self.assertIsNone(spec.help)
        toml_entry = {**TOML_TOP_SECRET, "section": None}
        (toml_spec,) = self.load(_with_secrets(toml_entry)).secrets
        self.assertIsNone(toml_spec.section)

    def test_secret_document_round_trips_and_bakes_into_dock_app_json(self) -> None:
        write_icons(self.tool_dir)
        doc = phase2_document(
            secrets=[
                copy.deepcopy(RAW_SECRET),
                copy.deepcopy(ENV_SECRET),
                copy.deepcopy(TOML_SECRET),
            ]
        )
        manifest = self.load(doc)
        baked = dk_app_layout.settings_document(
            manifest, "/usr/bin/python3", self.root / "entry.py", None
        )
        self.assertEqual(
            baked["secrets"],
            [
                {
                    "id": "api_token",
                    "label": "API Token",
                    "target": "~/.config/example-tool/token",
                    "format": "raw",
                },
                {
                    "id": "service_key",
                    "label": "Service API Key",
                    "help": "Stored in your local .env file.",
                    "target": "~/.config/example-tool/.env",
                    "format": "env",
                    "env_key": "SERVICE_API_KEY",
                },
                {
                    "id": "lyrics_token",
                    "label": "Lyrics Provider Token",
                    "help": "Paste your provider token.",
                    "target": "~/.config/example-tool/config.toml",
                    "format": "toml_key",
                    "section": "provider.api",
                    "key": "token",
                },
            ],
        )

    def test_dock_app_json_omits_secrets_when_undeclared(self) -> None:
        write_icons(self.tool_dir)
        manifest = self.load(phase2_document())
        baked = dk_app_layout.settings_document(
            manifest, "/usr/bin/python3", self.root / "entry.py", None
        )
        self.assertNotIn("secrets", baked)


class RefuseSecretsTests(ManifestCase):
    """Malformed or unsafe secret declarations are refused with clear messages."""

    def _refuses(self, document: object, snippet: str) -> None:
        self.assertIn(snippet, self.refused(document))

    def test_empty_or_oversized_list_refused(self) -> None:
        self._refuses(_with_secrets(), "1 to")
        many = [
            {**RAW_SECRET, "id": f"tok_{i}"}
            for i in range(dk_secrets_spec.MAX_SECRETS + 1)
        ]
        self._refuses(_with_secrets(*many), "1 to")

    def test_duplicate_id_refused(self) -> None:
        self._refuses(_with_secrets(RAW_SECRET, RAW_SECRET), "repeats")

    def test_bad_id_refused(self) -> None:
        for bad in ("", "BadKey", "1abc", "a-b", "a" * 41, 123):
            with self.subTest(bad=bad):
                self._refuses(_with_secrets({**RAW_SECRET, "id": bad}), "secrets[0].id")

    def test_bad_label_or_help_refused(self) -> None:
        self._refuses(
            _with_secrets({**RAW_SECRET, "label": "x" * 81}), "secrets[0].label"
        )
        self._refuses(
            _with_secrets({**RAW_SECRET, "label": "line1\nline2"}), "secrets[0].label"
        )
        self._refuses(
            _with_secrets({**RAW_SECRET, "help": "line1\nline2"}), "secrets[0].help"
        )

    def test_target_must_be_under_home_without_traversal(self) -> None:
        bad_targets = (
            "",
            "/etc/passwd",
            "relative/path",
            "~/",
            "~/../.ssh/id_rsa",
            "~/.config/../../etc/hosts",
            "~/.config/./token",
            "~/.config//token",
            "~/.config/token/",
            "~/.config/bad space",
            "~/" + "a" * 257,
            42,
        )
        for bad in bad_targets:
            with self.subTest(bad=bad):
                self._refuses(
                    _with_secrets({**RAW_SECRET, "target": bad}), "secrets[0].target"
                )

    def test_bad_format_refused(self) -> None:
        for bad in ("yaml", "", 9):
            with self.subTest(bad=bad):
                self._refuses(
                    _with_secrets({**RAW_SECRET, "format": bad}), "secrets[0].format"
                )

    def test_format_specific_keys_enforced(self) -> None:
        # env_key only for env
        self._refuses(
            _with_secrets({**RAW_SECRET, "env_key": "FOO"}), "only for an env secret"
        )
        # missing env_key on env
        missing_env = {k: v for k, v in ENV_SECRET.items() if k != "env_key"}
        self._refuses(_with_secrets(missing_env), "secrets[0].env_key")
        # bad env_key
        for bad in ("", "1BAD", "BAD-KEY", "a" * 65, 5):
            with self.subTest(env_key=bad):
                self._refuses(
                    _with_secrets({**ENV_SECRET, "env_key": bad}), "secrets[0].env_key"
                )
        # section/key only for toml_key
        self._refuses(
            _with_secrets({**RAW_SECRET, "section": "api"}),
            "only for a toml_key secret",
        )
        self._refuses(
            _with_secrets({**ENV_SECRET, "key": "token"}),
            "only for a toml_key secret",
        )
        # missing key on toml_key
        missing_key = {k: v for k, v in TOML_SECRET.items() if k != "key"}
        self._refuses(_with_secrets(missing_key), "secrets[0].key")
        # bad key or section
        for bad in ("", "bad key", "a.b", "a" * 65, 7):
            with self.subTest(key=bad):
                self._refuses(
                    _with_secrets({**TOML_SECRET, "key": bad}), "secrets[0].key"
                )
        for bad in ("", ".a", "a.", "a..b", "bad section", "a" * 121, 7):
            with self.subTest(section=bad):
                self._refuses(
                    _with_secrets({**TOML_SECRET, "section": bad}),
                    "secrets[0].section",
                )

    def test_unknown_key_refused(self) -> None:
        self._refuses(_with_secrets({**RAW_SECRET, "extra": 1}), "unknown key")


_JSON_VALUE = st.recursive(
    st.none() | st.booleans() | st.integers(-10, 10) | st.text(max_size=24),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=12,
)


class FuzzParseSecretsTests(unittest.TestCase):
    """Property test for the `# fuzz-target` `dk_secrets_spec.parse_secrets`."""

    @given(document=_JSON_VALUE)
    def test_fuzz_parse_secrets(self, document: object) -> None:
        try:
            specs = dk_secrets_spec.parse_secrets(document)
        except dk_manifest.ManifestError:
            return
        self.assertGreaterEqual(len(specs), 1)
        self.assertLessEqual(len(specs), dk_secrets_spec.MAX_SECRETS)
        for spec in specs:
            self.assertTrue(spec.target.startswith("~/"))
            self.assertNotIn("..", spec.target.split("/"))


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
