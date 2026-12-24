"""dk_status.status_document: the status document, format 1, read without the lock.

Every state folder is made under a temporary home (see ``_dk_state``). The document is
compared whole wherever it can be, so a key the Dock app reads cannot drift unseen; the
app's own decoding fixtures are in ``app/Tests/DockCoreTests/Fixtures``.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import counting_clock, write_manifest  # noqa: E402 - puts the kit on the path
from _dk_phase2_fixtures import TRACKS, phase2_document, write_icons  # noqa: E402
from _dk_state import StateCase  # noqa: E402 - a temporary home
from _dk_shape import (  # noqa: E402 - beside this file
    app_fixture,
    assert_same_action_shape,
    assert_same_shape,
    fixture_action,
)
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_status  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported

_JOB_ID = "00000000000000000042-0123abcd"


def _phase_one_line(job_id: str, item: str) -> str:
    """A history line as Phase 1 wrote it: no action, values or record."""
    return json.dumps(
        {
            "job_id": job_id,
            "item": item,
            "exit_code": 0,
            "summary": "finished (exit 0)",
            "started": "2026-01-01T00:00:00Z",
            "ended": "2026-01-01T00:00:01Z",
        }
    )


class StatusCase(StateCase):
    """A temporary home and the Phase 1 sample manifest; the state folder is not made."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = dk_manifest.load_manifest(
            write_manifest(self.home / "tool" / "dock")
        )
        self.state = dk_spool.state_dir(self.manifest.name, self.home)

    def document(self, rows: int = 5) -> dict[str, Any]:
        """The status document for the state folder, through a JSON round trip."""
        built = dk_status.status_document(self.manifest, self.state, rows)
        return dict(json.loads(json.dumps(built)))

    def hold_lock(self) -> None:
        """Hold the drain lock until the test ends, as a running drainer does."""
        held = run_lock.acquire(dk_drain.lock_path(self.state), private=True)
        assert held is not None
        self.addCleanup(held.release)


class EmptyStateTest(StatusCase):
    """A fresh home: nothing waits, runs or is recorded, and nothing is created."""

    def test_the_whole_document(self) -> None:
        state = str(self.state)
        self.assertEqual(
            self.document(),
            {
                "format": 1,
                "name": self.manifest.name,
                "display_name": None,
                "help_line": None,
                "state_dir": state,
                "history_file": os.path.join(state, "history.jsonl"),
                "notifications_file": os.path.join(state, "app-notifications.json"),
                "draining": False,
                "waiting": [],
                "running": None,
                "history": [],
                "skipped_history_lines": 0,
                "history_total": 0,
                "cleared_items": [],
                "actions": [
                    {
                        "name": "run",
                        "label": "Run",
                        "confirm": None,
                        "offer_when": None,
                        "symbol": None,
                        "tracks": None,
                        "offered_on": ["run"],
                        "pictures": None,
                    },
                    {
                        "name": "undo",
                        "label": "Undo",
                        "confirm": None,
                        "offer_when": None,
                        "symbol": None,
                        "tracks": None,
                        "offered_on": ["run"],
                        "pictures": None,
                    },
                ],
                "tracks": None,
                "cover": None,
            },
        )
        self.assertFalse(self.state.exists())

    def test_a_relative_state_folder_is_printed_absolute(self) -> None:
        built = dk_status.status_document(self.manifest, Path("state"), 5)
        self.assertTrue(os.path.isabs(str(built["state_dir"])))

    def test_a_drainer_between_jobs_runs_nothing(self) -> None:
        self.hold_lock()
        document = self.document()
        self.assertTrue(document["draining"])
        self.assertIsNone(document["running"])


class ManifestSectionsTest(StatusCase):
    """The window's sections: the app's names, each action, and the tracks guide."""

    def setUp(self) -> None:
        super().setUp()
        tool = self.home / "tool2" / "dock"
        tool.mkdir(parents=True)
        write_icons(tool)
        path = tool / "manifest.json"
        path.write_text(json.dumps(phase2_document()), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)

    def test_app_names_and_help_line(self) -> None:
        document = self.document()
        self.assertEqual(document["display_name"], "Lyricstool")
        self.assertEqual(
            document["help_line"], "Drop an album folder on the Dock icon."
        )

    def test_actions_in_button_order_with_the_offer_in_object_form(self) -> None:
        actions = self.document()["actions"]
        self.assertEqual([each["name"] for each in actions], ["run", "undo", "sync"])
        self.assertEqual(
            actions[1]["confirm"],
            "Undo the newest run on {item_name}? It puts back {{every}} file.",
        )
        self.assertEqual(
            actions[2],
            {
                "name": "sync",
                "label": "Sync timing",
                "confirm": None,
                "offer_when": {
                    "field": "unsynced",
                    "above": 0,
                    "reason": "No track got lyrics in this run",
                    "because": [],
                },
                "symbol": None,
                "tracks": None,
                "offered_on": ["run"],
                "pictures": None,
            },
        )
        self.assertEqual(actions[1]["symbol"], "arrow.uturn.backward")

    def test_status_carries_the_new_action_keys(self) -> None:
        because = {"field": "errors", "above": 0, "reason": "Fix the errors first"}
        picture = {"label": "Front", "files": ["cover.jpg"], "action": "sync"}
        document = phase2_document()
        document["actions"]["sync"]["offered_on"] = ["undo"]
        document["actions"]["sync"]["offer_when"] = {
            "field": "undone",
            "above": 0,
            "because": [because],
        }
        document["actions"]["undo"]["summary"]["pattern"] = (
            "^undone (?P<undone>\\d+) (?P<errors>\\d+)"
        )
        document["actions"]["undo"]["pictures"] = [picture]
        path = self.manifest.tool_dir / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        _run, undo, sync = self.document()["actions"]
        self.assertEqual(undo["pictures"], [picture])
        self.assertEqual(sync["offered_on"], ["undo"])
        self.assertEqual(
            sync["offer_when"],
            {"field": "undone", "above": 0, "reason": None, "because": [because]},
        )
        self.assertEqual(list(sync)[-2:], ["offered_on", "pictures"])
        # The app's fixture of the three keys holds the same shapes, entry by entry.
        fixture = app_fixture("status-pictures.json")
        for action in (_run, undo, sync):
            theirs = fixture_action(action["name"], fixture)
            assert_same_action_shape(self, action, theirs)

    def test_tracks_in_the_manifest_section_shape(self) -> None:
        empty: dict[str, object] = {"overrides": [], "reasons": [], "notes": {}}
        self.assertEqual(self.document()["tracks"], {**TRACKS, **empty})

    def test_status_cover_is_null_without_one(self) -> None:
        self.assertIsNone(self.document()["cover"])

    def test_status_carries_the_new_tracks_keys(self) -> None:
        override = {"path": "a.b", "equals": "X", "outcome": "stopped", "tone": "quiet"}
        reason = {"path": "after.error", "text": "failed at {stage}"}
        cover = {"files": ["cover.jpg"], "embedded": False}
        tracks = {**TRACKS, "overrides": [override], "reasons": [reason]}
        tracks["notes"] = {"error": "see the log"}
        document = phase2_document(tracks=tracks)
        document["app"]["cover"] = cover
        path = self.manifest.tool_dir / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        shown = self.document()
        self.assertEqual(shown["tracks"]["overrides"][0], override)
        self.assertEqual(shown["tracks"]["reasons"], [reason])
        self.assertEqual(shown["tracks"]["notes"], {"error": "see the log"})
        self.assertEqual(shown["cover"], cover)


class WaitingTest(StatusCase):
    """Each job in pending/, oldest first, with its action; nothing is moved."""

    def test_one_waiting_job(self) -> None:
        album = self.item("Album")
        (job,) = dk_spool.enqueue(self.state, [album], counting_clock(), action="undo")
        self.assertEqual(
            self.document()["waiting"],
            [{"job_id": job.job_id, "item": str(album), "action": "undo"}],
        )

    def test_a_job_claimed_while_the_status_is_read_is_seen_as_draining(self) -> None:
        # A drainer that starts between the lock probe and the pending/ listing must not
        # read as idle with nothing waiting: the app would mark a followed run checked.
        (job,) = dk_spool.enqueue(self.state, [self.item("Album")], counting_clock())
        listing = dk_status._waiting

        def drainer_starts_first(state: Path) -> list[dict[str, object]]:
            self.hold_lock()
            dk_spool.claim(job)
            return listing(state)

        self.enterContext(
            mock.patch.object(dk_status, "_waiting", drainer_starts_first)
        )
        document = self.document()
        self.assertEqual(document["waiting"], [])
        self.assertTrue(document["draining"])

    def test_what_is_not_a_job_is_left_out_and_left_alone(self) -> None:
        album = self.item("Album")
        (job,) = dk_spool.enqueue(self.state, [album], counting_clock(start=5))
        pending = self.state / "pending"
        bad = pending / f"{_JOB_ID}.json"
        bad.write_bytes(b"not json")
        # A folder with a job's name: reading it raises OSError, as a vanished job does.
        (pending / "00000000000000000001-0123abcd.json").mkdir()
        waiting = self.document()["waiting"]
        self.assertEqual([each["job_id"] for each in waiting], [job.job_id])
        self.assertTrue(bad.exists())
        self.assertEqual(list((self.state / "rejected").iterdir()), [])


class RunningTest(StatusCase):
    """running.json, shown while a drainer holds the queue, without its process ids."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)
        running = dk_running.Running(
            job_id=_JOB_ID,
            action="run",
            item="/items/Album",
            started="2026-01-01T00:00:00Z",
            pgid=4242,
            drainer_pid=4141,
            progress="track 4 of 11",
        )
        dk_running.write(self.state, running)

    def test_a_running_job_with_progress(self) -> None:
        self.hold_lock()
        document = self.document()
        self.assertTrue(document["draining"])
        self.assertEqual(
            document["running"],
            {
                "job_id": _JOB_ID,
                "item": "/items/Album",
                "action": "run",
                "started": "2026-01-01T00:00:00Z",
                "progress": "track 4 of 11",
                "progress_values": None,
                "record": None,
                "record_base": None,
                "grace_seconds": 30,
            },
        )

    def test_status_running_carries_the_record(self) -> None:
        self.hold_lock()
        stale = dk_running.read(self.state)
        assert stale is not None
        named = dataclasses.replace(stale, record=".r/run-1/manifest.json")
        dk_running.write(self.state, named)
        self.assertEqual(self.document()["running"]["record"], ".r/run-1/manifest.json")

    def test_status_running_carries_the_record_base(self) -> None:
        self.hold_lock()
        stale = dk_running.read(self.state)
        assert stale is not None
        dk_running.write(self.state, dataclasses.replace(stale, record_base="/work"))
        running = self.document()["running"]
        self.assertEqual(running.pop(dk_status.GRACE_KEY), 30)
        self.assertEqual(running["record_base"], "/work")
        fixture = app_fixture("status-record-base.json")["running"]
        assert_same_shape(self, running, fixture)

    def test_status_running_carries_the_progress_values(self) -> None:
        self.hold_lock()
        stale = dk_running.read(self.state)
        assert stale is not None
        values = {"done": "4", "total": "11"}
        dk_running.write(self.state, dataclasses.replace(stale, progress_values=values))
        self.assertEqual(self.document()["running"]["progress_values"], values)

    def test_the_grace_is_the_running_action_s_own(self) -> None:
        self.hold_lock()
        tool = self.home / "tool2" / "dock"
        tool.mkdir(parents=True)
        write_icons(tool)
        path = tool / "manifest.json"
        path.write_text(json.dumps(phase2_document()), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        self.assertEqual(self.document()["running"]["grace_seconds"], 360)

    def test_an_action_the_manifest_lacks_has_no_grace(self) -> None:
        self.hold_lock()
        stale = dk_running.read(self.state)
        assert stale is not None
        dk_running.write(self.state, dataclasses.replace(stale, action="gone"))
        running = self.document()["running"]
        self.assertEqual(running["action"], "gone")
        # Left out, never null: the app then falls back to its own Stop bound.
        self.assertNotIn("grace_seconds", running)

    def test_the_printed_key_is_grace_seconds_and_a_number(self) -> None:
        # The app reads exactly this spelling; a misspelling would pass unseen, since
        # it silently falls back to its own bound when the key is absent.
        self.hold_lock()
        text = json.dumps(dk_status.status_document(self.manifest, self.state, 5))
        self.assertIn('"grace_seconds": 30', text)
        self.assertEqual(dk_status.GRACE_KEY, "grace_seconds")

    def test_no_process_id_is_ever_printed(self) -> None:
        self.hold_lock()
        text = json.dumps(dk_status.status_document(self.manifest, self.state, 5))
        for word in ("pgid", "drainer_pid", "4242", "4141"):
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_a_running_file_no_drainer_holds_is_stale(self) -> None:
        document = self.document()
        self.assertFalse(document["draining"])
        self.assertIsNone(document["running"])


class HistoryTest(StatusCase):
    """History rows newest first, --rows long, a Phase 1 line read with its defaults."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)
        newer = dk_history.Record(
            job_id="00000000000000000002-0123abcd",
            item="/items/Second",
            exit_code=0,
            summary="2 got lyrics, 1 need a look",
            started="2026-01-01T00:01:00Z",
            ended="2026-01-01T00:02:00Z",
            action="run",
            values={"got": "2", "look": "1"},
            record=".tool/run-2/manifest.json",
        )
        lines = [
            _phase_one_line("00000000000000000001-0123abcd", "/items/First"),
            dk_history.format_record(newer),
            "torn",
        ]
        (self.state / dk_history.HISTORY_NAME).write_text(
            "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
        )

    def test_newest_first_with_the_phase_one_defaults(self) -> None:
        document = self.document()
        self.assertEqual(
            document["history"],
            [
                {
                    "job_id": "00000000000000000002-0123abcd",
                    "item": "/items/Second",
                    "action": "run",
                    "exit_code": 0,
                    "summary": "2 got lyrics, 1 need a look",
                    "started": "2026-01-01T00:01:00Z",
                    "ended": "2026-01-01T00:02:00Z",
                    "values": {"got": "2", "look": "1"},
                    "record": ".tool/run-2/manifest.json",
                    "record_base": None,
                },
                {
                    "job_id": "00000000000000000001-0123abcd",
                    "item": "/items/First",
                    "action": "run",
                    "exit_code": 0,
                    "summary": "finished (exit 0)",
                    "started": "2026-01-01T00:00:00Z",
                    "ended": "2026-01-01T00:00:01Z",
                    "values": {},
                    "record": None,
                    "record_base": None,
                },
            ],
        )
        self.assertEqual(document["skipped_history_lines"], 1)

    def test_a_row_carries_its_record_base(self) -> None:
        based = dk_history.Record(
            job_id="00000000000000000005-0123abcd",
            item="/items/Third",
            exit_code=0,
            summary="done",
            started="2026-01-01T00:03:00Z",
            ended="2026-01-01T00:04:00Z",
            record="run-3/record.json",
            record_base="/work",
        )
        dk_history.append(self.state, based)
        (row, *_older) = self.document()["history"]
        self.assertEqual(
            (row["record"], row["record_base"]), ("run-3/record.json", "/work")
        )
        assert_same_shape(
            self, row, app_fixture("status-record-base.json")["history"][0]
        )

    def test_rows_limits_the_history(self) -> None:
        history = self.document(rows=1)["history"]
        self.assertEqual([each["item"] for each in history], ["/items/Second"])
        self.assertEqual(self.document(rows=0)["history"], [])

    def test_the_total_counts_every_record_past_the_rows(self) -> None:
        # The app keeps an opened run's mark until the file no longer holds the run.
        self.assertEqual(self.document(rows=1)["history_total"], 2)

    def test_an_item_whose_newest_run_was_forgotten_is_listed(self) -> None:
        older = dk_history.parse_record(
            _phase_one_line("00000000000000000003-0123abcd", "/items/First")
        )
        newest = dataclasses.replace(older, job_id="00000000000000000004-0123abcd")
        dk_history.append(self.state, older)
        dk_history.append(self.state, newest)
        dk_history.forget(self.state, {newest.job_id})
        document = self.document()
        self.assertEqual(document["cleared_items"], ["/items/First"])
        # The cleared line is no record, and it is not a line skipped either.
        self.assertEqual(document["skipped_history_lines"], 1)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
