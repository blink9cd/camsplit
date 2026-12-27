"""dk_drain_settings: the drainer checks the stored settings before each job.

`job_settings` reads ``tool-settings.json`` fresh for every job: a manifest without
settings reads no file, a set of values that passes gives the `{settings}` parts in
declaration order, and one that fails (or a file that is not a values file) gives the
reason the drainer refuses that job with, starting nothing. No test here starts a tool or
posts a notification (see ``_dk_seams``); every state folder is under a temporary folder.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import ACTIONS, phase2_document  # noqa: E402 - test data
from _dk_seams import FakeTool  # noqa: E402 - puts the kit on the path
from _dk_settings_fixtures import (  # noqa: E402 - test data
    ALL,
    FILE,
    FOLDER,
    TEXT,
    settings_phase2,
    without,
)  # noqa: E402 - test data
from _dk_state import StateCase  # noqa: E402 - a temporary home
from test_dk_drain_stream import StreamCase  # noqa: E402 - the streaming drainer case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain_settings  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported


class SettingsDrainCase(StreamCase):
    """A streaming drainer case whose manifest declares one setting of each kind."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(settings_phase2(*ALL))
        self.work = self.home / "work"
        self.work.mkdir()

    def store(self, **values: object) -> None:
        """Write *values* as the stored settings, the work folder set unless given."""
        dk_spool.make_private_dir(self.state)
        stored: dict[str, Any] = {"work": str(self.work), **values}
        dk_settings_values.write_values(self.state, stored)

    def argv_tail(self, index: int = 0) -> list[str]:
        """The parts after the run command's own, for the run at *index*."""
        argv, _timeout = self.tool.calls[index]
        return argv[len(ACTIONS["run"]["command"]) :]


class JobSettingsTest(StateCase):
    """`job_settings` itself: the parts, the base, or the reason."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)
        self.work = self.home / "work"
        self.work.mkdir()

    def manifest(self, document: dict[str, Any]) -> dk_manifest.Manifest:
        """*document* parsed, windowless, against a tool folder that need not exist."""
        return dk_manifest.parse_manifest({**document, "app": None}, Path("tool"))

    def test_no_settings_reads_no_file(self) -> None:
        manifest = self.manifest(phase2_document())
        with mock.patch.object(dk_drain_settings, "read_values") as read:
            job = dk_drain_settings.job_settings(manifest, "run", self.state)
        read.assert_not_called()
        self.assertEqual(job, dk_drain_settings.JobSettings((), None))

    def test_the_parts_come_in_declaration_order(self) -> None:
        manifest = self.manifest(settings_phase2(TEXT, FOLDER))
        dk_settings_values.write_values(
            self.state, {"work": str(self.work), "prefix": "abc"}
        )
        job = dk_drain_settings.job_settings(manifest, "run", self.state)
        expected = ("--prefix", "abc", "--work", str(self.work))
        self.assertEqual(job, dk_drain_settings.JobSettings(expected, None))

    def test_the_folder_check_is_the_one_given(self) -> None:
        manifest = self.manifest(settings_phase2(FOLDER))
        missing = str(Path("/no/such/folder").resolve())
        dk_settings_values.write_values(self.state, {"work": missing})
        job = dk_drain_settings.job_settings(
            manifest, "run", self.state, is_folder=lambda path: True
        )
        self.assertEqual(job, dk_drain_settings.JobSettings(("--work", missing), None))

    def test_the_file_check_is_the_one_given(self) -> None:
        manifest = self.manifest(settings_phase2(FILE))
        missing = str(Path("/no/such/cookies.txt").resolve())
        dk_settings_values.write_values(self.state, {"cookies": missing})
        job = dk_drain_settings.job_settings(
            manifest, "run", self.state, is_file=lambda path: True
        )
        self.assertEqual(
            job, dk_drain_settings.JobSettings(("--cookies", missing), None)
        )

    def test_a_failing_value_is_the_reason(self) -> None:
        manifest = self.manifest(settings_phase2(FOLDER))
        dk_settings_values.write_values(self.state, {"work": "relative"})
        job = dk_drain_settings.job_settings(manifest, "run", self.state)
        self.assertEqual(job, 'setting "Work folder": must be a full path')

    def test_a_bad_file_is_the_reason(self) -> None:
        manifest = self.manifest(settings_phase2(FOLDER))
        (self.state / dk_settings_values.SETTINGS_FILE).write_text(
            "{", encoding="utf-8", newline="\n"
        )
        job = dk_drain_settings.job_settings(manifest, "run", self.state)
        self.assertEqual(job, "settings file: it is not JSON")

    def test_the_record_base_is_the_folder_s_real_path(self) -> None:
        record = {"pattern": "^backup: (?P<dir>\\S+)/", "file": "m.json"}
        manifest = self.manifest(
            settings_phase2(FOLDER, record={**record, "under_setting": "work"})
        )
        link = self.home / "link"
        link.symlink_to(self.work)
        dk_settings_values.write_values(self.state, {"work": str(link)})
        job = dk_drain_settings.job_settings(manifest, "run", self.state)
        assert isinstance(job, dk_drain_settings.JobSettings)  # narrows
        self.assertEqual(job.record_base, str(self.work.resolve()))

    def test_a_folder_that_is_not_required_is_refused_at_load(self) -> None:
        # Blank, it would leave the record to be read under the item, which the tool
        # did not write it under.
        record = {"pattern": "^backup: (?P<dir>\\S+)/", "file": "m.json"}
        for optional in ({**FOLDER, "required": False}, without(FOLDER, "required")):
            document = settings_phase2(
                optional, record={**record, "under_setting": "work"}
            )
            with self.subTest(optional=optional):
                with self.assertRaises(dk_manifest.ManifestError) as caught:
                    self.manifest(document)
                self.assertEqual(
                    str(caught.exception),
                    "record.under_setting names a setting that is not required: work",
                )


class DrainChecksSettingsTest(SettingsDrainCase):
    """Each job's settings are checked; a failure refuses that job and runs nothing."""

    def test_no_settings_reads_no_file(self) -> None:
        self.manifest = self.load(phase2_document())
        dk_spool.make_private_dir(self.state)
        # Not a values file: a manifest that declares no settings never reads it.
        (self.state / dk_settings_values.SETTINGS_FILE).write_text(
            "{", encoding="utf-8", newline="\n"
        )
        self.queue("Album")
        (record,) = self.drain_with()
        self.assertEqual(record.exit_code, 0)
        self.assertEqual(self.tool.items(), ["Album"])

    def test_values_reach_argv_in_declaration_order(self) -> None:
        self.store(link=True, scene="off", crf=18, prefix="abc")
        self.queue("Album")
        (record,) = self.drain_with()
        self.assertEqual(record.exit_code, 0)
        self.assertEqual(
            self.argv_tail(),
            [
                "--link",
                "--no-scene",
                "x.y",
                "--crf",
                "18",
                "--work",
                str(self.work),
                "--prefix",
                "abc",
            ],
        )

    def test_each_failing_value_refuses_its_job_and_runs_nothing(self) -> None:
        gone = self.home / "gone"
        cases: list[tuple[dict[str, object], str]] = [
            ({"scene": "never"}, "Scene cuts\": 'never' is not one of its choices"),
            ({"crf": 52}, 'Quality": must be at most 51'),
            ({"work": str(gone)}, 'Work folder": is not a folder that exists'),
            ({"work": "relative/work"}, 'Work folder": must be a full path'),
            ({"work": ""}, 'Work folder": is required'),
        ]
        for values, why in cases:
            with self.subTest(values=values):
                self.tool = FakeTool()
                self.store(**values)
                self.queue(f"Album{self.next_tick()}")
                (record,) = self.drain_with()
                self.assertEqual(record.exit_code, dk_drain.REFUSED_EXIT)
                self.assertEqual(record.summary, f'refused: setting "{why}')
                self.assertEqual(self.tool.calls, [])

    def test_a_malformed_file_refuses_with_its_reason(self) -> None:
        dk_spool.make_private_dir(self.state)
        path = self.state / dk_settings_values.SETTINGS_FILE
        path.write_bytes(b'{"schema": 2, "values": {}}')
        self.queue("Album")
        (record,) = self.drain_with()
        self.assertEqual(record.exit_code, dk_drain.REFUSED_EXIT)
        self.assertEqual(record.summary, "refused: settings file: its schema is not 1")
        self.assertEqual(self.tool.calls, [])

    def test_a_value_changed_while_the_queue_drains_applies_to_the_next_job(
        self,
    ) -> None:
        self.store(crf=18)

        def change(argv: Sequence[str]) -> None:
            self.store(crf=30)

        self.tool = FakeTool(during=change)
        self.queue("First", "Second")
        self.drain_with()
        self.assertEqual(self.argv_tail(0)[:2], ["--crf", "18"])
        self.assertEqual(self.argv_tail(1)[:2], ["--crf", "30"])

    def test_the_job_after_a_refused_one_still_runs(self) -> None:
        self.store(crf=99)
        finish = dk_spool.finish

        def fix_then_finish(job: dk_spool.Job) -> None:
            # The first job is done: the person fixes the value before the next starts.
            self.store(crf=20)
            finish(job)

        self.queue("First", "Second")
        with mock.patch.object(dk_spool, "finish", side_effect=fix_then_finish):
            first, second = self.drain_with()
        self.assertEqual(first.exit_code, dk_drain.REFUSED_EXIT)
        self.assertEqual(second.exit_code, 0)
        self.assertEqual(self.tool.items(), ["Second"])
        self.assertEqual(self.argv_tail(0)[:2], ["--crf", "20"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
