"""dock_kit.main: every CLI mode and exit code, against fake seams and a temporary home.

No test here starts a tool, posts a notification or touches the real home: each run
passes ``home=`` a temporary folder and ``seams=`` fakes (see ``_dk_seams``). The one run
with the real seams is ``--mode status``, which uses none of them.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import (  # noqa: E402 - puts the kit and its siblings on sys.path
    COUNTS_STDOUT,
    COUNTS_SUMMARY,
    FakeNotifier,
    FakeTool,
    fake_seams,
    write_manifest,
)
from _dk_state import StateCase  # noqa: E402 - a temporary home
import dock_kit  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_quick_action  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stop  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported

_PROG = "example-entry"
#: A stand-in shell variable holding a credential: never baked into the Quick Action.
_SECRET_NAME = "EXAMPLE_TOOL_TOKEN"
_SECRET_VALUE = "not-a-real-token-0000"
# The exact closing line every install or reinstall of the Quick Action prints (N5),
# typed out here so a change to its wording is a deliberate test edit.
_RELAUNCH = (
    "Relaunch Finder to see the menu image: hold Option, right-click Finder in the"
    " Dock, and choose Relaunch."
)


class CliCase(StateCase):
    """A temporary home, the sample manifest, an entry file, and fresh fakes."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.object(dk_spool, "is_win32", return_value=False))
        self.manifest_path = write_manifest(self.home / "tool" / "dock")
        self.entry = self.home / "tool" / "entry.py"
        self.entry.write_text("", encoding="utf-8", newline="\n")
        self.tool = FakeTool()
        self.notifier = FakeNotifier()
        manifest = dk_manifest.load_manifest(self.manifest_path)
        self.kit_state = dk_spool.state_dir(manifest.name, self.home)
        self.out = ""
        self.err = ""

    def run_cli(
        self,
        *argv: str,
        seams: dk_drain.Seams | None = None,
        stop_seams: dk_stop.StopSeams | None = None,
    ) -> int:
        """Run main with *argv*, keeping its stdout and stderr in self.out / self.err."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dock_kit.main(
                list(argv),
                prog=_PROG,
                manifest=self.manifest_path,
                entry=self.entry,
                home=self.home,
                seams=seams or fake_seams(self.tool, self.notifier),
                stop_seams=stop_seams,
            )
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def usage_error(self, *argv: str) -> str:
        """The stderr of a run argparse refuses, after checking it exits 2."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            dock_kit.main(
                list(argv), prog=_PROG, manifest=self.manifest_path, entry=self.entry
            )
        self.assertEqual(caught.exception.code, 2)
        return err.getvalue()

    def history(self) -> list[dk_history.Record]:
        """Every record in the history, oldest first."""
        return dk_history.recent(self.kit_state, 100)


class EnqueueModeTest(CliCase):
    """--mode enqueue queues what the tool takes and refuses the rest, per item."""

    def test_accepted_items_are_queued_and_not_run(self) -> None:
        one, two = self.item("One"), self.item("Two")
        code = self.run_cli("--mode", "enqueue", "--items", str(one), str(two))
        self.assertEqual(code, 0)
        self.assertEqual(len(dk_spool.pending_names(self.kit_state)), 2)
        self.assertEqual(self.tool.calls, [])
        self.assertIn("queued 2 items", self.out)

    def test_a_refused_item_is_reported_counted_and_notified(self) -> None:
        stray = self.items / "notes.txt"
        stray.write_text("x", encoding="utf-8", newline="\n")
        album = self.item("Album")
        code = self.run_cli("--mode", "enqueue", "--items", str(stray), str(album))
        self.assertEqual(code, 1)
        self.assertEqual(len(dk_spool.pending_names(self.kit_state)), 1)
        self.assertIn(f"refused {stray}: this tool takes folders, not files", self.err)
        self.assertIn("queued 1 item, refused 1", self.out)
        self.assertEqual(
            self.notifier.posted,
            [("notes.txt", "refused: this tool takes folders, not files")],
        )

    def test_an_unreadable_item_is_a_counted_refusal(self) -> None:
        locked, opened = self.item("Locked"), self.item("Open")
        real_is_dir = Path.is_dir

        def is_dir(path: Path) -> bool:
            if path.name == "Locked":
                raise PermissionError(13, "Permission denied")
            return real_is_dir(path)

        with mock.patch.object(Path, "is_dir", autospec=True, side_effect=is_dir):
            code = self.run_cli(
                "--mode", "enqueue", "--items", str(locked), str(opened)
            )
        self.assertEqual(code, 1)
        self.assertIn(
            f"refused {locked}: it cannot be read: Permission denied", self.err
        )
        self.assertEqual(len(dk_spool.pending_names(self.kit_state)), 1)
        self.assertIn("queued 1 item, refused 1", self.out)

    def test_items_are_required_for_an_enqueueing_mode(self) -> None:
        for mode in ("enqueue", "enqueue-and-drain"):
            with self.subTest(mode=mode):
                self.assertIn("--items", self.usage_error("--mode", mode))

    def test_items_are_refused_for_any_other_mode(self) -> None:
        album = str(self.item("Album"))
        self.assertIn("--items", self.usage_error("--mode", "drain", "--items", album))


class DrainModeTest(CliCase):
    """--mode drain runs the queue and exits 1 when any item failed."""

    def queue(self, *names: str) -> None:
        """Queue one item folder per name through the CLI."""
        paths = [str(self.item(name)) for name in names]
        self.assertEqual(self.run_cli("--mode", "enqueue", "--items", *paths), 0)

    def test_the_queue_runs_and_each_item_is_printed(self) -> None:
        self.queue("One", "Two")
        self.assertEqual(self.run_cli("--mode", "drain"), 0)
        self.assertEqual(self.tool.items(), ["One", "Two"])
        self.assertIn(f"One: {COUNTS_SUMMARY}", self.out)
        self.assertIn("ran 2 items", self.out)

    def test_a_failed_item_exits_one(self) -> None:
        self.tool = FakeTool({"Bad": (4, COUNTS_STDOUT)})
        self.queue("Bad", "Good")
        self.assertEqual(self.run_cli("--mode", "drain"), 1)
        self.assertIn("ran 2 items, 1 failed", self.out)

    def test_a_stopped_queue_prints_what_ran_and_exits_two(self) -> None:
        self.queue("First", "Second")
        real_append = dk_history.append
        calls: list[dk_history.Record] = []

        def append_once(state: Path, record: dk_history.Record) -> None:
            calls.append(record)
            if len(calls) > 1:
                raise OSError(28, "No space left on device")
            real_append(state, record)

        with mock.patch.object(dk_history, "append", side_effect=append_once):
            self.assertEqual(self.run_cli("--mode", "drain"), 2)
        self.assertIn(f"First: {COUNTS_SUMMARY}", self.out)
        self.assertIn("ran 1 item", self.out)
        self.assertIn("could not run: queue stopped: OSError", self.err)

    def test_an_empty_queue_exits_zero(self) -> None:
        self.assertEqual(self.run_cli("--mode", "drain"), 0)
        self.assertIn("ran 0 items", self.out)

    def test_a_stranded_job_is_printed_as_stopped_and_shown_by_status(self) -> None:
        self.queue("Stopped")
        (job,) = dk_spool.pending(self.kit_state)
        dk_spool.claim(job)
        self.assertEqual(self.run_cli("--mode", "drain"), 1)
        self.assertEqual(self.tool.calls, [])
        self.assertIn("Stopped: stopped before it finished", self.out)
        self.assertEqual(self.run_cli("--mode", "status"), 0)
        self.assertIn("Stopped  exit -4  stopped before it finished", self.out)


class EnqueueAndDrainModeTest(CliCase):
    """--mode enqueue-and-drain, which the Quick Action calls, does both in turn."""

    def test_dropped_items_are_run(self) -> None:
        album = self.item("Album")
        code = self.run_cli("--mode", "enqueue-and-drain", "--items", str(album))
        self.assertEqual(code, 0)
        self.assertEqual(self.tool.items(), ["Album"])
        self.assertEqual(self.notifier.posted, [])
        self.assertEqual(self.history()[0].item, str(album))

    def test_a_refusal_exits_one_even_when_every_run_passed(self) -> None:
        stray = self.items / "notes.txt"
        stray.write_text("x", encoding="utf-8", newline="\n")
        album = self.item("Album")
        code = self.run_cli(
            "--mode", "enqueue-and-drain", "--items", str(stray), str(album)
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.tool.items(), ["Album"])

    def test_a_failed_run_exits_one(self) -> None:
        self.tool = FakeTool({"Album": (1, "")})
        album = self.item("Album")
        code = self.run_cli("--mode", "enqueue-and-drain", "--items", str(album))
        self.assertEqual(code, 1)


class StatusModeTest(CliCase):
    """--mode status reports the queue, the drainer and the newest history rows."""

    def test_a_fresh_home_has_nothing(self) -> None:
        self.assertEqual(self.run_cli("--mode", "status"), 0)
        self.assertIn("pending: 0", self.out)
        self.assertIn("drainer: not running", self.out)
        self.assertIn("history: none yet", self.out)
        self.assertFalse(self.kit_state.exists())

    def test_the_real_seams_are_not_needed_for_status(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dock_kit.main(
                ["--mode", "status"],
                manifest=self.manifest_path,
                entry=self.entry,
                home=self.home,
            )
        self.assertEqual(code, 0)
        self.assertIn("pending: 0", out.getvalue())

    def test_pending_and_a_running_drainer_are_shown(self) -> None:
        album = self.item("Album")
        self.run_cli("--mode", "enqueue", "--items", str(album))
        held = run_lock.acquire(dk_drain.lock_path(self.kit_state), private=True)
        assert held is not None
        self.addCleanup(held.release)
        self.assertEqual(self.run_cli("--mode", "status"), 0)
        self.assertIn("pending: 1", self.out)
        self.assertIn("drainer: running", self.out)

    def test_the_newest_rows_come_first_and_are_limited(self) -> None:
        names = [f"Album {n}" for n in range(7)]
        paths = [str(self.item(name)) for name in names]
        self.run_cli("--mode", "enqueue-and-drain", "--items", *paths)
        self.assertEqual(self.run_cli("--mode", "status"), 0)
        rows = [line for line in self.out.splitlines() if "Album" in line]
        self.assertEqual(len(rows), 5)
        self.assertIn("Album 6", rows[0])
        self.assertIn("Album 2", rows[-1])
        self.assertIn(f"exit 0  {COUNTS_SUMMARY}", rows[0])
        self.run_cli("--mode", "status", "--rows", "2")
        self.assertEqual(len([ln for ln in self.out.splitlines() if "Album" in ln]), 2)

    def test_a_negative_row_count_is_a_usage_error(self) -> None:
        for value in ("-1", "two"):
            with self.subTest(rows=value):
                error = self.usage_error("--mode", "status", "--rows", value)
                self.assertIn("--rows", error)

    def test_unreadable_history_lines_are_counted(self) -> None:
        dk_spool.make_private_dir(self.kit_state)
        (self.kit_state / dk_history.HISTORY_NAME).write_bytes(b"torn\n")
        self.assertEqual(self.run_cli("--mode", "status"), 0)
        self.assertIn("1 history line was not a record", self.out)


class QuickActionModeTest(CliCase):
    """--mode install-quick-action and uninstall-quick-action, under a temporary home."""

    def test_install_bakes_this_interpreter_the_entry_and_path_only(self) -> None:
        # A credential in the installing shell must never be written into ~/Library.
        shell = {"PATH": "/opt/brew bin:/usr/bin", _SECRET_NAME: _SECRET_VALUE}
        with mock.patch.dict(os.environ, shell):
            self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        manifest = dk_manifest.load_manifest(self.manifest_path)
        bundle = dk_quick_action.workflow_path(manifest, self.home)
        expected = dk_quick_action.build_workflow(
            manifest,
            [sys.executable, str(self.entry.resolve())],
            path_env="/opt/brew bin:/usr/bin",
        )
        for name, data in expected.items():
            with self.subTest(file=name):
                written = (bundle / name).read_bytes()
                self.assertEqual(written, data)
                self.assertNotIn(_SECRET_VALUE.encode(), written)
                self.assertNotIn(_SECRET_NAME.encode(), written)
        self.assertEqual(
            self.out.splitlines(),
            [f"installed {bundle}", dk_quick_action.enable_hint(manifest), _RELAUNCH],
        )

    def test_a_reinstall_also_says_to_relaunch_finder(self) -> None:
        # Finder keeps showing the old menu image until it is relaunched (N5).
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        self.assertEqual(self.out.splitlines()[-1], _RELAUNCH)

    def test_install_without_a_path_bakes_none(self) -> None:
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(self.run_cli("--mode", "install-quick-action"), 0)
        manifest = dk_manifest.load_manifest(self.manifest_path)
        bundle = dk_quick_action.workflow_path(manifest, self.home)
        expected = dk_quick_action.build_workflow(
            manifest, [sys.executable, str(self.entry.resolve())]
        )
        for name, data in expected.items():
            with self.subTest(file=name):
                self.assertEqual((bundle / name).read_bytes(), data)

    def test_uninstall_removes_it_then_finds_nothing(self) -> None:
        self.run_cli("--mode", "install-quick-action")
        self.assertEqual(self.run_cli("--mode", "uninstall-quick-action"), 0)
        self.assertIn("removed", self.out)
        self.assertEqual(self.run_cli("--mode", "uninstall-quick-action"), 0)
        self.assertIn("nothing installed", self.out)
        self.assertNotIn(_RELAUNCH, self.out)

    def test_a_foreign_bundle_cannot_be_replaced(self) -> None:
        manifest = dk_manifest.load_manifest(self.manifest_path)
        dk_quick_action.workflow_path(manifest, self.home).mkdir(parents=True)
        self.assertEqual(self.run_cli("--mode", "install-quick-action"), 2)
        self.assertIn("could not run", self.err)
        self.assertNotIn(_RELAUNCH, self.out)


class CouldNotRunTest(CliCase):
    """Exit 2 when the kit cannot run at all, with the reason on stderr."""

    def test_a_bad_manifest(self) -> None:
        self.manifest_path.write_text("{}", encoding="utf-8", newline="\n")
        self.assertEqual(self.run_cli("--mode", "status"), 2)
        self.assertIn("could not run", self.err)

    def test_an_unwritable_state_folder(self) -> None:
        (self.home / "Library").write_text(
            "not a folder", encoding="utf-8", newline="\n"
        )
        album = self.item("Album")
        self.assertEqual(self.run_cli("--mode", "enqueue", "--items", str(album)), 2)
        self.assertIn("could not run", self.err)


class HelpTest(CliCase):
    """--help shows defaults, the modes, and the prerequisites."""

    def help_text(self) -> str:
        """The --help output."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            dock_kit.main(
                ["--help"], prog=_PROG, manifest=self.manifest_path, entry=self.entry
            )
        return out.getvalue()

    def test_help_shows_defaults_modes_and_prerequisites(self) -> None:
        text = self.help_text()
        self.assertIn(f"usage: {_PROG}", text)
        self.assertIn("(default: 5)", text)
        self.assertNotIn("(default: None)", text)
        self.assertIn("enqueue-and-drain", text)
        self.assertIn("Prerequisites", text)

    def test_the_real_seams_are_the_real_functions(self) -> None:
        seams = dock_kit.real_seams()
        self.assertIs(seams.run_item, dk_drain.real_run_item)
        self.assertIs(seams.now_iso, dk_drain.utc_now_iso)
        self.assertIs(seams.acquire, dk_drain.acquire_private)

    def test_the_parser_lists_every_mode(self) -> None:
        self.assertEqual(
            dock_kit.MODES,
            (
                "enqueue",
                "drain",
                "enqueue-and-drain",
                "status",
                "stop",
                "remove",
                "forget",
                "install-quick-action",
                "uninstall-quick-action",
                "install-app",
                "uninstall-app",
                "status-app",
                "build-portable",
            ),
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
