"""An action's own `record` and `tracks`: read, refused, listed, and used by the drainer.

A manifest's top-level `record` and `tracks` say where every action's run keeps its record
and how the window reads it. An action that keeps a record of its own (the sample tool's
`sync`, whose record is not album's) names its own rules, which win for that action; the
top-level ones stay the default. These tests hold the manifest's rules for the two
fields, the status document's copy of each action's tracks, and the drainer's use of the
action's own record rule, for a finished run and while it runs.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import (  # noqa: E402 - test data
    RECORD,
    TRACKS,
    action_with,
    phase2_document,
    write_icons,
)
from _dk_seams import (  # noqa: E402 - fakes
    COUNTS_STDOUT,
    FAKE_PYTHON,
    FakeTool,
    counting_clock,
    counting_iso,
)
from _dk_settings_fixtures import FOLDER, TEXT, settings_phase2  # noqa: E402 - test data
from _dk_state import StateCase  # noqa: E402 - a temporary home
from test_dk_drain_stream import StreamCase  # noqa: E402 - the streaming drainer case
import dk_drain  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_actions  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_history  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_manifest_fields  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_running  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_status  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported
import dk_stream  # noqa: E402 - on sys.path once _dk_phase2_fixtures is imported

#: Sync's own record rule: a line naming a folder under the album's `.tool/sync/`.
SYNC_RECORD: dict[str, Any] = {
    "pattern": "^record: (?P<dir>\\.tool/sync/[^/\\s]+)/",
    "file": "record.json",
}
#: Sync's own tracks rule: a flat entry per track.
SYNC_TRACKS: dict[str, Any] = {
    "schema": {"field": "schema", "equals": 1},
    "list": "tracks",
    "name": "path",
    "outcome": "outcome",
    "unreached": "outcome",
    "details": [],
    "look_if_nonempty": [],
    "outcomes": {"timed": "done", "skip": "quiet", "failed": "look"},
    "reasons": [{"path": "reason", "text": "{line}"}],
}


def _with_own(**changes: object) -> dict[str, Any]:
    """The `actions` object whose `sync` has *changes*, its own rules by default."""
    own: dict[str, object] = {
        "record": copy.deepcopy(SYNC_RECORD),
        "tracks": copy.deepcopy(SYNC_TRACKS),
    }
    own.update(changes)
    return action_with("sync", **own)


def _windowless(**changes: object) -> dict[str, Any]:
    """A Phase 2 manifest with *changes* and no `app`, whose icons need no files."""
    return phase2_document(app=None, **changes)


def _parsed(document: dict[str, Any]) -> dk_actions.Action:
    """The `sync` action *document*, an `actions` object, parses to."""
    return dk_actions.parse_actions({"actions": document})["sync"]


def _refused(document: dict[str, Any]) -> str:
    """The message `parse_actions` refuses the `actions` object *document* with."""
    try:
        dk_actions.parse_actions({"actions": document})
    except dk_manifest.ManifestError as error:
        return str(error)
    raise AssertionError(f"not refused: {document!r}")


class ActionRulesTest(unittest.TestCase):
    """The two fields are optional, null reads as left out, and each is checked."""

    def test_an_actions_own_rules_are_read(self) -> None:
        sync = _parsed(_with_own())
        assert sync.record is not None and sync.tracks is not None  # narrows
        self.assertEqual(sync.record.file, "record.json")
        self.assertEqual(sync.record.pattern.pattern, SYNC_RECORD["pattern"])
        self.assertEqual(sync.tracks.outcome_field, "outcome")
        self.assertEqual(sync.tracks.reasons[0].path, "reason")

    def test_left_out_or_null_is_none(self) -> None:
        run = dk_actions.parse_actions({"actions": _with_own()})["run"]
        self.assertEqual((run.record, run.tracks), (None, None))
        for document in (action_with("sync"), _with_own(record=None, tracks=None)):
            sync = _parsed(document)
            self.assertEqual((sync.record, sync.tracks), (None, None))

    def test_a_phase_one_action_has_none(self) -> None:
        fields = {
            "command": ["{python}", "./tool.py", "{item}"],
            "timeout_seconds": 10,
            "summary": {"pattern": "^(?P<n>\\d+)", "sums": {}, "template": "{n}"},
        }
        run = dk_actions.parse_actions(fields)["run"]
        self.assertEqual((run.record, run.tracks), (None, None))

    def test_a_bad_record_is_refused_naming_the_action(self) -> None:
        cases: list[tuple[object, str]] = [
            ({**SYNC_RECORD, "pattern": "("}, "actions.sync.record.pattern does not"),
            (
                {**SYNC_RECORD, "pattern": "^record: (\\S+)/"},
                "actions.sync.record.pattern must hold exactly one group",
            ),
            (
                {**SYNC_RECORD, "extra": 1},
                "actions.sync.record has unknown key(s): extra",
            ),
            ({**SYNC_RECORD, "file": "a/b"}, "actions.sync.record.file must be one"),
            ("record", "actions.sync.record must be a JSON object"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_with_own(record=value)))

    def test_a_bad_tracks_is_refused_naming_the_action(self) -> None:
        cases: list[tuple[object, str]] = [
            (
                {**SYNC_TRACKS, "extra": 1},
                "actions.sync.tracks has unknown key(s): extra",
            ),
            (
                {**SYNC_TRACKS, "list": "not a path"},
                "actions.sync.tracks.list is not a dotted path",
            ),
            (
                {**SYNC_TRACKS, "outcomes": {"timed": "loud"}},
                "actions.sync.tracks.outcomes.timed: tone must be",
            ),
            (
                {k: v for k, v in SYNC_TRACKS.items() if k != "name"},
                "actions.sync.tracks is missing key(s): name",
            ),
            (
                {**SYNC_TRACKS, "notes": {"timed": "a\nb"}},
                "actions.sync.tracks.notes.timed holds a line break",
            ),
            (
                {**SYNC_TRACKS, "details": [["Kind", "a b"]]},
                "actions.sync.tracks.details path is not a dotted path",
            ),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                self.assertIn(message, _refused(_with_own(tracks=value)))

    def test_the_top_level_sections_keep_their_own_labels(self) -> None:
        with self.assertRaisesRegex(
            dk_manifest.ManifestError, "^record has unknown key"
        ):
            dk_manifest.parse_manifest(
                _windowless(record={**RECORD, "extra": 1}), Path("tool")
            )
        with self.assertRaisesRegex(
            dk_manifest.ManifestError, "^tracks.list is not a dotted path"
        ):
            dk_manifest.parse_manifest(
                _windowless(tracks={**TRACKS, "list": "a b"}), Path("tool")
            )


class ManifestRulesForTest(unittest.TestCase):
    """`record_for`: an action's own rule, else the top-level one; `tracks` is its own."""

    def test_the_own_rule_wins_and_the_top_level_is_the_default(self) -> None:
        manifest = dk_manifest.parse_manifest(
            _windowless(actions=_with_own()), Path("tool")
        )
        sync = manifest.actions["sync"]
        self.assertIs(manifest.record_for("sync"), sync.record)
        for name in ("run", "undo", "gone"):
            with self.subTest(action=name):
                self.assertIs(manifest.record_for(name), manifest.record)

    def test_an_action_keeps_its_own_tracks_and_the_others_none(self) -> None:
        manifest = dk_manifest.parse_manifest(
            _windowless(actions=_with_own()), Path("tool")
        )
        self.assertIsNotNone(manifest.actions["sync"].tracks)
        self.assertIsNone(manifest.actions["run"].tracks)
        self.assertIsNotNone(manifest.tracks)

    def test_with_no_top_level_rule_only_the_own_one_reads(self) -> None:
        document = _windowless(actions=_with_own())
        del document["record"], document["tracks"]
        manifest = dk_manifest.parse_manifest(document, Path("tool"))
        self.assertIsNone(manifest.record_for("run"))
        self.assertIsNone(manifest.tracks)
        self.assertIsNotNone(manifest.record_for("sync"))


class OneLineTest(unittest.TestCase):
    """The shared one-line validator the tracks section's texts use."""

    def test_a_line_is_returned_as_given(self) -> None:
        self.assertEqual(dk_manifest_fields.one_line("a line", "label"), "a line")

    def test_a_break_is_refused_naming_the_label(self) -> None:
        with self.assertRaisesRegex(
            dk_manifest_fields.ManifestError, "^label holds a line break$"
        ):
            dk_manifest_fields.one_line("a\nb", "label")


class StatusListsEachActionsTracksTest(StateCase):
    """The status document gives each action's own tracks guide, `null` for none."""

    def setUp(self) -> None:
        super().setUp()
        tool = self.home / "tool" / "dock"
        tool.mkdir(parents=True)
        write_icons(tool)
        document = phase2_document(actions=_with_own())
        path = tool / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        self.state = dk_spool.state_dir(self.manifest.name, self.home)

    def test_each_action_names_its_tracks_or_null(self) -> None:
        built = dk_status.status_document(self.manifest, self.state, 5)
        actions = json.loads(json.dumps(built))["actions"]
        tracks = {each["name"]: each["tracks"] for each in actions}
        self.assertEqual((tracks["run"], tracks["undo"]), (None, None))
        self.assertEqual(tracks["sync"], {"overrides": [], "notes": {}, **SYNC_TRACKS})

    def test_no_action_carries_a_borrowed_note(self) -> None:
        built = dk_status.status_document(self.manifest, self.state, 5)
        for action in json.loads(json.dumps(built))["actions"]:
            self.assertNotIn("borrowed_tracks_note", action)

    def test_the_borrowed_note_is_no_longer_a_field(self) -> None:
        document = action_with("sync", borrowed_tracks_note="Timing the run below.")
        self.assertIn(
            "actions.sync has unknown key(s): borrowed_tracks_note",
            _refused(document),
        )


class DrainUsesTheActionsRuleTest(StreamCase):
    """The drainer stores the record path the job's action's own rule finds."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(phase2_document(actions=_with_own()))

    def queue_sync(self, name: str) -> None:
        """Make *name* and enqueue it for the sync action."""
        item = self.item(name)
        dk_spool.enqueue(
            self.state, [item], counting_clock(self.next_tick()), action="sync"
        )

    def test_a_sync_run_keeps_the_record_its_own_rule_finds(self) -> None:
        self.queue_sync("Album")
        stdout = "backup: .tool/run-1/\nrecord: .tool/sync/run-2/\ntimed 2\n"
        self.tool = FakeTool({"Album": (0, stdout)})
        (record,) = self.drain_with(sync="/fake/sync-python")
        self.assertEqual(record.record, ".tool/sync/run-2/record.json")

    def test_a_running_sync_names_its_record_from_its_own_rule(self) -> None:
        self.queue_sync("Album")
        stdout = "record: .tool/sync/run-2/\ntrack 1 of 2\n"
        self.tool = FakeTool({"Album": (0, stdout)})
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            self.drain_with(sync="/fake/sync-python")
        written = {call.args[1].record for call in write.call_args_list}
        self.assertIn(".tool/sync/run-2/record.json", written)

    def test_a_run_job_keeps_the_top_level_rule(self) -> None:
        self.queue("Album")
        stdout = "record: .tool/sync/run-2/\nbackup: .lyricstool/run-1/\n"
        self.tool = FakeTool({"Album": (0, stdout + COUNTS_STDOUT)})
        (record,) = self.drain_with()
        self.assertEqual(record.record, ".lyricstool/run-1/manifest.json")


def _under(key: object) -> dict[str, Any]:
    """The top-level record rule read under the setting *key*."""
    return {**RECORD, "under_setting": key}


class UnderSettingTest(unittest.TestCase):
    """`record.under_setting` must name a declared folder setting."""

    def parsed(self, document: dict[str, Any]) -> dk_manifest.Manifest:
        """*document*, windowless, parsed against a tool folder that need not exist."""
        return dk_manifest.parse_manifest({**document, "app": None}, Path("tool"))

    def refused(self, document: dict[str, Any]) -> str:
        """The message *document* is refused with."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.parsed(document)
        return str(caught.exception)

    def test_a_folder_setting_is_accepted(self) -> None:
        manifest = self.parsed(settings_phase2(FOLDER, record=_under("work")))
        assert manifest.record is not None  # narrows
        self.assertEqual(manifest.record.under_setting, "work")

    def test_left_out_or_null_is_none(self) -> None:
        for record in (RECORD, {**RECORD, "under_setting": None}):
            with self.subTest(record=record):
                manifest = self.parsed(settings_phase2(FOLDER, record=record))
                assert manifest.record is not None  # narrows
                self.assertIsNone(manifest.record.under_setting)

    def test_an_actions_own_record_may_name_one(self) -> None:
        document = settings_phase2(FOLDER)
        document["actions"]["sync"]["record"] = {**SYNC_RECORD, "under_setting": "work"}
        sync = self.parsed(document).record_for("sync")
        assert sync is not None  # narrows
        self.assertEqual(sync.under_setting, "work")

    def test_a_setting_no_one_declares_is_refused(self) -> None:
        self.assertEqual(
            self.refused(settings_phase2(FOLDER, record=_under("nope"))),
            "record.under_setting names no setting: nope",
        )
        self.assertEqual(
            self.refused(phase2_document(record=_under("work"))),
            "record.under_setting names no setting: work",
        )
        document = settings_phase2(FOLDER)
        document["actions"]["sync"]["record"] = {**SYNC_RECORD, "under_setting": "x"}
        self.assertEqual(
            self.refused(document),
            "actions.sync.record.under_setting names no setting: x",
        )

    def test_a_setting_of_another_kind_is_refused(self) -> None:
        self.assertEqual(
            self.refused(settings_phase2(FOLDER, TEXT, record=_under("prefix"))),
            "record.under_setting names a text setting, not a folder: prefix",
        )

    def test_a_key_that_is_not_text_is_refused(self) -> None:
        for key, why in ((3, "must be a string"), ("", "is empty")):
            with self.subTest(key=key):
                self.assertEqual(
                    self.refused(settings_phase2(FOLDER, record=_under(key))),
                    f"record.under_setting {why}",
                )


class DrainRecordBaseTest(StreamCase):
    """A record read under a setting keeps the folder's real path as its base."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(settings_phase2(FOLDER, record=_under("work")))
        self.work = self.home / "work"
        self.work.mkdir()
        self.tool = FakeTool({"Album": (0, "backup: .lyricstool/run-1/\n")})

    def store(self, folder: Path) -> None:
        """Store *folder* as the work folder setting."""
        dk_spool.make_private_dir(self.state)
        dk_settings_values.write_values(self.state, {"work": str(folder)})

    def test_the_base_reaches_history_running_and_status(self) -> None:
        self.store(self.work)
        self.queue("Album")
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            (record,) = self.drain_with()
        base = str(self.work)
        self.assertEqual(
            (record.record, record.record_base),
            (".lyricstool/run-1/manifest.json", base),
        )
        self.assertEqual(
            {call.args[1].record_base for call in write.call_args_list}, {base}
        )
        (stored,) = dk_history.recent(self.state, 5)
        self.assertEqual(stored, record)
        built = json.loads(
            json.dumps(dk_status.status_document(self.manifest, self.state, 5))
        )
        self.assertEqual(built["history"][0]["record_base"], base)

    def test_a_symlinked_folder_s_base_is_its_real_path(self) -> None:
        link = self.home / "link"
        link.symlink_to(self.work)
        self.store(link)
        self.queue("Album")
        (record,) = self.drain_with()
        self.assertEqual(record.record_base, str(self.work.resolve()))

    def test_a_run_that_names_no_record_keeps_no_base(self) -> None:
        self.store(self.work)
        self.tool = FakeTool({"Album": (0, COUNTS_STDOUT)})
        self.queue("Album")
        (record,) = self.drain_with()
        self.assertEqual((record.record, record.record_base), (None, None))

    def test_a_timed_out_run_keeps_its_base(self) -> None:
        self.store(self.work)
        self.queue("Album")

        def late(
            argv: Sequence[str],
            timeout: float,
            on_start: dk_stream.OnStart,
            on_line: dk_stream.OnLine,
        ) -> dk_stream.StreamedRun:
            on_start(4242)
            on_line("backup: .lyricstool/run-1/")
            raise subprocess.TimeoutExpired(list(argv), timeout)

        seams = dk_drain.Seams(late, self.notifier, counting_clock(), counting_iso())
        (record,) = dk_drain.drain_records(
            self.manifest, self.state, FAKE_PYTHON, seams
        )
        self.assertEqual(record.exit_code, dk_drain.TIMED_OUT_EXIT)
        self.assertEqual(record.record_base, str(self.work))


class FileItemRecordBaseTests(StreamCase):
    """A regular file item's relative record resolves under its parent folder."""

    def setUp(self) -> None:
        super().setUp()
        self.album = self.home / "Album"
        self.album.mkdir()
        self.track = self.album / "01 Song.mp3"
        self.track.write_bytes(b"mp3")
        raw = {
            **phase2_document(),
            "accepts": {"folders": True, "extensions": [".mp3"]},
            "record": RECORD,
        }
        self.manifest = self.load(raw)

    def test_a_file_item_sets_record_base_to_its_parent_folder(self) -> None:
        self.tool = FakeTool(
            {"01 Song.mp3": (0, f"backup: .lyricstool/run-1/\n{COUNTS_STDOUT}")}
        )
        dk_spool.enqueue(self.state, [self.track], counting_clock())
        (record,) = self.drain_with()
        self.assertEqual(record.record, ".lyricstool/run-1/manifest.json")
        self.assertEqual(record.record_base, str(self.album.resolve()))

    def test_a_file_item_without_a_record_keeps_no_base(self) -> None:
        self.tool = FakeTool({"01 Song.mp3": (0, COUNTS_STDOUT)})
        dk_spool.enqueue(self.state, [self.track], counting_clock())
        (record,) = self.drain_with()
        self.assertEqual((record.record, record.record_base), (None, None))


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    unittest.main()
