"""A tray's health as rows and reasons, as text or as JSON, and the checks that build them.

A `StatusReport` holds a tool's rows and its reasons, or is marked off: an agent the user
switched off reports exit 0 with the verdict `off` and no reasons (`off_report`). A
`Reason` is "needs attention" (exit 1, something a person should act on) or "cannot
judge" (exit 2, which outranks it: a check got no answer), and a report's exit code
follows its worst reason. `report_json` prints the report as the one JSON object a
client (the tray itself, say) reads, one line of ASCII with its keys always in the same
order, and `format_lines` as the text form, its verdict line led by the tool's name or by
the `stem` an app passes. Those report types and printers live in the platform-neutral
`status_report` library and are re-exported here, so a caller reaches them as before.

The checks are small and each returns its rows and reasons, so an app composes them with
its own: `check_switch` (the agent's switch in launchd's override record; an agent
switched off is the off report, ahead of every other check), `check_agent` (the agent's
state, its process, and its launch constraint), and `check_app` (the installed bundle and
its strict signature, which must also meet the designated requirement an app recorded at
install when it passes one, so an app re-signed by another identity reads
`SIGNER_MISMATCH`). A loaded agent's process is read from `launchctl print` through
`launchd_agent.print_fields`. A running app is healthy, and so is one not running whose
last exit was 0 or that has not exited yet: Quit exits 0 and keeps the app closed until
the next login. One whose last exit code was not 0, or that a signal ended (a crash),
needs attention. A launchctl or codesign call that ran past its bound cannot judge and is
never a fault: a busy machine answers late. Its reason is marked `timed_out`, so a report with
nothing else wrong exits 75 (`EXIT_TIMED_OUT`), and a real problem keeps its own code. An
app passes `check_switch`'s reasons on to `check_agent`, so an absent agent whose switch was
not read in time is a timeout too, not a fault: it may be switched off. The
print's text is an undocumented format, so a print these fields cannot be read from shows
"unknown" and adds no reason: the agent's loaded state, read from launchctl's exit code, is
the documented signal. The launch constraint is shown as a row and never a reason: install
already warned about a cdhash one.

Entry point assumptions: imported by the kit's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`, as `menubar_kit.py` arranges. Standard
library plus `status_report`, `launchd_agent`, and signed_app's `Host` and `app_bundle`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import app_bundle
import app_location
import launchd_agent
import mk_libs
from app_host import Host

# Callers that put menubar_kit/src on sys.path directly (without importing menubar_kit.py)
# still need status_report reachable before the re-exports below run.
mk_libs.install(Path(__file__).resolve(), ("status_report",))

# The report types live in the platform-neutral status_report, so a tray on another
# platform builds the same report without these macOS imports. Each is re-exported here
# (the redundant alias marks it as such) so every caller of mk_status keeps its names.
from status_report import (  # noqa: E402 - on sys.path once mk_libs.install runs above
    CANNOT_JUDGE as CANNOT_JUDGE,
    EXIT_ATTENTION as EXIT_ATTENTION,
    EXIT_CANNOT_JUDGE as EXIT_CANNOT_JUDGE,
    EXIT_HEALTHY as EXIT_HEALTHY,
    EXIT_TIMED_OUT as EXIT_TIMED_OUT,
    JSON_FORMAT as JSON_FORMAT,
    NEEDS_ATTENTION as NEEDS_ATTENTION,
    OFF_SUMMARY as OFF_SUMMARY,
    OFF_VERDICT as OFF_VERDICT,
    Reason as Reason,
    Row as Row,
    StatusReport as StatusReport,
    format_lines as format_lines,
    off_report as off_report,
    report_json as report_json,
)

#: The bound on one launchctl call here, shorter than launchd_agent's own. A caller stops a
#: whole status at 90 s, and one stopped prints nothing, so a real problem that a later check
#: would have found is lost: the most calls a tray makes (its switch, two agents, and
#: codesign) end within 75 s together, even when every one hangs.
CALL_TIMEOUT_S: Final = 15.0
#: The bound on one codesign --verify of the installed app, which reads the whole bundle and
#: so is slow on a busy machine: the rest of those 75 s.
VERIFY_TIMEOUT_S: Final = 30.0
#: launchctl print's state for a running process; any other is shown as printed.
RUNNING: Final = "running"
#: The process row when the print has no state field.
PROCESS_UNKNOWN: Final = "unknown"
#: The row of a switch that cannot be read.
SWITCH_UNREADABLE_ROW: Final = ("switch", "unreadable")
#: Why a check has no answer when launchctl ran past its bound.
LATE: Final = "launchctl did not answer in time"
#: The app row of a valid signature by another signer than the requirement names.
SIGNER_MISMATCH: Final = "signer does not match"


def _launchctl(host: Host) -> launchd_agent.Launchctl:
    """`host`'s launchctl, each call bounded at `CALL_TIMEOUT_S` or its own shorter limit."""
    return launchd_agent.capped(host.launchctl, CALL_TIMEOUT_S)


def process_judgment(fields: launchd_agent.PrintFields) -> tuple[str, str | None]:
    """The process row's value, and the problem with it or None, from a loaded print.

    A failed exit or a signal is a problem; exit 0, no exit yet, and a print with no
    state field are not.
    """
    if fields.state is None:
        return PROCESS_UNKNOWN, None
    if fields.state == RUNNING:
        return RUNNING, None
    # Any other state is shown as launchd says it ("not running", "spawn scheduled").
    if fields.last_signal is not None:
        return fields.state, f"the app was last ended by a signal: {fields.last_signal}"
    if fields.last_exit_code:
        return fields.state, f"the app last exited {fields.last_exit_code}"
    return fields.state, None


def _not_loaded(state: launchd_agent.AgentState, switch: Sequence[Reason]) -> Reason:
    """Why an agent that is not loaded is wrong: a fault, unless its switch was read late."""
    if any(reason.timed_out for reason in switch):
        why = f"the agent is {state.value}, and it may be switched off: {LATE}"
        return Reason(CANNOT_JUDGE, why, timed_out=True)
    return Reason(NEEDS_ATTENTION, f"the agent is {state.value}, not loaded")


def check_agent(
    host: Host, label: str, *, switch: Sequence[Reason] = ()
) -> tuple[list[Row], list[Reason]]:
    """The agent's, its process's and its launch constraint's rows, and any reasons.

    Absent or a failed app needs attention; an unexpected or a late answer cannot judge.
    `switch` is the reasons `check_switch` gave for this agent. When one says the read was
    late, nobody knows whether an absent agent is broken or switched off, so its absence
    is a timeout too; without it, an absent agent always needs attention.
    """
    reading = launchd_agent.print_service(_launchctl(host), label)
    state = reading.state
    if state is launchd_agent.AgentState.UNKNOWN:
        why = LATE if reading.timed_out else "launchctl gave an unexpected answer"
        return [("agent", state.value)], [
            Reason(CANNOT_JUDGE, why, timed_out=reading.timed_out)
        ]
    if state is not launchd_agent.AgentState.LOADED:
        return [("agent", state.value)], [_not_loaded(state, switch)]
    process, problem = process_judgment(launchd_agent.print_fields(reading.stdout))
    rows = [
        ("agent", state.value),
        ("process", process),
        ("launch constraint", launchd_agent.lwcr_key(reading.stdout).value),
    ]
    reasons = [] if problem is None else [Reason(NEEDS_ATTENTION, problem)]
    return rows, reasons


def _has_executable(bundle: Path) -> bool:
    """Whether `bundle` holds any file in `Contents/MacOS`, where its executable sits."""
    macos = bundle / "Contents" / "MacOS"
    return macos.is_dir() and any(path.is_file() for path in macos.iterdir())


def _executable_missing(bundle: Path, executable: str | None) -> bool:
    """Whether `bundle` lacks the named `executable`, or with no name, any executable."""
    if executable is not None:
        return not (bundle / "Contents" / "MacOS" / executable).is_file()
    return not _has_executable(bundle)


def _signature_row(
    code: int, requirement: str | None, unpinned: str | None
) -> tuple[Row, Reason | None]:
    """The app row, and its reason or None, from codesign --verify's exit `code`.

    With a `requirement`, `REQUIREMENT_UNMET_EXIT` is a valid signature by another signer;
    without one, a good signature shows `unpinned` when the app passes it.
    """
    if requirement is not None and code == app_bundle.REQUIREMENT_UNMET_EXIT:
        problem = "the app is not signed by the signer install recorded; reinstall it"
        return ("app", SIGNER_MISMATCH), Reason(NEEDS_ATTENTION, problem)
    if code != 0:
        problem = f"the app fails codesign --verify --strict (exit {code})"
        return ("app", "signature fails"), Reason(NEEDS_ATTENTION, problem)
    if requirement is None and unpinned is not None:
        return ("app", unpinned), None
    return ("app", "signed"), None


def _check_bundle(
    host: Host,
    bundle: Path,
    executable: str | None,
    requirement: str | None,
    unpinned: str | None,
) -> tuple[list[Row], list[Reason]]:
    """The app bundle's row and reason: missing, unchecked, or verified."""
    if _executable_missing(bundle, executable):
        return [("app", "missing")], [
            Reason(NEEDS_ATTENTION, f"the app is missing: {bundle}")
        ]
    try:
        done = host.run(
            app_bundle.verify_argv(bundle, requirement),
            cwd=bundle.parent,
            timeout=VERIFY_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        # No number: a caller's host may give codesign less than this module's limit.
        late = "codesign did not finish in time"
        return [("app", "unchecked")], [Reason(CANNOT_JUDGE, late, timed_out=True)]
    except OSError as error:
        return [("app", "unchecked")], [
            Reason(CANNOT_JUDGE, f"codesign could not run: {error}")
        ]
    # codesign's own output is not shown: it names the signing certificate.
    row, reason = _signature_row(done.returncode, requirement, unpinned)
    return [row], [] if reason is None else [reason]


def check_app(
    host: Host,
    bundle: Path,
    *,
    executable: str | None = None,
    requirement: str | None = None,
    unpinned: str | None = None,
    legacy: tuple[Path, str, Sequence[Path]] | None = None,
) -> tuple[list[Row], list[Reason]]:
    """The app's row: missing, failing its strict signature, or another signer's.

    `executable` names the file `Contents/MacOS` must hold (any file will do without
    it). `requirement` is the designated requirement the app recorded at install, which
    the signature must then meet too; `unpinned` is the row for a good signature checked
    with no requirement, ``signed`` when not given. `legacy`, when given as
    ``(legacy_bundle, bundle_id, plists)``, appends an attention reason if an earlier
    copy still sits at `legacy_bundle`.
    """
    rows, reasons = _check_bundle(host, bundle, executable, requirement, unpinned)
    if legacy is not None:
        left = app_location.legacy_reason(*legacy)
        if left is not None:
            reasons.append(Reason(NEEDS_ATTENTION, left))
    return rows, reasons


def check_switch(host: Host, label: str) -> tuple[bool, list[Row], list[Reason]]:
    """Whether the agent is switched off, with the rows and reasons of reading that.

    A switch that cannot be read is taken as on, so the checks after it still run and say
    what they find. A read that failed needs attention, rather than the report becoming
    "cannot judge"; one that only timed out says nothing about the agent, so it cannot judge.
    """
    try:
        return launchd_agent.is_disabled(_launchctl(host), label), [], []
    except launchd_agent.LaunchdTimeout:
        why = f"the agent's switch was not read: {LATE}"
        reason = Reason(CANNOT_JUDGE, why, timed_out=True)
    except launchd_agent.LaunchdError:
        reason = Reason(
            NEEDS_ATTENTION, "whether the agent is switched off cannot be read"
        )
    return False, [SWITCH_UNREADABLE_ROW], [reason]
