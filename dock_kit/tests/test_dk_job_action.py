"""dk_spool and dk_drain: a job names its action, and a waiting job can be removed.

A job file is ``{"item": ..., "action": ...}``; one written before actions existed holds
the item alone and means the `run` action. The drainer runs the action a job names, and
records a job naming an action its manifest lacks as refused, never as a crash. Every
state folder is made under a temporary folder (see ``_dk_state``), never under the real
home, and no test starts a tool or posts a notification (see ``_dk_seams``).
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import FAKE_PYTHON, counting_clock  # noqa: E402 - puts src/ on sys.path
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_argv  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

_JOB_ID = "00000000000000000042-0123abcd"


class PlantCase(StateCase):
    """A state case that can plant a file of its own in pending/."""

    def plant(self, name: str, raw: bytes) -> Path:
        """Write *raw* as pending/*name* beside the real jobs."""
        path = self.state / "pending" / name
        path.write_bytes(raw)
        return path

    def rejected(self, name: str) -> Path:
        """The one rejected/ entry moved from pending/*name*."""
        entries = (self.state / "rejected").iterdir()
        (found,) = [p for p in entries if p.name.rsplit(".", 1)[0] == name]
        return found


class JobActionTests(PlantCase):
    """enqueue writes the action; a listing reads it, or `run` for an older file."""

    def test_an_action_round_trips(self) -> None:
        (job,) = dk_spool.enqueue(
            self.state, [self.item("a")], counting_clock(), action="sync"
        )
        self.assertEqual(job.action, "sync")
        self.assertEqual(
            json.loads(job.path.read_bytes()), {"item": str(job.item), "action": "sync"}
        )
        self.assertEqual(dk_spool.pending(self.state), [job])

    def test_the_default_action_is_run(self) -> None:
        (job,) = dk_spool.enqueue(self.state, [self.item("a")], counting_clock())
        self.assertEqual(job.action, dk_actions.RUN)
        self.assertEqual(json.loads(job.path.read_bytes())["action"], dk_actions.RUN)

    def test_an_item_only_file_lists_as_run(self) -> None:
        dk_spool.enqueue(self.state, [], counting_clock())
        item = Path("/a/b").resolve()
        path = self.plant(f"{_JOB_ID}.json", json.dumps({"item": str(item)}).encode())
        self.assertEqual(
            dk_spool.pending(self.state),
            [dk_spool.Job(_JOB_ID, item, path, dk_actions.RUN)],
        )

    def test_an_action_that_is_not_a_string_is_rejected(self) -> None:
        dk_spool.enqueue(self.state, [], counting_clock())
        for index, action in enumerate((3, None, ["run"], {"a": 1}, True)):
            name = f"{index:020d}-0123abcd.json"
            raw = json.dumps({"item": "/a", "action": action}).encode()
            with self.subTest(action=action):
                self.plant(name, raw)
                self.assertEqual(dk_spool.pending(self.state), [])
                self.assertEqual(self.rejected(name).read_bytes(), raw)

    def test_another_extra_key_is_still_rejected(self) -> None:
        with self.assertRaisesRegex(dk_spool.JobError, "item, and optionally action"):
            dk_spool.parse_job(
                Path("/state/pending") / f"{_JOB_ID}.json",
                b'{"item": "/a", "action": "run", "x": 1}',
            )

    def test_a_job_over_the_size_cap_is_never_written(self) -> None:
        # Many short parts, so no single name passes the file system's limit.
        long_item = Path("/no-such-folder") / ("a/" * dk_spool.MAX_JOB_BYTES)
        with self.assertRaisesRegex(ValueError, "larger than"):
            dk_spool.enqueue(self.state, [long_item], counting_clock())
        self.assertEqual(dk_spool.pending_names(self.state), [])


#: Names outside the action-name rule: too long, uppercase, a leading digit, a newline.
_BAD_NAMES = ("a" * 33, "Run", "1run", "run\n", "\nrun", "", "-run")
#: The longest name the rule allows.
_LONGEST_NAME = "a" * 32


class ActionNameTests(PlantCase):
    """A job's action is held to the manifest's action-name rule, on both sides."""

    def test_the_rule_is_a_full_match(self) -> None:
        for name in _BAD_NAMES:
            with self.subTest(name=name):
                self.assertIsNone(dk_actions.ACTION_NAME_PATTERN.match(name))
        self.assertIsNotNone(dk_actions.ACTION_NAME_PATTERN.match(_LONGEST_NAME))

    def test_a_listing_rejects_a_bad_name(self) -> None:
        dk_spool.enqueue(self.state, [], counting_clock())
        for index, action in enumerate(_BAD_NAMES):
            name = f"{index:020d}-0123abcd.json"
            raw = json.dumps({"item": "/a", "action": action}).encode()
            with self.subTest(action=action):
                self.plant(name, raw)
                self.assertEqual(dk_spool.pending(self.state), [])
                self.assertEqual(self.rejected(name).read_bytes(), raw)

    def test_enqueue_refuses_a_bad_name_before_writing(self) -> None:
        item = self.item("a")
        for action in _BAD_NAMES:
            with (
                self.subTest(action=action),
                self.assertRaisesRegex(ValueError, "not an action name"),
            ):
                dk_spool.enqueue(self.state, [item], counting_clock(), action=action)
        self.assertEqual(dk_spool.pending_names(self.state), [])

    def test_the_longest_name_is_queued_and_listed(self) -> None:
        (job,) = dk_spool.enqueue(
            self.state, [self.item("a")], counting_clock(), action=_LONGEST_NAME
        )
        self.assertEqual(job.action, _LONGEST_NAME)
        self.assertEqual(dk_spool.pending(self.state), [job])


class RemoveWaitingTests(PlantCase):
    """remove_waiting removes a pending job only; it never touches a claimed one."""

    def test_a_pending_job_is_removed(self) -> None:
        first, second = dk_spool.enqueue(
            self.state, [self.item("a"), self.item("b")], counting_clock()
        )
        self.assertTrue(dk_spool.remove_waiting(self.state, first.job_id))
        self.assertFalse(first.path.exists())
        self.assertEqual(dk_spool.pending(self.state), [second])

    def test_a_claimed_job_is_left_running(self) -> None:
        (job,) = dk_spool.enqueue(self.state, [self.item("a")], counting_clock())
        claimed = dk_spool.claim(job)
        self.assertFalse(dk_spool.remove_waiting(self.state, job.job_id))
        self.assertTrue(claimed.path.exists())

    def test_an_unknown_id_gives_false(self) -> None:
        self.assertFalse(dk_spool.remove_waiting(self.state, _JOB_ID))
        dk_spool.enqueue(self.state, [], counting_clock())
        self.assertFalse(dk_spool.remove_waiting(self.state, _JOB_ID))

    def test_a_malformed_id_is_refused_before_the_disk(self) -> None:
        bad_ids = (
            "",
            "../pending/x",
            f"{_JOB_ID}.json",
            f"{_JOB_ID}\n",
            _JOB_ID.upper(),
            "٠" * 20 + "-0123abcd",
        )
        for job_id in bad_ids:
            with (
                self.subTest(job_id=job_id),
                mock.patch.object(dk_spool.os, "unlink") as unlink,
                mock.patch.object(Path, "unlink") as path_unlink,
                self.assertRaises(ValueError),
            ):
                dk_spool.remove_waiting(self.state, job_id)
            unlink.assert_not_called()
            path_unlink.assert_not_called()
        self.assertFalse(self.state.exists())


class DrainActionTests(DrainCase):
    """The drainer runs the action a job names, and refuses one its manifest lacks."""

    def queue_action(self, name: str, action: str) -> Path:
        """Make the item folder *name* and enqueue it for *action*."""
        item = self.item(name)
        dk_spool.enqueue(
            self.state, [item], counting_clock(self.next_tick()), action=action
        )
        return item

    def test_an_undeclared_action_is_refused_and_the_queue_goes_on(self) -> None:
        self.queue_action("Album One", "sync")
        (second,) = self.queue("Album Two")
        refused, ran = self.drain()
        self.assertEqual(refused.exit_code, dk_drain.REFUSED_EXIT)
        self.assertEqual(refused.summary, "refused: no action sync")
        self.assertEqual(refused.action, "sync")
        self.assertEqual(ran.action, dk_actions.RUN)
        self.assertEqual(self.tool.items(), ["Album Two"])
        self.assertEqual(self.notifier.posted[0], ("Album One", refused.summary))
        self.assertEqual(self.history(), [refused, ran])
        self.assertEqual(list((self.state / "running").iterdir()), [])

    def test_a_declared_action_runs_its_own_command(self) -> None:
        item = self.queue_action("Album", dk_actions.UNDO)
        (record,) = self.drain()
        undo = self.manifest.actions[dk_actions.UNDO]
        argv = dk_argv.action_argv(
            undo, self.manifest.tool_dir, item, {"": FAKE_PYTHON}
        )
        self.assertEqual(self.tool.calls, [(argv, undo.timeout_seconds)])
        self.assertEqual(record.action, dk_actions.UNDO)
        # The undo action has no summary rule, so the run renders plainly.
        self.assertEqual(record.summary, "finished (exit 0)")

    def test_a_stranded_job_keeps_its_action(self) -> None:
        self.queue_action("Album", "sync")
        (job,) = dk_spool.pending(self.state)
        dk_spool.claim(job)
        (record,) = self.drain()
        self.assertEqual(record.exit_code, dk_drain.STOPPED_EXIT)
        self.assertEqual(record.action, "sync")


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
