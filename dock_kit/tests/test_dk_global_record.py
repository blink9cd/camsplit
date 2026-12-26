"""Tests for `requires_setting`, global-action structured records, and settings reset."""

from __future__ import annotations

import json
import os
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import phase2_document  # noqa: E402
from _dk_seams import (  # noqa: E402
    FAKE_PID,
    FAKE_PYTHON,
    FakeNotifier,
    counting_clock,
    counting_iso,
)
from _dk_settings_fixtures import FOLDER, TEXT, settings_phase2  # noqa: E402
from _dk_state import StateCase  # noqa: E402
import atomic_write  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain_settings  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_status  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stream  # noqa: E402 - on sys.path once _dk_seams is imported


def _doctor_manifest(**overrides: object) -> dict[str, Any]:
    """A manifest with a required `work` folder setting and a global `doctor` action."""
    doc = settings_phase2(FOLDER, TEXT, app=None)
    doctor: dict[str, object] = {
        "label": "Doctor",
        "scope": "global",
        "command": ["{python}", "./tool.py", "doctor", "{settings}"],
        "timeout_seconds": 60,
        "summary": {
            "pattern": "^doctor: (?P<ok>\\d+) ok · (?P<fail>\\d+) fail$",
            "sums": {"look": ["fail"]},
            "template": "{ok} ok, {fail} failed",
        },
        **overrides,
    }
    doc["actions"]["doctor"] = doctor
    return doc


def _sample_record(**overrides: object) -> dict[str, Any]:
    """A valid schema-1 global-action record."""
    record: dict[str, object] = {
        "schema": 1,
        "title": "Doctor report",
        "summary": "1 ok, 1 failed",
        "items": [
            {
                "name": "ffmpeg",
                "status": "ok",
                "badge": "ready",
                "detail": "Found ffmpeg on PATH.",
            },
            {
                "name": "Work folder",
                "status": "fail",
                "badge": "missing",
                "detail": "Line 1\nLine 2",
                "action": {
                    "label": "Open Settings",
                    "kind": "open-settings",
                    "target": "work",
                },
            },
        ],
    }
    record.update(overrides)
    return record


class _SeqRunner:
    """Fake run_item recording argv and returning pre-baked StreamedRuns."""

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


class RequiresSettingTests(StateCase):
    """Manifest validation, status JSON, and drainer behavior for `requires_setting`."""

    def _parse(self, doc: dict[str, Any]) -> dk_manifest.Manifest:
        return dk_manifest.parse_manifest(doc, self.home / "tool")

    def test_requires_setting_defaults_true_and_false_emits_in_status(self) -> None:
        default_manifest = self._parse(_doctor_manifest())
        self.assertTrue(default_manifest.actions["doctor"].requires_setting)
        default_status = dk_status.status_document(default_manifest, self.state, 5)
        raw_default = default_status["actions"]
        assert isinstance(raw_default, list)
        by_name = {entry["name"]: entry for entry in raw_default}
        self.assertNotIn("requires_setting", by_name["doctor"])

        exempt_manifest = self._parse(_doctor_manifest(requires_setting=False))
        self.assertFalse(exempt_manifest.actions["doctor"].requires_setting)
        exempt_status = dk_status.status_document(exempt_manifest, self.state, 5)
        raw_exempt = exempt_status["actions"]
        assert isinstance(raw_exempt, list)
        exempt_by_name = {entry["name"]: entry for entry in raw_exempt}
        self.assertIs(exempt_by_name["doctor"]["requires_setting"], False)

    def test_requires_setting_null_reads_true_and_invalid_refused(self) -> None:
        manifest = self._parse(_doctor_manifest(requires_setting=None))
        self.assertTrue(manifest.actions["doctor"].requires_setting)
        with self.assertRaisesRegex(
            dk_manifest.ManifestError, "requires_setting must be true or false"
        ):
            self._parse(_doctor_manifest(requires_setting="no"))
        doc = phase2_document(app=None)
        doc["actions"]["undo"]["requires_setting"] = False
        with self.assertRaisesRegex(
            dk_manifest.ManifestError, "requires_setting is only for a global action"
        ):
            self._parse(doc)

    def test_exempt_global_action_runs_with_missing_corrupt_or_invalid_settings(
        self,
    ) -> None:
        manifest = self._parse(_doctor_manifest(requires_setting=False))
        # Missing required `work` folder still runs and omits `work`.
        result = dk_drain_settings.job_settings(manifest, "doctor", self.state)
        self.assertIsInstance(result, dk_drain_settings.JobSettings)
        assert isinstance(result, dk_drain_settings.JobSettings)
        self.assertEqual(result.argv, ())
        self.assertIsNone(result.record_base)

        # Valid optional setting passes through while missing required `work` is skipped.
        dk_spool.make_private_dir(self.state)
        dk_settings_values.write_values(
            self.state, {"work": str(self.home / "missing"), "prefix": "ok"}
        )
        partial = dk_drain_settings.job_settings(manifest, "doctor", self.state)
        assert isinstance(partial, dk_drain_settings.JobSettings)
        self.assertEqual(partial.argv, ("--prefix", "ok"))
        self.assertIsNone(partial.record_base)

        # Valid required `work` setting produces `record_base` when declared.
        work_dir = self.home / "work"
        work_dir.mkdir()
        doc_with_record = _doctor_manifest(requires_setting=False)
        doc_with_record["record"] = {
            "pattern": "^record: (?P<dir>\\S+)/",
            "file": "record.json",
            "under_setting": "work",
        }
        rec_manifest = self._parse(doc_with_record)
        dk_settings_values.write_values(
            self.state, {"work": str(work_dir), "prefix": "ok"}
        )
        with_base = dk_drain_settings.job_settings(rec_manifest, "doctor", self.state)
        assert isinstance(with_base, dk_drain_settings.JobSettings)
        self.assertEqual(with_base.record_base, str(work_dir.resolve()))

        # Corrupt tool-settings.json does not block an exempt action.
        atomic_write.replace_bytes(
            self.state / dk_settings_values.SETTINGS_FILE, b"{corrupt"
        )
        corrupt = dk_drain_settings.job_settings(manifest, "doctor", self.state)
        self.assertEqual(corrupt, dk_drain_settings.NO_SETTINGS)


class GlobalRecordTests(StateCase):
    """Schema-1 global record parsing, persistence in drainer, and forget cleanup."""

    def test_parse_accepts_valid_and_rejects_malformed_records(self) -> None:
        import dk_global_record

        parsed = dk_global_record.parse_global_record(json.dumps(_sample_record()))
        assert parsed is not None
        self.assertEqual(parsed["schema"], 1)
        items = parsed["items"]
        assert isinstance(items, list)
        self.assertEqual(len(items), 2)
        minimal = dk_global_record.parse_global_record('{"schema": 1, "items": []}')
        self.assertEqual(minimal, {"schema": 1, "items": []})
        self.assertIsNone(
            dk_global_record.parse_global_record(
                '{"schema": 1, "title": 123, "items": []}'
            )
        )

        # All allowlisted action kinds validate.
        for kind, target in (
            ("open-settings", "work"),
            ("open-settings", None),
            ("reset-settings", None),
            ("run-global", "setup-models"),
            ("open-secret", "api_token"),
            ("reveal", "/tmp/example"),
        ):
            rec = _sample_record(
                items=[
                    {
                        "name": "Item",
                        "status": "info",
                        "action": {
                            "label": "Act",
                            "kind": kind,
                            **({} if target is None else {"target": target}),
                        },
                    }
                ]
            )
            self.assertIsNotNone(dk_global_record.parse_global_record(json.dumps(rec)))

        def _act(action: object) -> dict[str, object]:
            return {
                "schema": 1,
                "items": [{"name": "x", "status": "ok", "action": action}],
            }

        bad_records: list[object] = [
            "{not json",
            "[]",
            '{"schema": 1, "items": [], "bad": NaN}',
            {"schema": True, "items": []},
            {"schema": 2, "items": []},
            {"schema": 1, "items": [], "extra": 1},
            {"schema": 1, "items": "not-list"},
            {"schema": 1, "title": "a\nb", "items": []},
            {"schema": 1, "summary": "a\u200bb", "items": []},
            {"schema": 1, "items": ["not-dict"]},
            {"schema": 1, "items": [{"name": "", "status": "ok"}]},
            {"schema": 1, "items": [{"name": "x", "status": "bogus"}]},
            {"schema": 1, "items": [{"name": "x", "status": "ok", "extra": 1}]},
            {"schema": 1, "items": [{"name": "x", "status": "ok", "badge": "a\nb"}]},
            {"schema": 1, "items": [{"name": "x", "status": "ok", "detail": "a\x00b"}]},
            _act("bad"),
            _act({"label": "Run", "kind": "shell", "target": "rm"}),
            _act({"label": "Open", "kind": "reveal", "target": "rel"}),
            _act({"label": "Run", "kind": "run-global"}),
            _act({"label": "Key", "kind": "open-secret", "target": "BAD!"}),
            _act({"label": "Set", "kind": "open-settings", "target": "a\tb"}),
            _act({"label": "Reset", "kind": "reset-settings", "target": "unexpected"}),
            _act({"label": "", "kind": "reset-settings"}),
            _act({"label": "Set", "kind": "open-settings", "extra": 1}),
            {
                "schema": 1,
                "items": [{"name": f"i{i}", "status": "ok"} for i in range(501)],
            },
        ]
        for bad in bad_records:
            raw = bad if isinstance(bad, str) else json.dumps(bad)
            with self.subTest(raw=raw[:80]):
                self.assertIsNone(dk_global_record.parse_global_record(raw))

        oversize = " " * (dk_global_record.MAX_GLOBAL_RECORD_BYTES + 1)
        self.assertIsNone(dk_global_record.parse_global_record(oversize))

    def test_drain_persists_global_record_even_on_nonzero_exit_and_forget_removes_it(
        self,
    ) -> None:
        import dk_global_record

        manifest = dk_manifest.parse_manifest(
            _doctor_manifest(requires_setting=False), self.home / "tool"
        )
        line = dk_global_record.GLOBAL_RECORD_PREFIX + json.dumps(_sample_record())
        stdout = f"{line}\ndoctor: 1 ok · 1 fail\n"
        runner = _SeqRunner([dk_stream.StreamedRun(1, stdout, "")])
        notifier = FakeNotifier()
        seams = dk_drain.Seams(
            run_item=runner,
            notify=notifier,
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )
        job = dk_spool.enqueue_global(self.state, seams.clock_ns, action="doctor")
        (record,) = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(record.exit_code, 1)
        self.assertEqual(record.summary, "1 ok, 1 failed, exit 1")
        self.assertEqual(record.record, f"records/{job.job_id}.json")
        self.assertEqual(record.record_base, str(self.state.resolve()))

        saved_path = self.state / "records" / f"{job.job_id}.json"
        self.assertTrue(saved_path.is_file())
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["title"], "Doctor report")

        removed = dk_history.forget(self.state, [job.job_id])
        self.assertEqual(removed, 1)
        self.assertFalse(saved_path.exists())

    def test_extract_and_save_warns_on_invalid_or_symlinked_records_dir(self) -> None:
        import dk_global_record

        warnings: list[str] = []
        self.assertIsNone(
            dk_global_record.extract_and_save(
                self.state,
                "00000001765180000001-00000001",
                "plain line\n",
                warnings.append,
            )
        )
        self.assertEqual(warnings, [])

        bad_line = dk_global_record.GLOBAL_RECORD_PREFIX + "{broken\n"
        jid = "00000001765180000001-00000001"
        self.assertIsNone(
            dk_global_record.extract_and_save(
                self.state, jid, bad_line, warnings.append
            )
        )
        self.assertIsNone(dk_global_record.extract_and_save(self.state, jid, bad_line))
        self.assertEqual(len(warnings), 1)

        with self.assertRaises(ValueError):
            dk_global_record.extract_and_save(
                self.state,
                "../escape",
                dk_global_record.GLOBAL_RECORD_PREFIX + json.dumps(_sample_record()),
            )

        # Symlinked records/ directory is refused without writing outside state.
        dk_spool.make_private_dir(self.state)
        outside = self.home / "outside"
        outside.mkdir()
        records_link = self.state / dk_global_record.RECORDS_DIR
        line = dk_global_record.GLOBAL_RECORD_PREFIX + json.dumps(_sample_record())
        warnings.clear()
        with mock.patch.object(
            os.path, "islink", side_effect=lambda p: Path(p) == records_link
        ):
            saved = dk_global_record.extract_and_save(
                self.state, jid, line, warnings.append
            )
            self.assertIsNone(dk_global_record.extract_and_save(self.state, jid, line))
            dk_global_record.remove_records(self.state, [jid])
        self.assertIsNone(saved)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse(records_link.exists())

    def test_remove_records_ignores_missing_and_bad_ids(self) -> None:
        import dk_global_record

        dk_global_record.remove_records(self.state, ["bad-id"])
        records_dir = self.state / dk_global_record.RECORDS_DIR
        records_dir.mkdir(parents=True)
        dk_global_record.remove_records(self.state, ["../escape"])
        # Non-directory at records path is ignored safely.
        records_dir.rmdir()
        atomic_write.replace_bytes(records_dir, b"file")
        dk_global_record.remove_records(self.state, ["00000001765180000001-00000001"])

    def test_last_record_line_ignores_embedded_cr_and_accepts_crlf(self) -> None:
        import dk_global_record

        jid = "00000001765180000001-00000001"
        payload = json.dumps(_sample_record())
        embedded_cr = (
            f"progress 50%\r{dk_global_record.GLOBAL_RECORD_PREFIX}{payload}\n"
        )
        self.assertIsNone(
            dk_global_record.extract_and_save(self.state, jid, embedded_cr)
        )
        crlf = f"{dk_global_record.GLOBAL_RECORD_PREFIX}{payload}\r\n"
        saved = dk_global_record.extract_and_save(self.state, jid, crlf)
        self.assertEqual(saved, f"records/{jid}.json")

    def test_remove_records_continues_past_oserror_per_file(self) -> None:
        import dk_global_record

        records_dir = self.state / dk_global_record.RECORDS_DIR
        records_dir.mkdir(parents=True)
        blocked_id = "00000001765180000001-00000001"
        good_id = "00000001765180000002-00000002"
        (records_dir / f"{blocked_id}.json").mkdir()
        good_file = records_dir / f"{good_id}.json"
        atomic_write.replace_bytes(good_file, b"{}")
        dk_global_record.remove_records(self.state, [blocked_id, good_id])
        self.assertTrue((records_dir / f"{blocked_id}.json").is_dir())
        self.assertFalse(good_file.exists())

    def test_write_failure_during_save_is_reported(self) -> None:
        import dk_global_record

        warnings: list[str] = []
        jid = "00000001765180000001-00000001"
        line = dk_global_record.GLOBAL_RECORD_PREFIX + json.dumps(_sample_record())
        with mock.patch.object(
            atomic_write, "replace_bytes", side_effect=OSError("disk full")
        ):
            saved = dk_global_record.extract_and_save(
                self.state, jid, line, warnings.append
            )
            self.assertIsNone(dk_global_record.extract_and_save(self.state, jid, line))
        self.assertIsNone(saved)
        self.assertEqual(len(warnings), 1)


class ResetValuesTests(StateCase):
    """`dk_settings_values.reset_values` moves corrupt files aside and resets cleanly."""

    def test_reset_values_returns_none_when_absent_and_writes_nothing(self) -> None:
        dk_spool.make_private_dir(self.state)
        self.assertIsNone(dk_settings_values.reset_values(self.state))
        self.assertFalse((self.state / dk_settings_values.SETTINGS_FILE).exists())

    def test_reset_values_moves_corrupt_file_aside_and_writes_empty_settings(
        self,
    ) -> None:
        dk_spool.make_private_dir(self.state)
        settings_path = self.state / dk_settings_values.SETTINGS_FILE
        atomic_write.replace_bytes(settings_path, b"{corrupt")
        backup = dk_settings_values.reset_values(self.state, stamp="20261225T180000Z")
        assert backup is not None
        self.assertTrue(
            backup.name.startswith("tool-settings.json.corrupt-20261225T180000Z-")
        )
        self.assertEqual(backup.read_text(encoding="utf-8"), "{corrupt")
        self.assertEqual(dk_settings_values.read_values(self.state), {})


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
