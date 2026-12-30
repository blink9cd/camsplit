"""Global actions (`scope: "global"`): manifest validation, spooling, draining, status, and CLI."""

from __future__ import annotations

import io
import json
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import ManifestCase  # noqa: E402
from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
from _dk_seams import (  # noqa: E402
    FAKE_PID,
    FAKE_PYTHON,
    FakeNotifier,
    counting_clock,
    counting_iso,
)
from _dk_state import StateCase  # noqa: E402
import atomic_write  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_argv  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_status  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stream  # noqa: E402 - on sys.path once _dk_seams is imported
import dock_kit  # noqa: E402 - on sys.path once _dk_seams is imported

SWEEP_ACTION: dict[str, Any] = {
    "label": "Sweep library",
    "scope": "global",
    "command": ["{python}", "./tool.py", "--sweep"],
    "timeout_seconds": 300,
    "summary": {
        "pattern": "^swept (?P<swept>\\d+)",
        "sums": {},
        "template": "{swept} swept",
    },
    "confirm": "Sweep the whole library? Literal {{braces}} work.",
    "symbol": "sparkles",
}


def _manifest_with_global(**overrides: object) -> dict[str, Any]:
    """A Phase 2 manifest document with a global `sweep` action."""
    doc = phase2_document()
    doc.pop("app", None)
    action = {**SWEEP_ACTION, **overrides}
    doc["actions"]["sweep"] = action
    return doc


class _SeqRunner:
    """Fake run_item returning pre-baked StreamedRuns in order."""

    def __init__(self, runs: Sequence[dk_stream.StreamedRun]) -> None:
        self._runs = list(runs)
        self.calls: list[list[str]] = []

    def __call__(
        self,
        argv: Sequence[str],
        _timeout: float,
        on_start: dk_stream.OnStart,
        on_line: dk_stream.OnLine,
    ) -> dk_stream.StreamedRun:
        self.calls.append(list(argv))
        on_start(FAKE_PID)
        run = self._runs.pop(0)
        for line in run.stdout.splitlines():
            on_line(line)
        return run


class GlobalManifestTests(ManifestCase):
    """Parsing and validation of `scope: "global"` on named actions."""

    def _refuses(self, document: object, snippet: str) -> None:
        self.assertIn(snippet, self.refused(document))

    def test_valid_global_action_loads(self) -> None:
        manifest = self.load(_manifest_with_global())
        sweep = manifest.actions["sweep"]
        self.assertEqual(sweep.scope, dk_actions.ActionScope.GLOBAL)
        self.assertEqual(sweep.offered_on, ())
        self.assertEqual(sweep.symbol, "sparkles")
        self.assertEqual(manifest.actions["run"].scope, dk_actions.ActionScope.ITEM)

    def test_null_scope_reads_as_item(self) -> None:
        doc = phase2_document()
        write_icons(self.tool_dir)
        doc["actions"]["undo"]["scope"] = None
        manifest = self.load(doc)
        self.assertEqual(manifest.actions["undo"].scope, dk_actions.ActionScope.ITEM)

    def test_run_action_cannot_be_global(self) -> None:
        doc = _manifest_with_global()
        doc["actions"]["run"]["scope"] = "global"
        doc["actions"]["run"]["command"] = ["{python}", "./tool.py"]
        self._refuses(doc, "actions.run.scope")

    def test_bad_scope_refused(self) -> None:
        self._refuses(_manifest_with_global(scope="workspace"), "actions.sweep.scope")
        self._refuses(_manifest_with_global(scope=1), "actions.sweep.scope")

    def test_global_command_cannot_hold_item_placeholder(self) -> None:
        self._refuses(
            _manifest_with_global(command=["{python}", "./tool.py", "{item}"]),
            "global action may not hold {item}",
        )
        self._refuses(
            _manifest_with_global(command=["{python}", "./tool.py", "--x={item}"]),
            "global action may not hold {item}",
        )

    def test_global_confirm_cannot_hold_fields(self) -> None:
        self._refuses(
            _manifest_with_global(confirm="Sweep {item_name}?"),
            "global action",
        )

    def test_global_action_refuses_item_only_keys(self) -> None:
        self._refuses(
            _manifest_with_global(offered_on=["run"]),
            "actions.sweep.offered_on is not for a global action",
        )
        self._refuses(
            _manifest_with_global(offer_when={"field": "written", "above": 0}),
            "actions.sweep.offer_when is not for a global action",
        )
        self._refuses(
            _manifest_with_global(
                pictures=[{"label": "A", "files": ["a.jpg"], "action": "undo"}]
            ),
            "actions.sweep.pictures is not for a global action",
        )

    def test_item_action_cannot_be_offered_on_global_action(self) -> None:
        doc = _manifest_with_global()
        doc["actions"]["undo"]["offered_on"] = ["sweep"]
        self._refuses(doc, "names global action: sweep")

    def test_global_argv_builds_without_item(self) -> None:
        manifest = self.load(_manifest_with_global())
        argv = dk_argv.action_argv(
            manifest.actions["sweep"],
            manifest.tool_dir,
            None,
            {"": FAKE_PYTHON},
        )
        self.assertEqual(
            argv, [FAKE_PYTHON, str(manifest.tool_dir / "tool.py"), "--sweep"]
        )


class GlobalDrainAndCLITests(StateCase):
    """End-to-end spooling, draining, status JSON, and CLI for global actions."""

    def _write_manifest(self, doc: dict[str, Any]) -> Path:
        path = self.home / "manifest.json"
        atomic_write.replace_bytes(path, json.dumps(doc).encode("utf-8"))
        return path

    def _seams(
        self, runs: Sequence[dk_stream.StreamedRun] = ()
    ) -> tuple[_SeqRunner, FakeNotifier, dk_drain.Seams]:
        runner = _SeqRunner(runs)
        notifier = FakeNotifier()
        seams = dk_drain.Seams(
            run_item=runner,
            notify=notifier,
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )
        return runner, notifier, seams

    def test_enqueue_global_and_drain_runs_and_records(self) -> None:
        manifest = dk_manifest.load_manifest(
            self._write_manifest(_manifest_with_global())
        )
        _runner, notifier, seams = self._seams(
            [dk_stream.StreamedRun(0, "swept 4\n", "")]
        )
        job = dk_spool.enqueue_global(self.state, seams.clock_ns, action="sweep")
        self.assertIsNone(job.item)
        self.assertEqual(job.item_text, "")
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            records = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].action, "sweep")
        self.assertEqual(records[0].item, "")
        self.assertEqual(records[0].summary, "4 swept")
        self.assertEqual(records[0].exit_code, 0)
        self.assertEqual(notifier.posted, [])

    def test_global_failure_uses_stderr_reason_without_item(self) -> None:
        manifest = dk_manifest.load_manifest(
            self._write_manifest(_manifest_with_global())
        )
        _runner, _notifier, seams = self._seams(
            [dk_stream.StreamedRun(1, "", "database locked\n")]
        )
        dk_spool.enqueue_global(self.state, seams.clock_ns, action="sweep")
        records = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(records[0].summary, "failed: database locked")

    def test_mismatched_item_and_scope_refused_in_drainer(self) -> None:
        manifest = dk_manifest.load_manifest(
            self._write_manifest(_manifest_with_global())
        )
        _runner, _notifier, seams = self._seams()
        album = self.item("album")
        dk_spool.enqueue(self.state, [album], seams.clock_ns, action="sweep")
        dk_spool.enqueue_global(self.state, seams.clock_ns, action="run")
        records = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(records[0].exit_code, dk_drain.REFUSED_EXIT)
        self.assertIn("global action takes no item", records[0].summary)
        self.assertEqual(records[1].exit_code, dk_drain.REFUSED_EXIT)
        self.assertIn("needs an item", records[1].summary)

    def test_status_emits_scope_only_for_global_actions(self) -> None:
        manifest = dk_manifest.load_manifest(
            self._write_manifest(_manifest_with_global())
        )
        status = dk_status.status_document(manifest, self.state, 5)
        raw_actions = status["actions"]
        assert isinstance(raw_actions, list)
        actions = {a["name"]: a for a in raw_actions}
        self.assertNotIn("scope", actions["run"])
        self.assertEqual(actions["sweep"]["scope"], "global")
        self.assertEqual(actions["sweep"]["offered_on"], [])

    def test_forget_does_not_write_empty_cleared_line_for_global_jobs(self) -> None:
        manifest = dk_manifest.load_manifest(
            self._write_manifest(_manifest_with_global())
        )
        _runner, _notifier, seams = self._seams(
            [
                dk_stream.StreamedRun(0, "swept 1\n", ""),
                dk_stream.StreamedRun(0, "swept 2\n", ""),
            ]
        )
        dk_spool.enqueue_global(self.state, seams.clock_ns, action="sweep")
        dk_spool.enqueue_global(self.state, seams.clock_ns, action="sweep")
        records = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        removed = dk_history.forget(self.state, [records[1].job_id])
        self.assertEqual(removed, 1)
        view = dk_history.read_history(self.state, 10)
        self.assertEqual(view.cleared, ())
        self.assertEqual(len(view.records), 1)

    def test_cli_runs_global_action_without_items_and_refuses_items(self) -> None:
        manifest_path = self._write_manifest(_manifest_with_global())
        _runner, _notifier, seams = self._seams(
            [dk_stream.StreamedRun(0, "swept 7\n", "")]
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = dock_kit.main(
                ["--mode", "enqueue-and-drain", "--action", "sweep"],
                manifest=manifest_path,
                entry=self.home / "entry.py",
                home=self.home,
                seams=seams,
            )
        self.assertEqual(code, 0)
        self.assertIn("Sweep library: 7 swept", out.getvalue())

        # Status text prints action name for global jobs
        status_out = io.StringIO()
        with redirect_stdout(status_out):
            code = dock_kit.main(
                ["--mode", "status"],
                manifest=manifest_path,
                entry=self.home / "entry.py",
                home=self.home,
                seams=seams,
            )
        self.assertEqual(code, 0)
        self.assertIn("sweep", status_out.getvalue())

        # Passing --items to a global action is a usage error (exit 2).
        album = self.item("album")
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            dock_kit.main(
                [
                    "--mode",
                    "enqueue-and-drain",
                    "--action",
                    "sweep",
                    "--items",
                    str(album),
                ],
                manifest=manifest_path,
                entry=self.home / "entry.py",
                home=self.home,
                seams=seams,
            )
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("global action", err.getvalue())

        # Omitting --items on an explicitly named item action is a usage error (exit 2).
        err2 = io.StringIO()
        with redirect_stderr(err2), self.assertRaises(SystemExit) as raised2:
            dock_kit.main(
                ["--mode", "enqueue-and-drain", "--action", "undo"],
                manifest=manifest_path,
                entry=self.home / "entry.py",
                home=self.home,
                seams=seams,
            )
        self.assertEqual(raised2.exception.code, 2)
        self.assertIn("--items", err2.getvalue())

    def test_enqueue_global_refuses_bad_action_or_clock(self) -> None:
        with self.assertRaises(ValueError):
            dk_spool.enqueue_global(self.state, counting_clock(), action="BAD")
        with self.assertRaises(ValueError):
            dk_spool.enqueue_global(self.state, lambda: -1, action="sweep")


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
