"""Grouped suite: the stage pipeline for one package, driven through ``StagedRunner``.

No test here reaches the host: every command goes through the fake seam, which writes the
captured coverage export where a real ``swift test`` would.
"""

from __future__ import annotations

import dataclasses
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _fixtures import (
    FLOORPKG,
    StagedRunner,
    another_uid,
    dump_package,
    export_data,
    make_package,
    owned_as,
    write,
)

import swgate_stages
from swgate_model import Configured, GateOptions, GateResult, ParseError, Subject

# What SwiftPM prints while another of its processes holds the package's lock.
_LOCK_WAIT = (
    "Another instance of SwiftPM is already running using '/tmp/pkg/.build', "
    "waiting until that process has finished execution..."
)

FLOOR_SOURCE = (FLOORPKG / "Sources" / "Floor" / "Floor.swift").read_text(
    encoding="utf-8"
)


class _StageCase(unittest.TestCase):
    """A temp package shaped like floorpkg, a scratch base, and the export pointing at it."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = make_package(
            base / "floorpkg", {"Sources/Floor/Floor.swift": FLOOR_SOURCE}
        )
        self.opts = GateOptions(
            swift="swift", macos_floor="14", scratch_base=base / "scratch"
        )
        self.scratch = swgate_stages.scratch_for(self.root, self.opts.scratch_base)
        self.codecov = (
            self.scratch / "out" / "Products" / "Debug" / "codecov" / "Floor.json"
        )
        self.subject = Subject(self.root)

    def runner(
        self,
        *,
        dump: dict[str, object] | None = None,
        outcomes: Sequence[tuple[str, int, str]] = (),
        raises: dict[str, BaseException] | None = None,
    ) -> StagedRunner:
        """A fake whose test run writes the captured export for this package."""
        return StagedRunner(
            dump=dump,
            codecov=self.codecov,
            report=export_data(self.root, self.scratch),
            outcomes=outcomes,
            raises=raises,
        )

    def gate(
        self,
        runner: StagedRunner,
        *,
        timeout: float = 1200.0,
        min_percent: float = 100.0,
    ) -> swgate_stages.GateResult:
        """Run the pipeline with a timeout and threshold applied to the options."""
        opts = dataclasses.replace(self.opts, timeout=timeout, min_percent=min_percent)
        return swgate_stages.run_stages(self.subject, opts, runner)


class OrderTests(_StageCase):
    """The pipeline order, and which failures stop it."""

    def test_run_order_is_manifest_build_test_codecov_path(self) -> None:
        runner = self.runner()
        result = self.gate(runner)
        self.assertEqual(
            runner.stage_names(), ["manifest", "build", "test", "codecov-path"]
        )
        self.assertEqual((result.returncode, result.percent), (0, 100.0))

    def test_build_argv_carries_the_injected_bar(self) -> None:
        runner = self.runner()
        self.gate(runner)
        build = runner.calls[1]
        for flag in ("--build-tests", "--enable-code-coverage", "-warnings-as-errors"):
            self.assertIn(flag, build)
        self.assertEqual(build[build.index("--scratch-path") + 1], str(self.scratch))

    def test_test_argv_runs_the_tests_serially(self) -> None:
        # Profile counters are plain increments, so tests run in parallel can lose one,
        # and a region counted by subtraction then reads 0: the flake this pins out.
        runner = self.runner()
        self.gate(runner)
        test = runner.calls[2]
        self.assertIn("--skip-build", test)
        self.assertIn("--no-parallel", test)

    def test_build_failure_stops_before_test(self) -> None:
        runner = self.runner(outcomes=[("build --build-tests", 1, "error: boom")])
        result = self.gate(runner)
        self.assertEqual(runner.stage_names(), ["manifest", "build"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("error: boom", result.detail)

    def test_test_failure_is_exit_one(self) -> None:
        runner = self.runner(outcomes=[("--skip-build", 1, "Test failed")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertIn("swift test failed", result.detail)

    def test_manifest_failure_is_exit_one(self) -> None:
        result = self.gate(self.runner(outcomes=[("dump-package", 1, "bad manifest")]))
        self.assertEqual(result.returncode, 1)
        self.assertIn("bad manifest", result.detail)

    def test_unparseable_dump_raises(self) -> None:
        runner = self.runner(outcomes=[("dump-package", 0, "not json")])
        with self.assertRaises(ParseError):
            self.gate(runner)


class TimeoutTests(_StageCase):
    """A stage outliving its bound is exit 1 naming the stage."""

    def test_timeout_names_the_stage(self) -> None:
        for needle, stage in (
            ("dump-package", "manifest"),
            ("build --build-tests", "build"),
            ("--skip-build", "test"),
            ("--show-codecov-path", "test"),
        ):
            runner = self.runner(
                raises={needle: subprocess.TimeoutExpired("swift", 5.0)}
            )
            result = self.gate(runner, timeout=5.0)
            with self.subTest(stage=stage):
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"{stage} stage timed out after 5s", result.detail)


class ScratchTests(_StageCase):
    """The scratch path is outside the package, per package, and stale reports go."""

    def test_scratch_path_is_outside_the_package(self) -> None:
        runner = self.runner()
        self.gate(runner)
        self.assertNotIn(self.root, self.scratch.parents)
        self.assertEqual(self.scratch.parent, self.opts.scratch_base)
        self.assertEqual(len(self.scratch.name), 16)

    def test_default_base_is_under_the_temp_dir(self) -> None:
        base = swgate_stages.default_scratch_base()
        self.assertEqual(base.name, "swift_gate")
        self.assertNotIn(self.root, base.parents)

    @unittest.skipIf(
        sys.platform == "win32",
        "Windows does not enforce POSIX directory mode bits",
    )
    def test_the_base_is_made_the_user_s_alone(self) -> None:
        # --sign signs what it finds here, so no other user may write in the base.
        self.opts.scratch_base.mkdir(mode=0o777)
        self.opts.scratch_base.chmod(0o777)
        self.gate(self.runner())
        self.assertEqual(stat.S_IMODE(self.opts.scratch_base.stat().st_mode), 0o700)

    def test_a_link_at_the_base_is_refused_and_not_followed(self) -> None:
        target = self.opts.scratch_base.parent / "elsewhere"
        target.mkdir()
        self.opts.scratch_base.symlink_to(target, target_is_directory=True)
        with self.assertRaises(swgate_stages.ScratchError) as caught:
            swgate_stages.prepare_scratch(self.scratch, self.opts.scratch_base)
        self.assertEqual(caught.exception.action, "secure")
        self.assertEqual(list(target.iterdir()), [])

    def test_a_base_or_package_dir_that_cannot_be_made_is_create(self) -> None:
        blocker = write(self.opts.scratch_base.parent / "blocker", "")
        for scratch, base in (
            (blocker / "scratch" / "pkg", blocker / "scratch"),  # a file above the base
            (
                write(self.scratch, ""),
                self.opts.scratch_base,
            ),  # a file at the package's
        ):
            with (
                self.subTest(base=base.name),
                self.assertRaises(swgate_stages.ScratchError) as caught,
            ):
                swgate_stages.prepare_scratch(scratch, base)
            self.assertEqual(caught.exception.action, "create")

    def test_a_base_of_another_user_is_refused(self) -> None:
        if sys.platform == "win32":  # pragma: only-on win32
            self.skipTest("Windows has no POSIX uid to compare")
        # Another user stood in for on the base's inode alone, so its parent passes
        # and the base-uid check is the one that refuses.
        self.opts.scratch_base.mkdir()
        with (
            owned_as(self.opts.scratch_base, uid=another_uid()),
            self.assertRaises(swgate_stages.ScratchError) as caught,
        ):
            swgate_stages.prepare_scratch(self.scratch, self.opts.scratch_base)
        reason = str(caught.exception.error)
        self.assertIn("it belongs to another user", reason)
        self.assertNotIn("parent folder", reason)
        self.assertFalse(self.scratch.exists())

    def test_stale_report_is_deleted_and_never_read(self) -> None:
        write(self.codecov, "{}")
        runner = StagedRunner(codecov=self.codecov)  # this run writes no report
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no coverage report", result.detail)

    def test_a_dependency_s_own_codecov_files_are_left_alone(self) -> None:
        # SwiftPM clones dependencies into the scratch dir; a file one commits under a
        # codecov/ folder is the dependency's, never a stale report of this run.
        kept = [
            write(self.scratch / top / "Dep" / "codecov" / "Dep.json", "{}")
            for top in ("checkouts", "repositories", "artifacts")
        ]
        stale = write(self.scratch / "triple" / "debug" / "codecov" / "Old.json", "{}")
        # SwiftPM's `debug` link to its triple's folder: one report, reached twice.
        (self.scratch / "debug").symlink_to(self.scratch / "triple" / "debug")
        self.gate(self.runner())
        self.assertTrue(all(path.is_file() for path in kept))
        self.assertFalse(stale.exists())

    def test_codecov_path_failure_is_no_report(self) -> None:
        runner = self.runner(outcomes=[("--show-codecov-path", 1, "")])
        self.assertIn("no coverage report", self.gate(runner).detail)

    def test_lock_wait_line_after_the_path_is_skipped(self) -> None:
        result = self.gate(
            self.runner(
                outcomes=[
                    (
                        "--show-codecov-path",
                        0,
                        f"{self.codecov}\n{_LOCK_WAIT}\n",
                    )
                ]
            )
        )
        self.assertEqual(result.returncode, 0, result.detail)
        self.assertEqual(result.percent, 100.0)

    def test_lock_wait_line_before_the_path_is_skipped(self) -> None:
        result = self.gate(
            self.runner(
                outcomes=[
                    (
                        "--show-codecov-path",
                        0,
                        f"{_LOCK_WAIT}\n{self.codecov}\n",
                    )
                ]
            )
        )
        self.assertEqual(result.returncode, 0, result.detail)

    def test_only_a_lock_wait_line_is_no_report_and_shows_it(self) -> None:
        runner = self.runner(outcomes=[("--show-codecov-path", 0, f"{_LOCK_WAIT}\n")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no coverage report", result.detail)
        self.assertIn("Another instance of SwiftPM", result.detail)

    def test_relative_or_non_json_lines_are_not_the_report(self) -> None:
        relative = "out/Products/Debug/codecov/Floor.json"
        not_json = str(self.codecov.with_suffix(".txt"))
        runner = self.runner(
            outcomes=[("--show-codecov-path", 0, f"{relative}\n{not_json}\n")]
        )
        self.assertIn("no coverage report", self.gate(runner).detail)

    def test_a_report_outside_the_scratch_dir_is_refused(self) -> None:
        # A real export file, but beside the scratch dir rather than in it: the path line
        # is output, not a promise, so a report the run did not write there is not read.
        outside = self.scratch.parent / "elsewhere" / "Floor.json"
        runner = StagedRunner(
            codecov=outside, report=export_data(self.root, self.scratch)
        )
        result = self.gate(runner)
        self.assertTrue(outside.is_file())
        self.assertEqual(result.returncode, 1)
        self.assertIn("no coverage report", result.detail)

    def test_a_dotdot_path_out_of_the_scratch_dir_is_refused(self) -> None:
        outside = self.scratch.parent / "elsewhere" / "Floor.json"
        write(outside, "{}")
        escaping = self.scratch / ".." / "elsewhere" / "Floor.json"
        runner = self.runner(outcomes=[("--show-codecov-path", 0, f"{escaping}\n")])
        self.assertIn("no coverage report", self.gate(runner).detail)


class VerdictTests(_StageCase):
    """Findings, the threshold, the vacuous case, and the dead marker."""

    def test_floor_finding_fails_after_full_coverage(self) -> None:
        runner = self.runner(dump=dump_package(platforms=[]))
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertEqual([f.code for f in result.findings], ["SWG001"])
        self.assertEqual(result.percent, 100.0)

    def test_below_min_percent_lists_the_miss(self) -> None:
        write(
            self.root / "Sources/Floor/Floor.swift",
            FLOOR_SOURCE.replace("  // coverage: ignore: a debugger-only aid", ""),
        )
        result = self.gate(self.runner())
        self.assertEqual(result.returncode, 1)
        self.assertIn("< 100%", result.detail)
        self.assertEqual(result.misses, ("Sources/Floor/Floor.swift:17:48",))

    def test_dead_marker_is_swg004(self) -> None:
        write(
            self.root / "Sources/Floor/Extra.swift",
            "let x = 1  // coverage: ignore: gone\n",
        )
        result = self.gate(self.runner())
        self.assertEqual([f.code for f in result.findings], ["SWG004"])

    def test_lower_min_percent_passes_the_miss(self) -> None:
        write(
            self.root / "Sources/Floor/Floor.swift",
            FLOOR_SOURCE.replace("  // coverage: ignore: a debugger-only aid", ""),
        )
        result = self.gate(self.runner(), min_percent=80.0)
        self.assertEqual((result.returncode, result.detail), (0, ""))

    def test_nothing_measured_is_swg005(self) -> None:
        excluded = Subject(self.root, (self.root / "Sources",))
        vacuous = swgate_stages.run_stages(excluded, self.opts, self.runner())
        self.assertEqual([f.code for f in vacuous.findings], ["SWG005"])
        self.assertIsNone(vacuous.percent)


class ReportPathTest(unittest.TestCase):
    """The printed report path is read only when it resolves to a file inside scratch."""

    def setUp(self) -> None:
        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.base = Path(base.name).resolve()
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()

    def report_for(self, path: Path) -> Path | None:
        return swgate_stages._report_path(f"{path}\n", self.scratch)

    def test_a_report_inside_scratch_is_read(self) -> None:
        report = self.scratch / "codecov" / "pkg.json"
        write(report, "{}")
        self.assertEqual(self.report_for(report), report)

    def test_a_symlink_inside_scratch_pointing_outside_is_refused(self) -> None:
        outside = self.base / "elsewhere.json"
        write(outside, "{}")
        link = self.scratch / "pkg.json"
        link.symlink_to(outside)
        self.assertIsNone(self.report_for(link))

    def test_a_symlink_loop_is_no_report(self) -> None:
        first, second = self.scratch / "a.json", self.scratch / "b.json"
        first.symlink_to(second)
        second.symlink_to(first)
        self.assertIsNone(self.report_for(first))

    def test_a_resolve_that_raises_is_no_report(self) -> None:
        # Python below 3.13 raises RuntimeError for a symlink loop, not OSError.
        report = self.scratch / "pkg.json"
        for error in (RuntimeError("Symlink loop"), OSError(40, "invented")):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch.object(Path, "resolve", side_effect=error),
            ):
                self.assertIsNone(self.report_for(report))


class ManifestCleanupTests(_StageCase):
    """A manifest failure on a cold scratch dir leaves nothing behind in TMPDIR."""

    def test_failed_manifest_removes_newly_created_scratch_and_base(self) -> None:
        runner = self.runner(outcomes=[("dump-package", 1, "error: module cache")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.scratch.exists())
        self.assertFalse(self.opts.scratch_base.exists())

    def test_failed_manifest_keeps_preexisting_base(self) -> None:
        self.opts.scratch_base.mkdir(mode=0o700)
        runner = self.runner(outcomes=[("dump-package", 1, "error: bad manifest")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.scratch.exists())
        self.assertTrue(self.opts.scratch_base.exists())

    def test_failed_manifest_keeps_warm_scratch_cache(self) -> None:
        self.opts.scratch_base.mkdir(mode=0o700)
        self.scratch.mkdir(mode=0o700)
        marker = self.scratch / "cached"
        write(marker, "ok")
        runner = self.runner(outcomes=[("dump-package", 1, "error: typo")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(marker.exists())

    def test_failed_build_keeps_newly_created_scratch(self) -> None:
        runner = self.runner(outcomes=[("build --build-tests", 1, "error: boom")])
        result = self.gate(runner)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.scratch.exists())


class SignProductPathSafetyTests(_StageCase):
    """_sign_products refuses unsafe executable names and escaping symlinks."""

    def _sign(self, bin_dir: Path, names: Sequence[str]) -> GateResult:
        runner = self.runner(outcomes=[("--show-bin-path", 0, f"{bin_dir}\n")])
        ctx = swgate_stages.StageContext(
            Subject(self.root, ()), self.opts, runner, self.scratch, runner
        )
        return swgate_stages._sign_products(
            ctx, names, Configured("Developer ID: Fake"), GateResult(0, "")
        )

    def test_unsafe_executable_name_is_refused_in_sign_products(self) -> None:
        bin_dir = self.scratch / "debug"
        bin_dir.mkdir(parents=True)
        result = self._sign(bin_dir, ("../escape",))
        self.assertEqual(result.returncode, 1)
        self.assertIn("unsafe executable name", result.detail)

    def test_bin_dir_symlink_pointing_outside_is_refused(self) -> None:
        bin_dir = self.scratch / "debug"
        bin_dir.mkdir(parents=True)
        outside = self.scratch.parent / "secret_bin"
        write(outside, "bin")
        (bin_dir / "tool").symlink_to(outside)
        result = self._sign(bin_dir, ("tool",))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no built product tool", result.detail)

    def test_escaping_copy_destination_is_refused(self) -> None:
        bin_dir = self.scratch / "debug"
        write(bin_dir / "tool", "bin")
        with mock.patch.object(Path, "is_relative_to", side_effect=[True, True, False]):
            result = self._sign(bin_dir, ("tool",))
        self.assertEqual(result.returncode, 1)
        self.assertIn("unsafe copy destination", result.detail)


if __name__ == "__main__":
    unittest.main()
