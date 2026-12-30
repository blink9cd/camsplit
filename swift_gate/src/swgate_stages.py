"""The ordered stage pipeline for one package: manifest, markers, build, test, coverage, sign.

Private to ``swift_gate``. The ORDER is the design, and :data:`STAGES` is where it is
written down: each stage is one named function taking the shared :class:`StageContext`
and the run's :class:`Progress`, returning a terminal :class:`~swgate_model.GateResult`
to stop the pipeline or None to go on. The coverage verdict always follows them, and the
opt-in sign stage (:data:`FINISH`) takes that verdict and returns the package's result:
it signs only a package that passed, and only when ``--sign`` put a setting on the
options.

A stage that cannot even ask its question raises (``ParseError``,
:class:`SwiftLaunchError` for a ``swift`` that cannot be launched, :class:`ScratchError`
for a scratch dir that cannot be created, secured or cleared, or any other ``OSError`` as itself:
exit 2 at the caller); a stage that got an answer it did not like either returns a
terminal result (a failed build or test run) or records a finding and lets the pipeline
continue, so one run reports a manifest finding and the coverage shortfall together.

Entry point assumptions
-----------------------
Runs no subprocess itself: every command goes through an injected
:class:`~swgate_model.RunFn` carried on :class:`StageContext`, ``swift`` through one and
``codesign`` through the other. Reads the package's sources, reads and deletes coverage
reports under the scratch dir, which is never inside the package, and signs only copies
of the built products, made in a temp dir of their own.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "atomic_write"))

import atomic_write  # noqa: E402 - import follows the sys.path bootstrap above

from swgate_coverage import measure, parse_export  # noqa: E402 - same
from swgate_manifest import (  # noqa: E402 - same
    check_manifest,
    is_safe_executable_name,
    parse_dump_package,
)
from swgate_markers import Marker, apply_markers, scan_markers  # noqa: E402 - same
from swgate_model import (  # noqa: E402 - same
    Configured,
    Finding,
    GateOptions,
    GateResult,
    NotConfigured,
    ParseError,
    RunFn,
    Subject,
    os_reason,
)

# Re-exported: the scratch rules live in their own module, and every caller and suite
# reaches them through this one.
from swgate_prune import prune_dead_scratch as prune_dead_scratch  # noqa: E402 - same
from swgate_scratch import ScratchError as ScratchError  # noqa: E402 - same
from swgate_scratch import canonical_base as canonical_base  # noqa: E402 - same
from swgate_scratch import (  # noqa: E402 - same
    cleanup_unused_scratch as cleanup_unused_scratch,
)
from swgate_scratch import clear_stale_reports as _clear_stale_reports  # noqa: E402 - same
from swgate_scratch import copy_regular_nofollow as _copy_regular_nofollow  # noqa: E402 - same
from swgate_scratch import default_scratch_base as default_scratch_base  # noqa: E402 - same
from swgate_scratch import make_base_private as make_base_private  # noqa: E402 - same
from swgate_scratch import prepare_scratch as prepare_scratch  # noqa: E402 - same
from swgate_scratch import scratch_and_key as scratch_and_key  # noqa: E402 - same
from swgate_scratch import scratch_for as scratch_for  # noqa: E402 - same
from swgate_scratch import secure_given_base as secure_given_base  # noqa: E402 - same
from swgate_signing import (  # noqa: E402 - same
    home_or_default,
    redact,
    render_identity,
    render_path,
)
from swgate_subject import MANIFEST, package_sources  # noqa: E402 - same

_WARN_FLAGS = ("-Xswiftc", "-warnings-as-errors")
_MAX_EXPORT_BYTES = 128 * 1024 * 1024
# LLVM's profile counters are plain, non-atomic increments, and swift-testing runs a
# package's tests in parallel in one process unless told otherwise (SwiftPM's own
# "default: --no-parallel" is XCTest's). Two tests bumping one function's entry counter
# at once can lose an increment, and a region counted by subtracting from it (a
# ternary's last arm) then reads 0: a miss the tests did cover. Serial runs count
# exactly. Measured: 8 parallel tests of a million calls each recorded 3.9M to 4.7M
# entries; serially, 8,000,000 every run.
_SERIAL_FLAG = "--no-parallel"
# By absolute path: the system codesign, never whichever one is first on PATH. swift
# stays a PATH lookup (or --swift), since its toolchain is the user's choice.
_CODESIGN = "/usr/bin/codesign"
_SIGN_STAGE = "sign"


class SwiftLaunchError(Exception):
    """``swift`` itself could not be launched; carries the OS error behind it.

    Raised only around the launch in :meth:`StageContext.swift`, so "could not run swift"
    is said of the launch and nothing else: any other ``OSError`` a stage meets (the sign
    stage's temp dir or copy, the coverage report's read) reaches the caller as itself.
    Not an ``OSError``, so the caller's catch-all for those can never take it.
    """

    def __init__(self, error: OSError) -> None:
        """Record the OS error the launch raised."""
        super().__init__(type(error).__name__)
        self.error = error


class StageTimeout(Exception):
    """A stage's command outlived its per-call bound; carries the stage's name."""

    def __init__(self, stage: str) -> None:
        """Record which stage timed out."""
        super().__init__(stage)
        self.stage = stage


@dataclass(frozen=True)
class StageContext:
    """What every stage needs: the package, the options, the seams, and its scratch dir."""

    subject: Subject
    opts: GateOptions
    run: RunFn
    scratch: Path
    codesign_run: RunFn

    def swift(self, stage: str, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``swift <args>`` in the package, naming *stage* if it times out.

        An ``OSError`` from the launch (missing, not executable) is a
        :class:`SwiftLaunchError`.
        """
        try:
            return self.run(
                [self.opts.swift, *args],
                cwd=self.subject.root,
                timeout=self.opts.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise StageTimeout(stage) from exc
        except OSError as exc:
            raise SwiftLaunchError(exc) from exc

    def codesign(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``codesign <args>`` in *cwd*, naming the sign stage if it times out."""
        try:
            return self.codesign_run(
                [_CODESIGN, *args], cwd=cwd, timeout=self.opts.timeout
            )
        except subprocess.TimeoutExpired as exc:
            raise StageTimeout(_SIGN_STAGE) from exc


@dataclass
class Progress:
    """What the stages accumulate: findings, markers, the report path, the executables."""

    findings: list[Finding] = field(default_factory=list)
    markers: tuple[Marker, ...] = ()
    report: Path | None = None
    executables: tuple[str, ...] = ()


def _output(completed: subprocess.CompletedProcess[str]) -> str:
    """A command's combined output, stripped, for a failure detail."""
    return (completed.stdout + completed.stderr).strip()


def manifest_stage(ctx: StageContext, progress: Progress) -> GateResult | None:
    """Dump the manifest and check the floor (SWG001) and the language mode (SWG002)."""
    done = ctx.swift(
        "manifest", "package", "--scratch-path", str(ctx.scratch), "dump-package"
    )
    if done.returncode != 0:
        return GateResult(1, f"swift package dump-package failed:\n{_output(done)}")
    facts = parse_dump_package(done.stdout)
    progress.executables = facts.executables
    progress.findings.extend(check_manifest(facts, ctx.opts.macos_floor, MANIFEST))
    return None


def marker_stage(ctx: StageContext, progress: Progress) -> GateResult | None:
    """Scan the package's own sources for markers; SWG003 for a reasonless one."""
    sources = package_sources(ctx.subject.root, ctx.subject.excludes)
    progress.markers, findings = scan_markers(sources, ctx.subject.root)
    progress.findings.extend(findings)
    return None


def build_stage(ctx: StageContext, progress: Progress) -> GateResult | None:
    """Build the package and its tests, instrumented, with warnings as errors."""
    done = ctx.swift(
        "build",
        "build",
        "--build-tests",
        "--enable-code-coverage",
        "--scratch-path",
        str(ctx.scratch),
        *_WARN_FLAGS,
    )
    if done.returncode == 0:
        return None
    return GateResult(
        1,
        f"swift build failed (-warnings-as-errors):\n{_output(done)}",
        tuple(progress.findings),
    )


def _report_path(stdout: str, scratch: Path) -> Path | None:
    """The last line of *stdout* that is an absolute ``.json`` path, if inside *scratch*.

    SwiftPM can print other lines around the path: one that found the package's lock held
    by another SwiftPM process says "Another instance of SwiftPM is already running ...,
    waiting until that process has finished execution...", waits, and then answers. Such a
    line is skipped rather than read as the path; with no path line at all the caller
    reports no coverage report and shows the whole output, the waiting line included.

    The path is output, not a promise, so the last path line is accepted only when it
    resolves (symlinks and ``..`` followed) to an existing file inside the run's own
    *scratch* dir, where the test run writes the report; a path anywhere else is None, so
    no file outside the scratch dir is ever read as the report. So is one that does not
    resolve: a missing file, or a symlink loop, which Python below 3.13 raises as
    RuntimeError and later versions as OSError (a non-strict resolve would instead answer
    the loop's own path, inside scratch).
    """
    for line in reversed(stdout.splitlines()):
        candidate = Path(line.strip())
        if candidate.is_absolute() and candidate.suffix == ".json":
            try:
                resolved = candidate.resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                return None
            return resolved if resolved.is_relative_to(scratch.resolve()) else None
    return None


def swift_test_stage(ctx: StageContext, progress: Progress) -> GateResult | None:
    """Run the tests on the built products, then ask SwiftPM where the report went.

    Every earlier report under the scratch dir is deleted first, so a run whose tests
    write no fresh report can never be measured against a stale one. The tests run
    serially (:data:`_SERIAL_FLAG`), because the counts they record are the verdict.
    """
    _clear_stale_reports(ctx.scratch)
    done = ctx.swift(
        "test",
        "test",
        "--skip-build",
        "--enable-code-coverage",
        _SERIAL_FLAG,
        "--scratch-path",
        str(ctx.scratch),
    )
    if done.returncode != 0:
        return GateResult(
            1,
            f"swift test failed (rc {done.returncode}):\n{_output(done)}",
            tuple(progress.findings),
        )
    where = ctx.swift(
        "test",
        "test",
        "--show-codecov-path",
        "--scratch-path",
        str(ctx.scratch),
    )
    report = _report_path(where.stdout, ctx.scratch) if where.returncode == 0 else None
    if report is None or not report.is_file():
        return GateResult(
            1,
            f"swift test produced no coverage report:\n{_output(where)}",
            tuple(progress.findings),
        )
    progress.report = report
    return None


def coverage_stage(ctx: StageContext, progress: Progress) -> GateResult:
    """Measure region coverage after markers; SWG004 dead markers, SWG005 vacuous."""
    assert progress.report is not None  # swift_test_stage returns terminally otherwise
    try:
        raw = atomic_write.read_bytes_nofollow(
            progress.report, max_bytes=_MAX_EXPORT_BYTES
        ).data
        text = raw.decode("utf-8")
    except (atomic_write.ReadRefused, UnicodeDecodeError) as exc:
        raise ParseError(f"coverage export could not be read: {exc}") from exc
    functions = parse_export(text, ctx.subject.root, ctx.subject.excludes)
    excluded, dead = apply_markers(progress.markers, functions, ctx.subject.root)
    progress.findings.extend(dead)
    measured = measure(functions, excluded, ctx.subject.root)
    detail = ""
    if measured.percent is None:
        progress.findings.append(
            Finding(
                "SWG005",
                "Sources",
                0,
                "no code region measured: the result verifies nothing",
            )
        )
    elif not (measured.percent >= ctx.opts.min_percent):
        detail = f"region coverage {measured.percent:.2f}% < {ctx.opts.min_percent:g}%"
    findings = tuple(progress.findings)
    failed = bool(detail or findings)
    return GateResult(int(failed), detail, findings, measured.percent, measured.misses)


def _noted(verdict: GateResult, line: str, returncode: int | None = None) -> GateResult:
    """*verdict* with *line* appended to its detail, and its exit code replaced if given."""
    detail = f"{verdict.detail}\n{line}" if verdict.detail else line
    code = verdict.returncode if returncode is None else returncode
    return dataclasses.replace(verdict, detail=detail, returncode=code)


def sign_stage(
    ctx: StageContext, progress: Progress, verdict: GateResult
) -> GateResult:
    """Sign and verify a copy of each executable product, when ``--sign`` asked for it.

    Off (no setting on the options): the verdict unchanged. A failed verdict is not
    signed, a missing setting is reported and passes, and a package with no
    executable product has nothing to sign.
    """
    setting = ctx.opts.signing
    if setting is None:
        return verdict
    if verdict.returncode != 0:
        return _noted(verdict, "signing: skipped, the gate already failed")
    if isinstance(setting, NotConfigured):
        shown = render_path(setting.path, home_or_default(ctx.opts.home))
        return _noted(verdict, f"signing: not configured ({shown} absent)")
    if not progress.executables:
        return _noted(verdict, "signing: nothing to sign")
    return _sign_products(ctx, progress.executables, setting, verdict)


def _bin_path(ctx: StageContext) -> Path | None:
    """Where SwiftPM put the built products, if inside scratch; None otherwise."""
    where = ctx.swift(
        _SIGN_STAGE, "build", "--show-bin-path", "--scratch-path", str(ctx.scratch)
    )
    lines = where.stdout.strip().splitlines()
    if where.returncode != 0 or not lines:
        return None
    try:
        resolved = Path(lines[-1].strip()).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved if resolved.is_relative_to(ctx.scratch.resolve()) else None


def _sign_products(
    ctx: StageContext,
    executables: Sequence[str],
    setting: Configured,
    verdict: GateResult,
) -> GateResult:
    """Copy each built executable to a temp dir, then sign and verify the copy."""
    bin_dir = _bin_path(ctx)
    if bin_dir is None:
        return _noted(verdict, "signing: swift build --show-bin-path failed", 1)
    bin_root = bin_dir.resolve()
    shown = render_identity(setting.identity)
    with tempfile.TemporaryDirectory(prefix="swift_gate_sign_") as tmp:
        tmp_root = Path(tmp).resolve()
        for name in executables:
            if not is_safe_executable_name(name):
                return _noted(verdict, f"signing: unsafe executable name {name!r}", 1)
            built = bin_dir / name
            if (
                built.is_symlink()
                or not built.is_file()
                or not built.resolve().is_relative_to(bin_root)
            ):
                return _noted(
                    verdict, f"signing: no built product {name} in the bin path", 1
                )
            dest = Path(tmp) / name
            if not dest.resolve().is_relative_to(tmp_root):
                return _noted(
                    verdict, f"signing: unsafe copy destination for {name!r}", 1
                )
            copy = _copy_regular_nofollow(built, dest)
            failure = _sign_one(ctx, copy, setting.identity)
            if failure is not None:
                return _noted(verdict, failure[1], failure[0])
    return _noted(
        verdict, f"signing: signed and verified {', '.join(executables)} with {shown}"
    )


def _sign_one(ctx: StageContext, copy: Path, identity: str) -> tuple[int, str] | None:
    """Sign then verify *copy*; the exit code and redacted detail of a failure, or None."""
    steps = (
        ("sign", ("--force", "--sign", identity, "--timestamp=none", str(copy))),
        ("verify", ("--verify", "--strict", "--verbose=2", str(copy))),
    )
    for step, args in steps:
        try:
            done = ctx.codesign(copy.parent, *args)
        except OSError as exc:
            # The exception's own text names codesign's path, which may sit under the home.
            return 2, f"ERROR: could not run codesign: {os_reason(exc)}"
        if done.returncode != 0:
            output = redact(
                _output(done), identity, home=home_or_default(ctx.opts.home)
            )
            return 1, (
                f"signing: codesign {step} failed for {copy.name} "
                f"(rc {done.returncode}):\n{output}"
            )
    return None


Stage = Callable[[StageContext, Progress], "GateResult | None"]

# The pipeline, in order: each may stop the run with a terminal result. The verdict stage
# always follows them, and the finishing stage takes that verdict and returns the result.
STAGES: Sequence[Stage] = (
    manifest_stage,
    marker_stage,
    build_stage,
    swift_test_stage,
)
VERDICT: Callable[[StageContext, Progress], GateResult] = coverage_stage
FINISH: Callable[[StageContext, Progress, GateResult], GateResult] = sign_stage


def run_stages(
    subject: Subject,
    opts: GateOptions,
    run: RunFn,
    *,
    codesign: RunFn | None = None,
) -> GateResult:
    """Gate one package through :data:`STAGES`; a timeout is exit 1 naming the stage.

    *codesign* is the seam ``codesign`` runs through; when omitted, *run* serves both,
    since the two seams share one shape. The CLI passes its own. The scratch dir is made
    first, so a scratch failure raises :class:`ScratchError` before any stage runs.
    """
    scratch, package_key = scratch_and_key(subject.root, opts.scratch_base)
    base_existed = opts.scratch_base.exists()
    scratch_existed = scratch.exists()
    prepare_scratch(
        scratch,
        opts.scratch_base,
        given=opts.scratch_base_given,
        package_key=package_key,
    )
    # Throwaway worktrees leave build folders behind; drop those whose package is gone.
    prune_dead_scratch(opts.scratch_base, keep=scratch.name)
    ctx = StageContext(
        subject,
        opts,
        run,
        scratch,
        codesign if codesign is not None else run,
    )
    progress = Progress()
    manifest_ok = False
    try:
        for stage in STAGES:
            result = stage(ctx, progress)
            if result is not None:
                return result
            if stage is manifest_stage:
                manifest_ok = True
        return FINISH(ctx, progress, VERDICT(ctx, progress))
    except StageTimeout as exc:
        return GateResult(
            1,
            f"{exc.stage} stage timed out after {opts.timeout:g}s",
            tuple(progress.findings),
        )
    finally:
        if not manifest_ok and not scratch_existed:
            cleanup_unused_scratch(
                scratch, opts.scratch_base, remove_base=not base_existed
            )
