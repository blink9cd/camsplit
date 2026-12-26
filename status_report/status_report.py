"""A tool's health as rows and reasons, printed as text or as the one JSON object a tray reads.

A `StatusReport` holds a tool's rows and its reasons, or is marked off: an agent the user
switched off reports exit 0 with the verdict `off` and no reasons (`off_report`). A
`Reason` is "needs attention" (exit 1, something a person should act on) or "cannot
judge" (exit 2, which outranks it: a check got no answer), and a report's exit code
follows its worst reason. A reason marked `timed_out` says only that a check was slow: it
exits 75 when nothing else is wrong, and any other reason decides the code without it. `report_json` prints the report as the one JSON object a
client (the tray itself, say) reads, one line of ASCII with its keys always in the same
order, and `format_lines` as the text form, its verdict line led by the tool's name or by
the `stem` an app passes.

This is the platform-neutral half of the menu-bar kit's status module, which re-exports
every name here and adds the macOS checks. It imports only the standard library, so a
tray on any platform can build and print a report without loading a macOS-only library.

Entry point assumptions: imported only, with this folder on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from typing import Final

#: The version of the status JSON object `report_json` builds.
JSON_FORMAT: Final = 1
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
EXIT_HEALTHY, EXIT_ATTENTION, EXIT_CANNOT_JUDGE = 0, 1, 2
#: The exit code when timeouts are the only thing wrong. It is `launchd_agent.EXIT_TIMED_OUT`,
#: written again because this module must load where launchd_agent cannot; the menu-bar kit's
#: tests hold the two equal.
EXIT_TIMED_OUT: Final = 75
#: The verdict each exit code prints as. A timeout reads "cannot judge" too, so a client that
#: knows only these verdicts still reads it; the code is what tells it apart.
_VERDICTS: Final = {
    EXIT_HEALTHY: "healthy",
    EXIT_ATTENTION: NEEDS_ATTENTION,
    EXIT_CANNOT_JUDGE: CANNOT_JUDGE,
    EXIT_TIMED_OUT: CANNOT_JUDGE,
}
#: The verdict and summary of an agent the user switched off; its exit code is 0.
OFF_VERDICT: Final = "off"
OFF_SUMMARY: Final = "off (switched off)"

#: What `format_lines` prints late reasons under beside a real one. Callers read it as
#: a partial answer so slow reads stay distinct from real faults.
LATE_HEADING: Final = "Ran out of time:"

#: One row of a report: its label and its value.
Row = tuple[str, str]


@dataclass(frozen=True)
class Reason:
    """One thing wrong: its kind (`NEEDS_ATTENTION` or `CANNOT_JUDGE`) and its text.

    `timed_out` marks a `CANNOT_JUDGE` whose check only ran past its bound.
    """

    kind: str
    text: str
    timed_out: bool = False

    def prefixed(self, prefix: str) -> Reason:
        """This reason with `prefix` before its text, its kind and timeout mark kept."""
        return dataclasses.replace(self, text=prefix + self.text)

    def __post_init__(self) -> None:
        """Refuse any kind the JSON does not name, and a timeout called a fault."""
        if self.kind not in (NEEDS_ATTENTION, CANNOT_JUDGE):
            raise ValueError(f"reason kind must be one of two, not {self.kind!r}")
        if self.timed_out and self.kind != CANNOT_JUDGE:
            raise ValueError("a timeout cannot judge; it is never a fault")


@dataclass(frozen=True)
class StatusReport:
    """What a tool's status shows: whose it is, the rows, the reasons, and whether off.

    `off` marks an agent the user switched off on purpose: it exits 0 with the verdict
    `off`, and carries no reasons, since nothing is wrong with a choice.
    """

    tool: str
    rows: tuple[Row, ...]
    reasons: tuple[Reason, ...]
    off: bool = False

    def __post_init__(self) -> None:
        """Refuse an off report with reasons: its exit code would contradict its verdict."""
        if self.off and self.reasons:
            raise ValueError("an off report carries no reasons")

    @property
    def exit_code(self) -> int:
        """2 when any reason cannot judge, else 1 when any needs attention, else 0.

        Timeouts are left out of that, and give 75 when they are the only reasons.
        """
        kinds = {reason.kind for reason in self.reasons if not reason.timed_out}
        if self.reasons and not kinds:
            return EXIT_TIMED_OUT
        if CANNOT_JUDGE in kinds:
            return EXIT_CANNOT_JUDGE
        return EXIT_ATTENTION if kinds else EXIT_HEALTHY

    @property
    def verdict(self) -> str:
        """``off`` for a switched-off agent, else the verdict its exit code names."""
        return OFF_VERDICT if self.off else _VERDICTS[self.exit_code]


def off_report(tool: str, rows: tuple[Row, ...] = ()) -> StatusReport:
    """The report of an agent the user switched off: exit 0, verdict ``off``."""
    return StatusReport(tool, rows, (), off=True)


def _summary(report: StatusReport) -> str:
    """`OFF_SUMMARY` when off, else the first reason that decided the exit code.

    Not simply the first reason: a slow read listed before a crash would sum the crash up
    as slowness. A report with no reasons is summed up by its verdict.
    """
    if report.off:
        return OFF_SUMMARY
    late = report.exit_code == EXIT_TIMED_OUT
    kind = NEEDS_ATTENTION if report.exit_code == EXIT_ATTENTION else CANNOT_JUDGE
    decided = (r.text for r in report.reasons if (r.kind, r.timed_out) == (kind, late))
    return next(decided, report.verdict)


def report_json(report: StatusReport) -> str:
    """`report` as one line of ASCII JSON; its summary is `_summary`'s.

    An off report's summary is `OFF_SUMMARY`. ASCII escapes keep any text's line breaks
    and non-ASCII letters inside the one line.
    """
    reasons = [{"kind": reason.kind, "text": reason.text} for reason in report.reasons]
    made = {
        "format": JSON_FORMAT,
        "tool": report.tool,
        "exit_code": report.exit_code,
        "verdict": report.verdict,
        "summary": _summary(report),
        "rows": [[label, value] for label, value in report.rows],
        "reasons": reasons,
    }
    return json.dumps(made, ensure_ascii=True)


def _escape_cell(text: str) -> str:
    """Escape pipes and collapse line breaks so a Markdown table row stays intact."""
    return (
        text.replace("|", "\\|")
        .replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _one_line(text: str) -> str:
    """`text` with each run of whitespace, line breaks included, as one space."""
    return " ".join(text.split())


def _reason_lines(report: StatusReport) -> list[str]:
    """One line per reason, with late ones after the real ones under `LATE_HEADING`.

    Late reasons that are the only ones stay under the verdict, since the exit code already
    says it. Every text is kept to one line: callers read this form line by line, so a
    line break inside a text could read as a heading that hides the reasons after it.
    """
    if report.exit_code == EXIT_TIMED_OUT:
        real, late = list(report.reasons), []
    else:
        real = [reason for reason in report.reasons if not reason.timed_out]
        late = [reason for reason in report.reasons if reason.timed_out]
    lines = [f"- {reason.kind}: {_one_line(reason.text)}" for reason in real]
    if late:
        lines.append(LATE_HEADING)
        lines += [f"- {_one_line(reason.text)}" for reason in late]
    return lines


def format_lines(report: StatusReport, *, stem: str | None = None) -> list[str]:
    """What the text form prints: the verdict, the reasons (`_reason_lines`), then the rows.

    The verdict line starts with `stem`, or with the report's tool name when no stem is
    given; an app whose command line is not its tool name passes the words it prints.
    """
    code = report.exit_code
    verdict = OFF_SUMMARY if report.off else _VERDICTS[code]
    lines = [f"{report.tool if stem is None else stem}: {verdict} (exit {code})"]
    lines += _reason_lines(report)
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [
        f"| {_escape_cell(label)} | {_escape_cell(value)} |"
        for label, value in report.rows
    ]
    return lines
