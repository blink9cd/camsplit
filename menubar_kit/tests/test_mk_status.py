"""mk_status: a tray's health as rows and reasons, as text and as JSON.

Every check runs against `_mk_fixtures`' fakes on a temporary home: launchd is a
scripted set of labels and codesign a scripted exit, so nothing here asks the real
launchd or reads the real ~/Library.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_status  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: Two reasons, one of each kind, invented.
ATTENTION = mk_status.Reason(mk_status.NEEDS_ATTENTION, "the sample needs a look")
UNJUDGED = mk_status.Reason(mk_status.CANNOT_JUDGE, "the sample could not be read")
#: The key order of the JSON object, which a client may rely on.
KEYS = ["format", "tool", "exit_code", "verdict", "summary", "rows", "reasons"]


def _report(*reasons: mk_status.Reason) -> mk_status.StatusReport:
    """A report of the invented tool holding `reasons`."""
    return mk_status.StatusReport("sampletool", (("agent", "loaded"),), reasons)


class ReasonTest(unittest.TestCase):
    """A reason is one of two kinds."""

    def test_both_kinds_are_accepted(self) -> None:
        self.assertEqual(ATTENTION.kind, "needs attention")
        self.assertEqual(UNJUDGED.kind, "cannot judge")

    def test_any_other_kind_raises(self) -> None:
        with self.assertRaises(ValueError):
            mk_status.Reason("broken", "text")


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
        ]
        for reasons, code in cases:
            with self.subTest(reasons=reasons):
                self.assertEqual(_report(*reasons).exit_code, code)

    def test_an_off_report_with_reasons_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            mk_status.StatusReport("sampletool", (), (ATTENTION,), off=True)

    def test_the_verdict_names_the_code_or_off(self) -> None:
        self.assertEqual(_report().verdict, "healthy")
        self.assertEqual(_report(ATTENTION).verdict, "needs attention")
        self.assertEqual(_report(UNJUDGED).verdict, "cannot judge")
        self.assertEqual(mk_status.off_report("sampletool").verdict, "off")


class ReportJsonTest(unittest.TestCase):
    """`report_json`: the report as one line of ASCII JSON."""

    def test_a_healthy_report(self) -> None:
        made = json.loads(mk_status.report_json(_report()))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(
            made,
            {
                "format": 1,
                "tool": "sampletool",
                "exit_code": 0,
                "verdict": "healthy",
                "summary": "healthy",
                "rows": [["agent", "loaded"]],
                "reasons": [],
            },
        )

    def test_the_worst_reason_sets_the_verdict_and_the_summary(self) -> None:
        made = json.loads(mk_status.report_json(_report(ATTENTION, UNJUDGED)))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(made["exit_code"], 2)
        self.assertEqual(made["verdict"], "cannot judge")
        self.assertEqual(made["summary"], UNJUDGED.text)
        self.assertEqual(
            made["reasons"],
            [
                {"kind": "needs attention", "text": ATTENTION.text},
                {"kind": "cannot judge", "text": UNJUDGED.text},
            ],
        )

    def test_needs_attention_is_the_verdict_of_attention_alone(self) -> None:
        made = json.loads(mk_status.report_json(_report(ATTENTION)))
        self.assertEqual(made["verdict"], "needs attention")

    def test_one_ascii_line_for_non_ascii_text(self) -> None:
        text = "café résumé\nsecond line \U0001f600"
        report = mk_status.StatusReport("sampletool", (("note", text),), ())
        made = mk_status.report_json(report)
        self.assertNotIn("\n", made)
        self.assertTrue(made.isascii())
        self.assertEqual(json.loads(made)["rows"], [["note", text]])

    def test_an_off_report_reads_off(self) -> None:
        report = mk_status.off_report("sampletool", (("agent", "switched off"),))
        made = json.loads(mk_status.report_json(report))
        self.assertEqual(made["verdict"], "off")
        self.assertEqual(made["summary"], "off (switched off)")
        self.assertEqual(made["exit_code"], 0)
        self.assertEqual(made["reasons"], [])


class ProcessJudgmentTest(unittest.TestCase):
    """The process row's value and its problem, from launchctl print's fields."""

    def judge(self, text: str) -> tuple[str, str | None]:
        """`process_judgment` of the fields read from `text`."""
        return mk_status.process_judgment(launchd_agent.print_fields(text))

    def test_a_running_app_is_healthy(self) -> None:
        self.assertEqual(self.judge(fx.PRINT_RUNNING), ("running", None))

    def test_a_quit_app_stays_healthy(self) -> None:
        # Quit exits 0, and the app stays closed until the next login.
        self.assertEqual(self.judge(fx.PRINT_QUIT), ("not running", None))

    def test_an_app_not_yet_started_is_healthy(self) -> None:
        self.assertEqual(self.judge(fx.PRINT_NOT_STARTED), ("not running", None))

    def test_a_failed_exit_needs_attention(self) -> None:
        self.assertEqual(
            self.judge(fx.PRINT_FAILED), ("not running", "the app last exited 1")
        )

    def test_a_crash_needs_attention(self) -> None:
        self.assertEqual(
            self.judge(fx.PRINT_CRASHED),
            ("not running", "the app was last ended by a signal: Trace/BPT trap: 5"),
        )

    def test_another_state_is_shown_as_launchd_says_it(self) -> None:
        text = "\tstate = spawn scheduled\n\tlast exit code = 0\n"
        self.assertEqual(self.judge(text), ("spawn scheduled", None))

    def test_a_print_it_cannot_read_says_unknown(self) -> None:
        # launchctl print's format is undocumented: unread text adds no reason.
        self.assertEqual(self.judge("an unfamiliar format\n"), ("unknown", None))


class StatusCase(unittest.TestCase):
    """A fresh kit per test."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.label = self.kit.layout.launchd_label

    def agent(self) -> tuple[dict[str, str], list[str]]:
        """The agent check's rows by label, and its reasons as `kind: text`."""
        rows, reasons = mk_status.check_agent(self.kit.host, self.label)
        return dict(rows), [f"{r.kind}: {r.text}" for r in reasons]

    def app(self) -> tuple[dict[str, str], list[str]]:
        """The app check's rows by label, and its reasons as `kind: text`."""
        rows, reasons = mk_status.check_app(self.kit.host, self.kit.paths.app_bundle)
        return dict(rows), [f"{r.kind}: {r.text}" for r in reasons]


class CheckAgentTest(StatusCase):
    """The agent's state: absent needs attention, an odd answer cannot be judged."""

    def test_a_loaded_agent_and_a_running_app_are_healthy(self) -> None:
        self.kit.install_app()
        rows, reasons = self.agent()
        self.assertEqual(
            rows,
            {"agent": "loaded", "process": "running", "launch constraint": "none"},
        )
        self.assertEqual(reasons, [])

    def test_an_unloaded_agent_needs_attention(self) -> None:
        rows, reasons = self.agent()
        self.assertEqual(rows, {"agent": "absent"})
        self.assertEqual(reasons, ["needs attention: the agent is absent, not loaded"])

    def test_an_unexpected_answer_cannot_be_judged(self) -> None:
        self.kit.launchd.unknown.add(self.label)
        rows, reasons = self.agent()
        self.assertEqual(rows, {"agent": "unknown"})
        self.assertEqual(reasons, ["cannot judge: launchctl gave an unexpected answer"])

    def test_a_failed_exit_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.print_text = fx.PRINT_FAILED
        rows, reasons = self.agent()
        self.assertEqual(rows["process"], "not running")
        self.assertEqual(reasons, ["needs attention: the app last exited 1"])

    def test_each_launch_constraint_is_named_and_never_a_reason(self) -> None:
        self.kit.install_app()
        for text, shown in (
            (fx.PRINT_CDHASH, "cdhash"),
            (fx.PRINT_IDENTITY, "signing-identity"),
        ):
            with self.subTest(shown=shown):
                self.kit.print_text = text
                rows, reasons = self.agent()
                self.assertEqual(rows["launch constraint"], shown)
                self.assertEqual(reasons, [])


class CheckAppTest(StatusCase):
    """The installed app: missing or failing its signature needs attention."""

    def test_a_signed_app_is_healthy(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.app(), ({"app": "signed"}, []))

    def test_a_missing_app_needs_attention(self) -> None:
        rows, reasons = self.app()
        self.assertEqual(rows, {"app": "missing"})
        self.assertEqual(
            reasons,
            [f"needs attention: the app is missing: {self.kit.paths.app_bundle}"],
        )
        self.assertEqual(self.kit.tools.calls, [])

    def test_a_bundle_with_no_executable_is_missing(self) -> None:
        self.kit.install_app()
        self.kit.executable().unlink()
        self.assertEqual(self.app()[0], {"app": "missing"})

    def test_a_failing_signature_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 1
        rows, reasons = self.app()
        self.assertEqual(rows, {"app": "signature fails"})
        self.assertEqual(
            reasons,
            ["needs attention: the app fails codesign --verify --strict (exit 1)"],
        )

    def test_codesign_that_cannot_run_cannot_be_judged(self) -> None:
        self.kit.install_app()
        self.kit.tools.missing.add("codesign")
        rows, reasons = self.app()
        self.assertEqual(rows, {"app": "unchecked"})
        self.assertEqual(reasons, ["cannot judge: codesign could not run: codesign"])

    def test_the_verify_is_strict_on_the_installed_app(self) -> None:
        self.kit.install_app()
        self.app()
        verify = self.kit.tools.calls[-1]
        self.assertEqual(verify[:3], ["codesign", "--verify", "--strict"])
        self.assertEqual(Path(verify[-1]), self.kit.paths.app_bundle)

    def test_a_legacy_copy_adds_an_attention_reason(self) -> None:
        self.kit.install_app()
        legacy = self.kit.home / "legacy" / "Example.app"
        (legacy / "Contents").mkdir(parents=True)
        (legacy / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        rows, reasons = mk_status.check_app(
            self.kit.host,
            self.kit.paths.app_bundle,
            legacy=(legacy, self.kit.layout.bundle_id, ()),
        )
        self.assertEqual(dict(rows), {"app": "signed"})
        self.assertEqual(len(reasons), 1)
        self.assertEqual(reasons[0].kind, mk_status.NEEDS_ATTENTION)
        self.assertIn(str(legacy), reasons[0].text)

    def test_no_legacy_copy_adds_no_reason(self) -> None:
        self.kit.install_app()
        legacy = self.kit.home / "legacy" / "Example.app"
        rows, reasons = mk_status.check_app(
            self.kit.host,
            self.kit.paths.app_bundle,
            legacy=(legacy, self.kit.layout.bundle_id, ()),
        )
        self.assertEqual(dict(rows), {"app": "signed"})
        self.assertEqual(reasons, [])


class CheckAppPinTest(StatusCase):
    """`check_app` against a recorded signer, a named executable, and a hung codesign."""

    def pinned(
        self,
        requirement: str | None = fx.FAKE_REQUIREMENT,
        *,
        unpinned: str | None = None,
    ) -> tuple[dict[str, str], list[str]]:
        """The app check with the layout's executable named and `requirement` demanded."""
        rows, reasons = mk_status.check_app(
            self.kit.host,
            self.kit.paths.app_bundle,
            executable=self.kit.layout.executable,
            requirement=requirement,
            unpinned=unpinned,
        )
        return dict(rows), [f"{r.kind}: {r.text}" for r in reasons]

    def test_a_signature_meeting_the_requirement_is_signed(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.pinned(), ({"app": "signed"}, []))
        self.assertIn(f"-R={fx.FAKE_REQUIREMENT}", self.kit.tools.calls[-1])

    def test_another_signer_does_not_match(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 3
        self.assertEqual(
            self.pinned(),
            (
                {"app": mk_status.SIGNER_MISMATCH},
                [
                    "needs attention: the app is not signed by the signer install "
                    "recorded; reinstall it"
                ],
            ),
        )
        self.assertEqual(mk_status.SIGNER_MISMATCH, "signer does not match")

    def test_a_failing_signature_with_a_requirement_still_fails(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 1
        self.assertEqual(self.pinned()[0], {"app": "signature fails"})

    def test_exit_3_with_no_requirement_is_a_failing_signature(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 3
        self.assertEqual(
            self.app(),
            (
                {"app": "signature fails"},
                ["needs attention: the app fails codesign --verify --strict (exit 3)"],
            ),
        )

    def test_no_recorded_signer_shows_the_unpinned_value(self) -> None:
        self.kit.install_app()
        self.assertEqual(
            self.pinned(None, unpinned="signed; pin pending"),
            ({"app": "signed; pin pending"}, []),
        )
        self.assertFalse(any(arg.startswith("-R") for arg in self.kit.tools.calls[-1]))

    def test_the_unpinned_value_is_unused_with_a_requirement(self) -> None:
        self.kit.install_app()
        self.assertEqual(
            self.pinned(unpinned="signed; pin pending")[0], {"app": "signed"}
        )

    def test_a_named_executable_must_be_the_file_present(self) -> None:
        self.kit.install_app()
        self.kit.executable().rename(self.kit.executable().with_name("other-file"))
        self.assertEqual(self.pinned()[0], {"app": "missing"})
        self.assertEqual(self.kit.tools.calls, [])
        # Unnamed, any file in Contents/MacOS will do, as before.
        self.assertEqual(self.app()[0], {"app": "signed"})

    def test_codesign_that_hangs_cannot_be_judged(self) -> None:
        self.kit.install_app()

        def hung(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(list(argv), timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=hung)
        self.assertEqual(
            self.app(),
            (
                {"app": "unchecked"},
                ["cannot judge: codesign did not finish in time"],
            ),
        )


class CheckSwitchTest(StatusCase):
    """The agent's switch in launchd's override record."""

    def test_a_switched_off_agent_is_off(self) -> None:
        self.kit.disabled.add(self.label)
        off, rows, reasons = mk_status.check_switch(self.kit.host, self.label)
        self.assertTrue(off)
        self.assertEqual((rows, reasons), ([], []))

    def test_an_agent_left_on_is_not_off(self) -> None:
        off, rows, reasons = mk_status.check_switch(self.kit.host, self.label)
        self.assertFalse(off)
        self.assertEqual((rows, reasons), ([], []))

    def test_another_labels_switch_does_not_count(self) -> None:
        self.kit.disabled.add("local.invented.other")
        off, _rows, _reasons = mk_status.check_switch(self.kit.host, self.label)
        self.assertFalse(off)

    def test_an_unreadable_switch_needs_attention_and_counts_as_on(self) -> None:
        # Taken as on, so the checks after it still run and say what they find.
        self.kit.failing.add("print-disabled")
        off, rows, reasons = mk_status.check_switch(self.kit.host, self.label)
        self.assertFalse(off)
        self.assertEqual(rows, [("switch", "unreadable")])
        self.assertEqual(
            [(r.kind, r.text) for r in reasons],
            [("needs attention", "whether the agent is switched off cannot be read")],
        )


class FormatLinesTest(unittest.TestCase):
    """The text form: the verdict, each reason, then the rows."""

    def test_a_healthy_report_leads_with_its_verdict_and_tool(self) -> None:
        lines = mk_status.format_lines(_report())
        self.assertEqual(lines[0], "sampletool: healthy (exit 0)")
        self.assertIn("| agent | loaded |", lines)
        self.assertEqual(lines[1:4], ["", "| Item | State |", "| --- | --- |"])

    def test_each_reason_is_listed_under_the_verdict(self) -> None:
        lines = mk_status.format_lines(_report(ATTENTION, UNJUDGED))
        self.assertEqual(lines[0], "sampletool: cannot judge (exit 2)")
        self.assertEqual(lines[1], "- needs attention: the sample needs a look")
        self.assertEqual(lines[2], "- cannot judge: the sample could not be read")

    def test_an_off_report_says_off(self) -> None:
        report = mk_status.off_report("sampletool", (("agent", "switched off"),))
        lines = mk_status.format_lines(report)
        self.assertEqual(lines[0], "sampletool: off (switched off) (exit 0)")
        self.assertIn("| agent | switched off |", lines)

    def test_a_stem_replaces_the_tool_name_in_the_verdict_line_only(self) -> None:
        lines = mk_status.format_lines(_report(ATTENTION), stem="example tray")
        self.assertEqual(lines[0], "example tray: needs attention (exit 1)")
        self.assertEqual(lines[1:], mk_status.format_lines(_report(ATTENTION))[1:])

    def test_no_stem_is_the_tool_name(self) -> None:
        self.assertEqual(
            mk_status.format_lines(_report(), stem=None),
            mk_status.format_lines(_report()),
        )


class StatusReportBootstrapTest(unittest.TestCase):
    """Importing mk_status without menubar_kit.py still resolves status_report."""

    def test_mk_status_imports_without_status_report_preloaded(self) -> None:
        status_dir = str(
            Path(mk_status.__file__).resolve().parents[2] / "status_report"
        )
        stripped = [entry for entry in sys.path if entry != status_dir]
        with mock.patch.object(sys, "path", stripped):
            saved = sys.modules.pop("status_report", None)
            try:
                reloaded = importlib.reload(mk_status)
                self.assertEqual(reloaded.JSON_FORMAT, 1)
                self.assertIn(status_dir, sys.path)
            finally:
                if saved is not None:
                    sys.modules["status_report"] = saved
                    importlib.reload(mk_status)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
