"""Portable Homebrew runtime settings, secure timestamping, and notarization in page_app_kit.

Covers `pak_manifest.baked_settings` portable mode, strict formula and relative-path
validation, `pak_install.install_app` portable/timestamp/notarize options, and the CLI
flags in `page_app_kit.py`.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    InstallKit,
    client_document,
    make_install_kit,
    write_client,
)
import app_bundle  # noqa: E402 - on sys.path once _pak_fixtures is imported
import page_app_kit  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_install  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import sa_notarize  # noqa: E402 - on sys.path once _pak_fixtures is imported
from app_bundle import Refused  # noqa: E402
from pak_manifest import ManifestError  # noqa: E402


_POSIX_INSTALL = "install_app requires POSIX private folders"


class PortableBakedSettingsTest(unittest.TestCase):
    """`baked_settings(..., homebrew=...)` emits zero build-machine paths."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        manifest_path = write_client(self.folder, client_document())
        self.manifest = pak_manifest.load_manifest(manifest_path)

    def test_portable_settings_omit_python_and_keep_relative_scripts(self) -> None:
        homebrew = {
            "formula": "example-tool",
            "python_rel": "libexec/venv/bin/python",
            "root_rel": "libexec",
        }
        baked = pak_manifest.baked_settings(
            self.manifest, Path("/invented/build/python3"), homebrew=homebrew
        )
        self.assertNotIn("python", baked)
        self.assertEqual(baked["homebrew"], homebrew)
        actions = baked["actions"]
        assert isinstance(actions, dict)
        fill = actions["fill"]
        assert isinstance(fill, dict)
        self.assertEqual(
            fill["command"],
            [
                "{python}",
                "./backend/run.py",
                "--action",
                "fill",
                "--request",
                "{request}",
            ],
        )
        dumped = json.dumps(baked, sort_keys=True)
        self.assertNotIn(str(self.folder), dumped)
        self.assertNotIn("/invented/build/python3", dumped)

    def test_portable_settings_accept_python_none(self) -> None:
        homebrew = {
            "formula": "example-tool",
            "python_rel": "libexec/venv/bin/python",
            "root_rel": "libexec/sub",
        }
        baked = pak_manifest.baked_settings(self.manifest, None, homebrew=homebrew)
        self.assertEqual(baked["homebrew"], homebrew)
        self.assertNotIn("python", baked)

    def test_missing_both_python_and_homebrew_is_refused(self) -> None:
        with self.assertRaises(ManifestError):
            pak_manifest.baked_settings(self.manifest, None)

    def test_invalid_formula_tokens_are_refused(self) -> None:
        for bad in (
            "",
            "Example",
            "1tool",
            "-tool",
            "tool-",
            "tool--name",
            "tool_name",
            "tool/name",
            "tool name",
            "tool\nname",
        ):
            with self.subTest(formula=bad):
                with self.assertRaises(ManifestError):
                    pak_manifest.baked_settings(
                        self.manifest,
                        None,
                        homebrew={
                            "formula": bad,
                            "python_rel": "libexec/venv/bin/python",
                            "root_rel": "libexec",
                        },
                    )

    def test_invalid_relative_paths_are_refused(self) -> None:
        for field in ("python_rel", "root_rel"):
            for bad in (
                "",
                "/opt/homebrew/bin/python",
                "../libexec/python",
                "libexec/../etc/passwd",
                "libexec//python",
                "./libexec/python",
                "libexec/.",
                "libexec\\python",
                "libexec\x00python",
                "libexec\npython",
            ):
                with self.subTest(field=field, bad=bad):
                    hb = {
                        "formula": "example-tool",
                        "python_rel": "libexec/venv/bin/python",
                        "root_rel": "libexec",
                    }
                    hb[field] = bad
                    with self.assertRaises(ManifestError):
                        pak_manifest.baked_settings(self.manifest, None, homebrew=hb)

    def test_homebrew_shape_errors_are_refused(self) -> None:
        bad_shapes: tuple[Any, ...] = (
            "not-a-mapping",
            {"formula": "example-tool"},
            {
                "formula": "example-tool",
                "python_rel": "libexec/venv/bin/python",
                "root_rel": "libexec",
                "extra": "nope",
            },
            {
                "formula": 123,
                "python_rel": "libexec/venv/bin/python",
                "root_rel": "libexec",
            },
        )
        for bad in bad_shapes:
            with self.subTest(bad=bad):
                with self.assertRaises(ManifestError):
                    pak_manifest.baked_settings(self.manifest, None, homebrew=bad)


class PortableInstallTest(unittest.TestCase):
    """Portable dry-bundle builds, secure timestamps, and notarization in `pak_install`."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name).resolve() / "portable"

    def test_portable_dry_bundle_signs_with_timestamp_and_omits_machine_paths(
        self,
    ) -> None:
        # Remove local python executable to prove portable mode skips check_python.
        self.kit.python.unlink()
        bundle = pak_install.install_app(
            self.kit.manifest(),
            self.kit.python,
            self.kit.signing_config,
            self.kit.host,
            dry_bundle=self.out,
            portable_formula="example-tool",
            root_rel="libexec/app",
            secure_timestamp=True,
        )
        self.assertEqual(bundle, self.out / "Example Pages.app")
        self.assertFalse(self.kit.installed().exists())
        settings_path = bundle / "Contents" / "Resources" / "page-app.json"
        raw_text = settings_path.read_text(encoding="utf-8")
        settings = json.loads(raw_text)
        self.assertNotIn("python", settings)
        self.assertEqual(
            settings["homebrew"],
            {
                "formula": "example-tool",
                "python_rel": "libexec/venv/bin/python",
                "root_rel": "libexec/app",
            },
        )
        self.assertNotIn(str(self.kit.base.checkout), raw_text)
        self.assertNotIn(str(self.kit.base.home), raw_text)
        (sign_call,) = [c for c in self.kit.base.tools.calls if "--sign" in c]
        self.assertIn("--timestamp", sign_call)
        self.assertNotIn("--timestamp=none", sign_call)
        self.assertIn("runtime", sign_call)

    def test_portable_formula_requires_dry_bundle(self) -> None:
        with self.assertRaises(Refused) as caught:
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                portable_formula="example-tool",
            )
        self.assertIn("dry_bundle", str(caught.exception))

    def test_invalid_portable_formula_is_refused_before_build(self) -> None:
        with self.assertRaises(Refused):
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                dry_bundle=self.out,
                portable_formula="Bad_Formula",
            )
        self.assertNotIn("build", self.kit.log)

    def test_notarize_profile_requires_dry_bundle_and_secure_timestamp(self) -> None:
        with self.assertRaises(Refused) as caught_dry:
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                secure_timestamp=True,
                notarize_profile="release-profile",
            )
        self.assertIn("dry_bundle", str(caught_dry.exception))
        with self.assertRaises(Refused) as caught_ts:
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                dry_bundle=self.out,
                portable_formula="example-tool",
                secure_timestamp=False,
                notarize_profile="release-profile",
            )
        self.assertIn("secure_timestamp", str(caught_ts.exception))

    def test_invalid_notarize_profile_is_refused_before_build(self) -> None:
        for bad in ("", "-flag", "has space", "bad/profile"):
            with self.subTest(profile=bad):
                with self.assertRaises(Refused):
                    pak_install.install_app(
                        self.kit.manifest(),
                        self.kit.python,
                        self.kit.signing_config,
                        self.kit.host,
                        dry_bundle=self.out,
                        portable_formula="example-tool",
                        secure_timestamp=True,
                        notarize_profile=bad,
                    )
        self.assertNotIn("build", self.kit.log)

    def test_secure_timestamp_with_adhoc_identity_is_refused(self) -> None:
        self.kit.signing_config.unlink()
        with self.assertRaises(Refused):
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                dry_bundle=self.out,
                portable_formula="example-tool",
                secure_timestamp=True,
            )

    def test_notarize_profile_invokes_sa_notarize_and_prints_digest(self) -> None:
        expected_zip = self.out / "Example Pages.app.zip"
        fake_result = sa_notarize.NotarizeResult(
            zip_path=expected_zip, sha256="a" * 64, submission_id="sub-123"
        )
        with mock.patch.object(
            sa_notarize, "notarize_bundle", return_value=fake_result
        ) as notarize:
            bundle = pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
                dry_bundle=self.out,
                portable_formula="example-tool",
                secure_timestamp=True,
                notarize_profile="release-profile",
            )
        self.assertEqual(bundle, self.out / "Example Pages.app")
        notarize.assert_called_once_with(
            self.kit.host,
            bundle,
            keychain_profile="release-profile",
            out_zip=expected_zip,
        )
        self.assertIn("a" * 64, self.kit.output())
        self.assertFalse(self.kit.installed().exists())

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_local_install_still_uses_timestamp_none(self) -> None:
        calls: list[dict[str, Any]] = []
        original = app_bundle.sign_bundle

        def capture(*args: Any, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return original(*args, **kwargs)

        with mock.patch.object(app_bundle, "sign_bundle", capture):
            pak_install.install_app(
                self.kit.manifest(),
                self.kit.python,
                self.kit.signing_config,
                self.kit.host,
            )
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["secure_timestamp"], False)


class PortableCLITest(unittest.TestCase):
    """CLI flags `--portable-formula`, `--root-rel`, `--secure-timestamp`, `--notarize-profile`."""

    def setUp(self) -> None:
        self.kit: InstallKit = make_install_kit(self)

    def test_portable_options_refused_outside_install_app(self) -> None:
        for opt in (
            ["--portable-formula", "example-tool"],
            ["--root-rel", "libexec/sub"],
            ["--secure-timestamp"],
            ["--notarize-profile", "prof"],
        ):
            with self.subTest(option=opt[0]):
                err = io.StringIO()
                with (
                    contextlib.redirect_stderr(err),
                    self.assertRaises(SystemExit) as stop,
                ):
                    page_app_kit.main(
                        ["--mode", "check-manifest", *opt],
                        manifest=self.kit.manifest_path,
                        entry=self.kit.entry,
                    )
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("install-app", err.getvalue())

    def test_root_rel_without_portable_formula_is_usage_error(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            page_app_kit.main(
                ["--mode", "install-app", "--root-rel", "libexec/sub"],
                manifest=self.kit.manifest_path,
                entry=self.kit.entry,
                home=self.kit.base.home,
                host=self.kit.host,
            )
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("--portable-formula", err.getvalue())

    def test_cli_forwards_portable_options_to_run_install(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder).resolve() / "out"
            with mock.patch.object(pak_install, "run_install", return_value=0) as run:
                code = page_app_kit.main(
                    [
                        "--mode",
                        "install-app",
                        "--dry-bundle",
                        str(out),
                        "--portable-formula",
                        "example-tool",
                        "--root-rel",
                        "libexec/sub",
                        "--secure-timestamp",
                        "--notarize-profile",
                        "release-prof",
                    ],
                    manifest=self.kit.manifest_path,
                    entry=self.kit.entry,
                    home=self.kit.base.home,
                    host=self.kit.host,
                )
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.kwargs["dry_bundle"], out)
        self.assertEqual(run.call_args.kwargs["portable_formula"], "example-tool")
        self.assertEqual(run.call_args.kwargs["root_rel"], "libexec/sub")
        self.assertIs(run.call_args.kwargs["secure_timestamp"], True)
        self.assertEqual(run.call_args.kwargs["notarize_profile"], "release-prof")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
