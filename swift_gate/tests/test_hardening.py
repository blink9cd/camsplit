"""Grouped suite: security and input-hardening regression tests for ``swift_gate``.

Covers symlinked ``codecov/`` refusal (M23), finite bounded ``--min-percent`` validation
(M24), non-leaking TOML error and recursion handling in signing config (M25), scratch
confinement of ``--show-bin-path`` and no-follow product copy (M26), bounded no-follow
UTF-8 coverage-report reads and ``--json`` on ``SUBJECT_NOTHING`` (M27), and
``O_NOFOLLOW`` parent open, strict export typing, and symlink/size guards in source
discovery and marker scanning (L15).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _fixtures import StagedRunner, dump_package, export_data, make_package, write

import swgate_coverage
import swgate_markers
import swgate_scratch
import swgate_signing
import swgate_stages
import swgate_subject
import swift_gate
from swgate_model import (
    ConfigError,
    Configured,
    GateOptions,
    ParseError,
    SigningConfigError,
    Subject,
)

PYPROJECT = '[tool.swift_gate]\nmacos_floor = "14"\n'
FAKE_TEAM = "ABCDE12345"
FAKE_IDENTITY = f"Apple Development: Example ({FAKE_TEAM})"
EXECUTABLE = {
    "name": "hello",
    "settings": [],
    "targets": ["Hello"],
    "type": {"executable": None},
}


@unittest.skipIf(sys.platform == "win32", "POSIX symlinks under test")
class StaleReportSymlinkTests(unittest.TestCase):
    """M23: symlinked codecov/ directories are refused and never unlinked outside scratch."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.scratch = base / "scratch"
        self.scratch.mkdir()
        self.outside = base / "outside"
        self.victim = write(self.outside / "victim.json", "{}")

    def test_top_level_symlinked_codecov_dir_is_refused(self) -> None:
        (self.scratch / "codecov").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(swgate_stages.ScratchError) as caught:
            swgate_stages._clear_stale_reports(self.scratch)
        self.assertEqual(caught.exception.action, "clear")
        self.assertTrue(self.victim.is_file())

    def test_nested_symlinked_codecov_dir_is_refused(self) -> None:
        nested = self.scratch / "triple" / "debug"
        nested.mkdir(parents=True)
        (nested / "codecov").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(swgate_stages.ScratchError) as caught:
            swgate_stages._clear_stale_reports(self.scratch)
        self.assertEqual(caught.exception.action, "clear")
        self.assertTrue(self.victim.is_file())


class PortableHardeningTests(unittest.TestCase):
    """Cross-platform coverage for stale-report symlink refusal, no-follow copy, and source filters."""

    def test_clear_stale_reports_refuses_symlinked_codecov_portable(self) -> None:
        with TemporaryDirectory() as tmp:
            scratch = Path(tmp).resolve() / "scratch"
            codecov = scratch / "codecov"
            report = write(codecov / "Floor.json", "{}")
            real_is_symlink = Path.is_symlink

            def fake_symlink(path: Path) -> bool:
                if path == codecov:
                    return True
                return real_is_symlink(path)

            with (
                mock.patch.object(
                    Path, "is_symlink", autospec=True, side_effect=fake_symlink
                ),
                self.assertRaises(swgate_stages.ScratchError) as caught,
            ):
                swgate_stages._clear_stale_reports(scratch)
            self.assertEqual(caught.exception.action, "clear")
            self.assertTrue(report.is_file())

    def test_copy_regular_nofollow_copies_and_rejects_non_regular_or_existing(
        self,
    ) -> None:
        import stat

        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            src = write(base / "src.bin", "data")
            dest = base / "out.bin"
            self.assertEqual(swgate_scratch.copy_regular_nofollow(src, dest), dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "data")
            with self.assertRaises(FileExistsError):
                swgate_scratch.copy_regular_nofollow(src, dest)
            fake_dir = mock.Mock(st_mode=stat.S_IFDIR | 0o755)
            with (
                mock.patch.object(os, "fstat", return_value=fake_dir),
                self.assertRaises(OSError),
            ):
                swgate_scratch.copy_regular_nofollow(src, base / "out2.bin")

    def test_package_sources_filters_non_swift_excluded_non_regular_and_missing(
        self,
    ) -> None:
        import stat

        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            pkg = make_package(
                base / "pkg",
                {
                    "Sources/A/Real.swift": "let a = 1\n",
                    "Sources/A/Skip.swift": "let b = 2\n",
                    "Sources/A/FakeLink.swift": "let c = 3\n",
                    "Sources/A/README.md": "docs\n",
                },
            )
            fake_link = pkg / "Sources" / "A" / "FakeLink.swift"
            real_lstat = os.lstat

            def fake_lstat(path: Path) -> os.stat_result:
                if Path(path) == fake_link:
                    return os.stat_result(
                        (stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0)
                    )
                return real_lstat(path)

            with mock.patch.object(swgate_subject.os, "lstat", side_effect=fake_lstat):
                sources = swgate_subject.package_sources(
                    pkg, (pkg / "Sources" / "A" / "Skip.swift",)
                )
            empty_pkg = base / "empty_pkg"
            empty_pkg.mkdir()
            self.assertEqual(sources, (pkg / "Sources" / "A" / "Real.swift",))
            self.assertEqual(swgate_subject.package_sources(empty_pkg, ()), ())


class MinPercentValidationTests(unittest.TestCase):
    """M24: --min-percent must be finite and within [0.0, 100.0]."""

    def test_cli_rejects_non_finite_and_out_of_range_min_percent(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "pyproject.toml", PYPROJECT)
            for bad in ("nan", "inf", "-inf", "-0.1", "100.1"):
                with (
                    self.subTest(bad=bad),
                    self.assertRaises(SystemExit) as caught,
                    redirect_stderr(io.StringIO()),
                ):
                    swift_gate.main(["--path", str(root), "--min-percent", bad])
                self.assertEqual(caught.exception.code, 2)

    def test_cli_validates_timeout_and_nul_paths_and_report_value_error(self) -> None:
        parser = swift_gate.build_parser()
        for bad in ("0", "-1", "nan", "inf", "abc"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["--path", ".", "--timeout-seconds", bad])
            self.assertEqual(ctx.exception.code, 2)
        parsed = parser.parse_args(["--path", ".", "--timeout-seconds", "15"])
        self.assertEqual(parsed.timeout_seconds, 15.0)
        for argv in (
            ["--path", "a\x00b"],
            ["--path", ".", "--exclude", "a\x00b"],
            ["--path", ".", "--scratch-path", "a\x00b"],
            ["--path", ".", "--signing-config", "a\x00b"],
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as ctx:
                parser.parse_args(argv)
            self.assertEqual(ctx.exception.code, 2)
        with TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            nul_report = str(scratch / "a\x00b.json") + "\n"
            self.assertIsNone(swgate_stages._report_path(nul_report, scratch))

    def test_gate_options_rejects_non_finite_and_out_of_range_min_percent(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), -1.0, 100.5):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                GateOptions(
                    swift="swift",
                    macos_floor="14",
                    scratch_base=Path("/tmp/scratch"),
                    min_percent=bad,
                )


class SigningTomlHardeningTests(unittest.TestCase):
    """M25: TOML errors never leak signing.toml content; RecursionError is caught."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "signing.toml"

    def test_toml_decode_error_never_leaks_file_content(self) -> None:
        marker = "EXAMPLE_VALUE_999"
        write(self.path, f'identity = "{marker}" = broken\n').chmod(0o600)
        with self.assertRaises(SigningConfigError) as caught:
            swgate_signing.read_signing_identity(self.path, checkout_roots=())
        text = str(caught.exception)
        self.assertIn("is not TOML", text)
        self.assertNotIn(marker, text)

    def test_recursion_error_in_toml_loads_raises_signing_config_error(self) -> None:
        write(self.path, 'identity = "ok"\n').chmod(0o600)
        with (
            mock.patch.object(
                swgate_signing.tomllib, "loads", side_effect=RecursionError("deep")
            ),
            self.assertRaises(SigningConfigError) as caught,
        ):
            swgate_signing.read_signing_identity(self.path, checkout_roots=())
        self.assertIn("is not TOML", str(caught.exception))


class SignBinPathAndCopyTests(unittest.TestCase):
    """M26: bin_dir must resolve inside scratch and product copy must not follow symlinks."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = make_package(base / "checkout" / "pkg")
        write(self.root / "Sources/Floor/Floor.swift", "")
        self.opts = GateOptions(
            swift="swift",
            macos_floor="14",
            scratch_base=base / "scratch",
            min_percent=80.0,
            signing=Configured(FAKE_IDENTITY),
        )
        self.scratch = swgate_stages.scratch_for(self.root, self.opts.scratch_base)
        self.codecov = self.scratch / "codecov" / "Floor.json"
        self.outside_bin = base / "outside_bin"
        write(self.outside_bin / "hello", "outside")
        self.inside_bin = self.scratch / "out" / "Products" / "Debug"
        self.inside_bin.mkdir(parents=True)

    def _run_with_bin(
        self, bin_dir: Path
    ) -> tuple[swgate_stages.GateResult, list[list[str]]]:
        calls: list[list[str]] = []

        def fake_codesign(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout
            calls.append(list(argv))
            raise AssertionError("codesign must not be called")

        runner = StagedRunner(
            dump=dump_package(products=[EXECUTABLE]),
            codecov=self.codecov,
            report=export_data(self.root, self.scratch),
            bin_path=bin_dir,
        )
        result = swgate_stages.run_stages(
            Subject(self.root),
            self.opts,
            runner,
            codesign=fake_codesign,
        )
        return result, calls

    def test_bin_path_outside_scratch_or_missing_is_refused(self) -> None:
        for bad in (self.outside_bin, self.scratch / "missing_bin"):
            with self.subTest(bad=bad.name):
                result, calls = self._run_with_bin(bad)
                self.assertEqual(result.returncode, 1)
                self.assertIn("--show-bin-path", result.detail)
                self.assertEqual(calls, [])

    @unittest.skipIf(sys.platform == "win32", "POSIX symlinks under test")
    def test_copy_regular_nofollow_rejects_directory_and_existing_dest(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            subdir = base / "dir"
            subdir.mkdir()
            src = write(base / "src.bin", "data")
            dest = write(base / "dest.bin", "existing")
            with self.assertRaises(OSError):
                swgate_scratch.copy_regular_nofollow(subdir, base / "out1")
            with self.assertRaises(FileExistsError):
                swgate_scratch.copy_regular_nofollow(src, dest)

    @unittest.skipIf(sys.platform == "win32", "POSIX symlinks under test")
    def test_symlinked_built_product_is_refused(self) -> None:
        (self.inside_bin / "hello").symlink_to(self.outside_bin / "hello")
        result, calls = self._run_with_bin(self.inside_bin)
        self.assertEqual(result.returncode, 1)
        self.assertIn("hello", result.detail)
        self.assertEqual(calls, [])


class ReportReadAndJsonSkipTests(unittest.TestCase):
    """M27: bounded UTF-8 no-follow report read and valid JSON on SUBJECT_NOTHING."""

    def test_non_utf8_coverage_report_raises_parse_error(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = make_package(base / "pkg", {"Sources/Floor/Floor.swift": ""})
            opts = GateOptions(
                swift="swift", macos_floor="14", scratch_base=base / "scratch"
            )
            scratch = swgate_stages.scratch_for(root, opts.scratch_base)
            report = scratch / "codecov" / "Floor.json"
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_bytes(b"\xff\xfe\xfd")
            ctx = swgate_stages.StageContext(
                Subject(root), opts, StagedRunner(), scratch, StagedRunner()
            )
            progress = swgate_stages.Progress(report=report)
            with self.assertRaises(ParseError):
                swgate_stages.coverage_stage(ctx, progress)

    def test_read_refused_on_coverage_report_raises_parse_error(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = make_package(base / "pkg", {"Sources/Floor/Floor.swift": ""})
            opts = GateOptions(
                swift="swift", macos_floor="14", scratch_base=base / "scratch"
            )
            scratch = swgate_stages.scratch_for(root, opts.scratch_base)
            report = write(scratch / "codecov" / "Floor.json", "{}")
            ctx = swgate_stages.StageContext(
                Subject(root), opts, StagedRunner(), scratch, StagedRunner()
            )
            progress = swgate_stages.Progress(report=report)
            with (
                mock.patch.object(
                    swgate_stages.atomic_write,
                    "read_bytes_nofollow",
                    side_effect=swgate_stages.atomic_write.ReadRefused("too large"),
                ),
                self.assertRaises(ParseError),
            ):
                swgate_stages.coverage_stage(ctx, progress)

    def test_nothing_to_gate_with_json_emits_valid_json(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "pyproject.toml", PYPROJECT)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = swift_gate.main(["--path", str(root), "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["packages"], [])


class LowSeverityHardeningTests(unittest.TestCase):
    """L15: O_NOFOLLOW parent open, strict export types, symlink/size source guards."""

    @unittest.skipIf(sys.platform == "win32", "POSIX O_NOFOLLOW under test")
    def test_open_trusted_parent_passes_o_nofollow(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve() / "parent" / "scratch"
            base.parent.mkdir(parents=True)
            seen_flags: list[int] = []
            real_open = os.open

            def spy_open(path: object, flags: int, *args: object) -> int:
                seen_flags.append(flags)
                return real_open(path, flags, *args)  # type: ignore[arg-type]

            with mock.patch.object(swgate_scratch.os, "open", side_effect=spy_open):
                fd = swgate_scratch._open_trusted_parent(base)
            os.close(fd)
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        self.assertTrue(seen_flags and bool(seen_flags[0] & nofollow))

    def test_coverage_rejects_non_list_or_non_str_filenames_and_non_int_regions(
        self,
    ) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "pkg"
            src = str(root / "Sources" / "A.swift")
            bad_payloads = [
                {"data": [{"functions": [{"filenames": src, "regions": []}]}]},
                {"data": [{"functions": [{"filenames": [123], "regions": []}]}]},
                {
                    "data": [
                        {
                            "functions": [
                                {
                                    "filenames": [src],
                                    "regions": [[True, 1, 1, 2, 1, 0, 0, 0]],
                                }
                            ]
                        }
                    ]
                },
                {
                    "data": [
                        {
                            "functions": [
                                {
                                    "filenames": [src],
                                    "regions": [[1.5, 1, 1, 2, 1, 0, 0, 0]],
                                }
                            ]
                        }
                    ]
                },
                {
                    "data": [
                        {
                            "functions": [
                                {
                                    "filenames": [src],
                                    "regions": [["1", 1, 1, 2, 1, 0, 0, 0]],
                                }
                            ]
                        }
                    ]
                },
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload), self.assertRaises(ParseError):
                    swgate_coverage.parse_export(json.dumps(payload), root, ())

    @unittest.skipIf(sys.platform == "win32", "POSIX symlinks under test")
    def test_package_sources_skips_symlinks_non_swift_excluded_and_missing_dir(
        self,
    ) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            outside = write(base / "outside.swift", "let x = 1\n")
            pkg = make_package(
                base / "pkg",
                {
                    "Sources/A/Real.swift": "let a = 1\n",
                    "Sources/A/Skip.swift": "let b = 2\n",
                    "Sources/A/README.md": "docs\n",
                },
            )
            (pkg / "Sources" / "A" / "Link.swift").symlink_to(outside)
            sources = swgate_subject.package_sources(
                pkg, (pkg / "Sources" / "A" / "Skip.swift",)
            )
            empty_pkg = base / "empty_pkg"
            empty_pkg.mkdir()
            empty_sources = swgate_subject.package_sources(empty_pkg, ())
        self.assertEqual(sources, (pkg / "Sources" / "A" / "Real.swift",))
        self.assertEqual(empty_sources, ())

    @unittest.skipIf(sys.platform == "win32", "POSIX symlinks under test")
    def test_scan_markers_refuses_symlink_source(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            outside = write(base / "outside.swift", "// coverage: ignore\n")
            link = base / "pkg" / "Sources" / "Link.swift"
            link.parent.mkdir(parents=True)
            link.symlink_to(outside)
            with self.assertRaises(swgate_stages.atomic_write.ReadRefused):
                swgate_markers.scan_markers((link,), base / "pkg")


if __name__ == "__main__":
    unittest.main()
