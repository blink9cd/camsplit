#!/usr/bin/env python3
"""`status_report`: a tool's health as rows and reasons, as text and as JSON.

The golden strings were captured from `mk_status.report_json` and `format_lines`
before these names moved here, so a change to the wire form a tray client reads
fails here. Pure data and formatting: nothing touches the host.

Entry point assumptions: standalone, or discovered by the folder's gate. The insert
below reaches the subject beside this file, never the working directory.
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import status_report  # noqa: E402 - import follows the sys.path bootstrap above

#: Two reasons, one of each kind, invented.
ATTENTION = status_report.Reason(
    status_report.NEEDS_ATTENTION, "the sample needs a look"
)
UNJUDGED = status_report.Reason(
    status_report.CANNOT_JUDGE, "the sample could not be read"
)
#: A check that only ran out of time, invented.
LATE = status_report.Reason(
    status_report.CANNOT_JUDGE, "the sample did not answer in time", timed_out=True
)
#: The key order of the JSON object, which a client may rely on.
KEYS = ["format", "tool", "exit_code", "verdict", "summary", "rows", "reasons"]
#: The macOS-only modules `mk_status` imports, which this module must never need.
MACOS_ONLY = ("app_bundle", "app_location", "launchd_agent", "app_host")

#: A report with both reason kinds, a line break and a non-ASCII letter, and the JSON
#: `mk_status.report_json` printed for it before the move, but for the summary, which now
#: names the reason that decided the exit code.
GOLDEN_REPORT = status_report.StatusReport(
    "demo",
    (("agent", "loaded"), ("app", "signed \u00e9")),
    (
        status_report.Reason(status_report.NEEDS_ATTENTION, "line one\nline two"),
        status_report.Reason(status_report.CANNOT_JUDGE, "no answer"),
    ),
)
GOLDEN_JSON = (
    '{"format": 1, "tool": "demo", "exit_code": 2, "verdict": "cannot judge", '
    '"summary": "no answer", "rows": [["agent", "loaded"], '
    '["app", "signed \\u00e9"]], "reasons": [{"kind": "needs attention", '
    '"text": "line one\\nline two"}, {"kind": "cannot judge", "text": "no answer"}]}'
)
GOLDEN_OFF_JSON = (
    '{"format": 1, "tool": "demo", "exit_code": 0, "verdict": "off", '
    '"summary": "off (switched off)", "rows": [["switch", "off"]], "reasons": []}'
)
GOLDEN_HEALTHY_JSON = (
    '{"format": 1, "tool": "demo", "exit_code": 0, "verdict": "healthy", '
    '"summary": "healthy", "rows": [], "reasons": []}'
)
GOLDEN_LINES = [
    "demo: cannot judge (exit 2)",
    "- needs attention: line one line two",
    "- cannot judge: no answer",
    "",
    "| Item | State |",
    "| --- | --- |",
    "| agent | loaded |",
    "| app | signed \u00e9 |",
]


def _report(*reasons: status_report.Reason) -> status_report.StatusReport:
    """A report of the invented tool holding `reasons`."""
    return status_report.StatusReport("sampletool", (("agent", "loaded"),), reasons)


class PlatformNeutralTest(unittest.TestCase):
    """The module loads where no macOS-only library can."""

    def test_it_imports_with_the_macos_modules_blocked(self) -> None:
        # None in sys.modules makes any import of that name raise ImportError.
        blocked = dict.fromkeys(MACOS_ONLY)
        with mock.patch.dict(sys.modules, blocked):
            sys.modules.pop("status_report")
            fresh = importlib.import_module("status_report")
            self.assertEqual(fresh.report_json(GOLDEN_REPORT), GOLDEN_JSON)


class GoldenTest(unittest.TestCase):
    """The output equals what `mk_status` printed before the move."""

    def test_report_json_matches_the_golden_string(self) -> None:
        self.assertEqual(status_report.report_json(GOLDEN_REPORT), GOLDEN_JSON)

    def test_an_off_report_matches_the_golden_string(self) -> None:
        report = status_report.off_report("demo", (("switch", "off"),))
        self.assertEqual(status_report.report_json(report), GOLDEN_OFF_JSON)

    def test_a_healthy_report_matches_the_golden_string(self) -> None:
        report = status_report.StatusReport("demo", (), ())
        self.assertEqual(status_report.report_json(report), GOLDEN_HEALTHY_JSON)

    def test_format_lines_matches_the_golden_lines(self) -> None:
        self.assertEqual(status_report.format_lines(GOLDEN_REPORT), GOLDEN_LINES)


class ReasonTest(unittest.TestCase):
    """A reason is one of two kinds."""

    def test_both_kinds_are_accepted(self) -> None:
        self.assertEqual(ATTENTION.kind, "needs attention")
        self.assertEqual(UNJUDGED.kind, "cannot judge")

    def test_a_timeout_is_never_a_fault(self) -> None:
        with self.assertRaises(ValueError):
            status_report.Reason(status_report.NEEDS_ATTENTION, "text", timed_out=True)

    def test_any_other_kind_raises(self) -> None:
        with self.assertRaises(ValueError):
            status_report.Reason("broken", "text")


class ExitCodeTest(unittest.TestCase):
    """The exit code follows the worst reason."""

    def test_each_reason_mix(self) -> None:
        cases = [
            ((), 0),
            ((ATTENTION,), 1),
            ((ATTENTION, ATTENTION), 1),
            ((UNJUDGED,), 2),
            ((ATTENTION, UNJUDGED), 2),
            ((UNJUDGED, ATTENTION), 2),
            ((LATE,), 75),
            ((LATE, LATE), 75),
            # Anything else wrong decides the code as if the timeout were not there.
            ((LATE, ATTENTION), 1),
            ((ATTENTION, LATE), 1),
            ((LATE, UNJUDGED), 2),
            ((ATTENTION, LATE, UNJUDGED), 2),
        ]
        for reasons, code in cases:
            with self.subTest(reasons=reasons):
                self.assertEqual(_report(*reasons).exit_code, code)

    def test_an_off_report_with_reasons_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            status_report.StatusReport("sampletool", (), (ATTENTION,), off=True)

    def test_the_verdict_names_the_code_or_off(self) -> None:
        self.assertEqual(_report().verdict, "healthy")
        self.assertEqual(_report(ATTENTION).verdict, "needs attention")
        self.assertEqual(_report(UNJUDGED).verdict, "cannot judge")
        self.assertEqual(_report(LATE).verdict, "cannot judge")
        self.assertEqual(status_report.off_report("sampletool").verdict, "off")


class ReportJsonTest(unittest.TestCase):
    """`report_json`: the report as one line of ASCII JSON."""

    def test_the_keys_keep_their_order(self) -> None:
        made = json.loads(status_report.report_json(_report(ATTENTION)))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(made["summary"], ATTENTION.text)

    def test_the_summary_is_a_reason_that_decided_the_exit_code(self) -> None:
        # A late read says only "slow"; beside a crashed app it must not be the headline.
        cases = (
            ((LATE, ATTENTION), 1, ATTENTION),
            ((LATE, ATTENTION, UNJUDGED), 2, UNJUDGED),
            ((ATTENTION, LATE), 1, ATTENTION),
            ((LATE, UNJUDGED), 2, UNJUDGED),
            ((LATE,), 75, LATE),
        )
        for reasons, code, decided in cases:
            with self.subTest(reasons=[reason.text for reason in reasons]):
                made = json.loads(status_report.report_json(_report(*reasons)))
                self.assertEqual(
                    (made["exit_code"], made["summary"]), (code, decided.text)
                )

    def test_a_timeout_shows_in_the_exit_code_and_adds_no_key(self) -> None:
        made = json.loads(status_report.report_json(_report(LATE)))
        self.assertEqual((made["exit_code"], made["verdict"]), (75, "cannot judge"))
        self.assertEqual(made["reasons"], [{"kind": LATE.kind, "text": LATE.text}])

    def test_one_ascii_line_for_non_ascii_text(self) -> None:
        text = "caf\u00e9 r\u00e9sum\u00e9\nsecond line \U0001f600"
        report = status_report.StatusReport("sampletool", (("note", text),), ())
        made = status_report.report_json(report)
        self.assertNotIn("\n", made)
        self.assertTrue(made.isascii())
        self.assertEqual(json.loads(made)["rows"], [["note", text]])


class PrefixedTest(unittest.TestCase):
    """`Reason.prefixed`: a caller's words in front, everything else kept."""

    def test_the_kind_and_the_timeout_mark_survive(self) -> None:
        for reason in (ATTENTION, UNJUDGED, LATE):
            with self.subTest(reason=reason.text):
                made = reason.prefixed("page: ")
                self.assertEqual(made.text, f"page: {reason.text}")
                self.assertEqual(
                    (made.kind, made.timed_out), (reason.kind, reason.timed_out)
                )


class FormatLinesTest(unittest.TestCase):
    """The text form: the verdict, each reason, then the rows."""

    def test_an_off_report_says_off(self) -> None:
        report = status_report.off_report("sampletool", (("agent", "switched off"),))
        lines = status_report.format_lines(report)
        self.assertEqual(lines[0], "sampletool: off (switched off) (exit 0)")
        self.assertIn("| agent | switched off |", lines)

    def test_a_stem_replaces_the_tool_name_in_the_verdict_line_only(self) -> None:
        lines = status_report.format_lines(_report(ATTENTION), stem="example tray")
        self.assertEqual(lines[0], "example tray: needs attention (exit 1)")
        self.assertEqual(lines[1:], status_report.format_lines(_report(ATTENTION))[1:])

    def test_a_late_reason_beside_a_real_one_stands_apart(self) -> None:
        # A reader that compares reasons keeps what it knew when it sees the heading, and
        # must not take the slow read for a new problem.
        for reasons in ((LATE, ATTENTION), (ATTENTION, LATE)):
            with self.subTest(first=reasons[0].text):
                self.assertEqual(
                    status_report.format_lines(_report(*reasons))[:5],
                    [
                        "sampletool: needs attention (exit 1)",
                        f"- needs attention: {ATTENTION.text}",
                        "Ran out of time:",
                        f"- {LATE.text}",
                        "",
                    ],
                )

    def test_a_late_reason_stays_on_one_line_under_its_heading(self) -> None:
        # A blank line would end the section, and its last words would read as a reason.
        late = status_report.Reason(
            status_report.CANNOT_JUDGE, "slow\n\nvery slow", timed_out=True
        )
        lines = status_report.format_lines(_report(ATTENTION, late))
        self.assertEqual(lines[3:5], ["- slow very slow", ""])

    def test_a_real_reason_holding_a_heading_stays_on_one_line(self) -> None:
        # On a line of its own it would hide the reasons under it from a reader.
        for text in (
            "no answer\nRan out of time:\nx",
            "no answer\u2028Notes:\r\n\r\nx",
        ):
            with self.subTest(text=text):
                reason = status_report.Reason(status_report.NEEDS_ATTENTION, text)
                lines = status_report.format_lines(_report(reason, ATTENTION))
                self.assertEqual(
                    lines[1:4],
                    [
                        f"- needs attention: {' '.join(text.split())}",
                        f"- needs attention: {ATTENTION.text}",
                        "",
                    ],
                )

    def test_late_reasons_alone_are_listed_under_the_verdict(self) -> None:
        self.assertEqual(
            status_report.format_lines(_report(LATE))[:3],
            [
                "sampletool: cannot judge (exit 75)",
                f"- cannot judge: {LATE.text}",
                "",
            ],
        )

    def test_table_cells_escape_pipes_and_normalize_line_breaks(self) -> None:
        report = status_report.StatusReport(
            "sampletool",
            (
                ("a|b", "one\ntwo\r\nthree\rfour"),
                ("plain", "left | right"),
            ),
            (status_report.Reason(status_report.NEEDS_ATTENTION, "line 1\nline 2"),),
        )
        lines = status_report.format_lines(report)
        self.assertEqual(lines[1], "- needs attention: line 1 line 2")
        self.assertIn(r"| a\|b | one two three four |", lines)
        self.assertIn(r"| plain | left \| right |", lines)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
