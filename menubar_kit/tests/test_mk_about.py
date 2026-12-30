"""mk_about: optional About-box metadata parsing and Info.plist merge in `build_bundle`."""

from __future__ import annotations

import os
import plistlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_about  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mk_fixtures is imported

_APP = "Example.app"
_POSIX_ONLY = "symlinks and macOS .app builds require POSIX"


class ReadAboutPlistTest(unittest.TestCase):
    """`read_about_plist` validates optional About-box config and refuses unsafe inputs."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.config_path = self.kit.home / mk_about.ABOUT_RELPATH

    def _write_about(self, content: str | bytes) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            self.config_path.write_bytes(content)
        else:
            self.config_path.write_text(content, encoding="utf-8", newline="\n")

    def test_absent_config_returns_empty_mapping(self) -> None:
        self.assertEqual(mk_about.read_about_plist(self.kit.home), {})
        self.assertEqual(mk_bundle.read_about_plist(self.kit.home), {})

    def test_reads_both_credit_and_build_year(self) -> None:
        self._write_about(
            'credit = "Copyright 2026 Example Author"\nbuild_year = "2026.1"\n'
        )
        self.assertEqual(
            mk_about.read_about_plist(self.kit.home),
            {
                "NSHumanReadableCopyright": "Copyright 2026 Example Author",
                "CFBundleVersion": "2026.1",
            },
        )

    def test_reads_credit_only_or_build_year_only_or_empty(self) -> None:
        self._write_about('credit = "Example Author"\n')
        self.assertEqual(
            mk_about.read_about_plist(self.kit.home),
            {"NSHumanReadableCopyright": "Example Author"},
        )
        self._write_about('build_year = "2026"\n')
        self.assertEqual(
            mk_about.read_about_plist(self.kit.home),
            {"CFBundleVersion": "2026"},
        )
        self._write_about("# empty config\n")
        self.assertEqual(mk_about.read_about_plist(self.kit.home), {})

    def test_rejects_unknown_keys(self) -> None:
        self._write_about('credit = "Example Author"\nextra = "nope"\n')
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)

    def test_rejects_invalid_credit_values(self) -> None:
        for raw in (
            "credit = 123\n",
            'credit = ""\n',
            'credit = "   "\n',
            'credit = "Example\\nAuthor"\n',
            'credit = "Example\\u007fAuthor"\n',
        ):
            with self.subTest(raw=raw):
                self._write_about(raw)
                with self.assertRaises(mk_bundle.Refused):
                    mk_about.read_about_plist(self.kit.home)

    def test_rejects_invalid_build_year_values(self) -> None:
        for raw in (
            "build_year = 2026\n",
            'build_year = ""\n',
            'build_year = "26"\n',
            'build_year = "2026a"\n',
            'build_year = "2026."\n',
            'build_year = "2026..1"\n',
        ):
            with self.subTest(raw=raw):
                self._write_about(raw)
                with self.assertRaises(mk_bundle.Refused):
                    mk_about.read_about_plist(self.kit.home)

    def test_rejects_invalid_utf8_and_invalid_toml(self) -> None:
        self._write_about(b"\xff\xfeinvalid")
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)

        self._write_about("credit = [\n")
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)

    def test_rejects_oversized_and_directory_config(self) -> None:
        self._write_about(
            'credit = "' + ("a" * (mk_about.MAX_ABOUT_BYTES + 10)) + '"\n'
        )
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)

        self.config_path.unlink()
        self.config_path.mkdir()
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)

    @unittest.skipIf(sys.platform == "win32", _POSIX_ONLY)
    def test_rejects_symlink_config(self) -> None:
        target = self.kit.home / "real_about.toml"
        target.write_text('credit = "Example Author"\n', encoding="utf-8", newline="\n")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, self.config_path)
        with self.assertRaises(mk_bundle.Refused):
            mk_about.read_about_plist(self.kit.home)


@unittest.skipIf(sys.platform == "win32", _POSIX_ONLY)
class BuildBundleAboutMergeTest(unittest.TestCase):
    """`build_bundle` merges `about.toml` before explicit `options.plist_extra`."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()
        self.config_path = self.kit.home / mk_about.ABOUT_RELPATH

    def _write_about(self, text: str) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(text, encoding="utf-8", newline="\n")

    def test_about_metadata_applies_and_explicit_plist_extra_wins(self) -> None:
        self._write_about(
            'credit = "Copyright 2026 Example Author"\nbuild_year = "2026"\n'
        )
        options = mk_bundle.BundleOptions(plist_extra={"CFBundleVersion": "2026.99"})
        bundle = mk_bundle.build_bundle(
            self.kit.host,
            self.kit.layout,
            self.kit.package,
            self.out_dir,
            None,
            options=options,
        )
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(
            plist["NSHumanReadableCopyright"], "Copyright 2026 Example Author"
        )
        self.assertEqual(plist["CFBundleVersion"], "2026.99")

    def test_malformed_about_config_refuses_before_compiling(self) -> None:
        self._write_about('unknown_key = "bad"\n')
        with self.assertRaises(mk_bundle.Refused):
            mk_bundle.build_bundle(
                self.kit.host,
                self.kit.layout,
                self.kit.package,
                self.out_dir,
                None,
            )
        self.assertEqual(self.kit.log, [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
