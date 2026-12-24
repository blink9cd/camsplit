"""Enqueueing through the CLI when a dropped folder is expanded, and the large-drop question.

Every run passes ``home=`` a temporary folder and fake seams (``_dk_seams``), so no test
shows a dialog, posts a notification, or touches the real home.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import fake_seams, write_manifest  # noqa: E402
from _dk_settings_fixtures import FOLDER  # noqa: E402 - shared declarations
from test_dk_cli_modes import ModesCase  # noqa: E402 - the modes case: a home and fakes
import dk_enqueue  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_expand  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dock_kit  # noqa: E402 - on sys.path once _dk_seams is imported


class ExpandTest(ModesCase):
    """accepts.expand: a dropped folder queues each matching file directly inside it."""

    def setUp(self) -> None:
        super().setUp()
        accepts = {"folders": True, "extensions": [".mov", ".mp4"], "expand": "files"}
        write_manifest(self.manifest_path.parent, accepts=accepts)

    def tapes(self, name: str, *files: str) -> Path:
        """Make item folder *name* holding empty *files*; its path."""
        folder = self.item(name)
        for file in files:
            (folder / file).write_bytes(b"")
        return folder

    def queued_items(self) -> list[Path]:
        """The pending jobs' items, oldest first."""
        return [
            job.item for job in dk_spool.pending(self.kit_state) if job.item is not None
        ]

    def test_each_matching_file_is_queued_by_name(self) -> None:
        folder = self.tapes("Tapes", "b.mov", "a.mp4", "notes.txt", ".c.mov")
        code = self.run_modes("--mode", "enqueue", "--items", str(folder))
        self.assertEqual(code, 0)
        resolved = folder.resolve()
        self.assertEqual(self.queued_items(), [resolved / "a.mp4", resolved / "b.mov"])
        self.assertEqual(self.out, "queued 2 items\n")

    def test_a_file_dropped_beside_a_folder_is_queued_in_drop_order(self) -> None:
        loose = self.items / "loose.mov"
        loose.write_bytes(b"")
        folder = self.tapes("Tapes", "a.mov")
        code = self.run_modes("--mode", "enqueue", "--items", str(loose), str(folder))
        self.assertEqual(code, 0)
        self.assertEqual(
            self.queued_items(), [loose.resolve(), folder.resolve() / "a.mov"]
        )
        self.assertIn("queued 2 items", self.out)

    def test_an_empty_folder_says_so_and_queues_nothing(self) -> None:
        bare = self.tapes("Bare", "notes.txt")
        full = self.tapes("Full", "a.mov")
        code = self.run_modes("--mode", "enqueue", "--items", str(bare), str(full))
        self.assertEqual(code, 0)
        self.assertEqual(self.queued_items(), [full.resolve() / "a.mov"])
        self.assertIn(
            f"nothing to queue in {bare}: no .mov or .mp4 file directly inside",
            self.err,
        )
        self.assertEqual(
            self.notifier.posted,
            [("Bare", "nothing to queue: no matching file inside")],
        )
        self.assertEqual(self.out, "queued 1 item\n")

    def test_a_folder_that_cannot_be_listed_is_refused(self) -> None:
        locked = self.tapes("Locked", "a.mov")
        opened = self.tapes("Open", "b.mov")
        real_iterdir = Path.iterdir

        def iterdir(path: Path) -> object:
            if path.name == "Locked":
                raise PermissionError(13, "Permission denied")
            return real_iterdir(path)

        with mock.patch.object(Path, "iterdir", autospec=True, side_effect=iterdir):
            code = self.run_modes(
                "--mode", "enqueue", "--items", str(locked), str(opened)
            )
        self.assertEqual(code, 1)
        self.assertEqual(self.queued_items(), [opened.resolve() / "b.mov"])
        self.assertIn(
            f"refused {locked}: it cannot be read: Permission denied", self.err
        )
        self.assertEqual(
            self.notifier.posted,
            [("Locked", "refused: it cannot be read: Permission denied")],
        )
        self.assertIn("queued 1 item, refused 1", self.out)

    def test_a_folder_past_the_expand_cap_is_refused(self) -> None:
        many = self.tapes("Many", "a.mov", "b.mov", "c.mov")
        small = self.tapes("Small", "d.mov")
        with mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 2):
            code = self.run_modes("--mode", "enqueue", "--items", str(many), str(small))
        self.assertEqual(code, 1)
        self.assertEqual(self.queued_items(), [small.resolve() / "d.mov"])
        self.assertIn(f"refused {many}: it holds more than 2 matching files", self.err)
        self.assertIn("queued 1 item, refused 1", self.out)

    def test_without_expand_the_folder_itself_is_queued(self) -> None:
        accepts = {"folders": True, "extensions": [".mov"]}
        write_manifest(self.manifest_path.parent, accepts=accepts)
        folder = self.tapes("Tapes", "a.mov", "b.mov")
        self.assertEqual(self.run_modes("--mode", "enqueue", "--items", str(folder)), 0)
        self.assertEqual(self.queued_items(), [folder.resolve()])
        self.assertIn("queued 1 item", self.out)

    def test_only_run_expands_so_a_row_action_keeps_its_item(self) -> None:
        folder = self.tapes("Tapes", "a.mov", "b.mov")
        code = self.run_modes(
            "--mode", "enqueue", "--action", "undo", "--items", str(folder)
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.queued_items(), [folder.resolve()])

    def test_a_folder_and_a_file_inside_it_queue_that_file_once(self) -> None:
        folder = self.tapes("Tapes", "a.mov", "b.mov")
        inside = folder / "b.mov"
        self.run_modes("--mode", "enqueue", "--items", str(inside), str(folder))
        resolved = folder.resolve()
        self.assertEqual(self.queued_items(), [resolved / "b.mov", resolved / "a.mov"])

    def test_a_folder_inside_that_cannot_be_read_is_named_not_refused(self) -> None:
        accepts = {"folders": True, "extensions": [".mov"], "expand": "files-recursive"}
        write_manifest(self.manifest_path.parent, accepts=accepts)
        folder = self.tapes("Tapes", "a.mov")
        found = dk_expand.Expanded([folder / "a.mov"], [], ["Locked", "Shut"])
        with mock.patch.object(dk_expand, "expand_items", return_value=found):
            code = self.run_modes("--mode", "enqueue", "--items", str(folder))
        self.assertEqual(code, 0)
        self.assertIn(f"skipped Locked in {folder}: it cannot be read", self.err)
        self.assertEqual(
            self.notifier.posted,
            [("Tapes", "skipped 2 folders inside that cannot be read")],
        )


class AskTest(ModesCase):
    """A dropped folder that would queue more than ASK_ABOVE jobs asks first."""

    def setUp(self) -> None:
        super().setUp()
        accepts = {"folders": True, "extensions": [".mov"], "expand": "files"}
        write_manifest(self.manifest_path.parent, accepts=accepts)
        self.enterContext(mock.patch.object(dk_enqueue, "ASK_ABOVE", 2))
        self.asked: list[tuple[str, str]] = []

    def tapes(self, name: str, count: int) -> Path:
        """Make item folder *name* holding *count* tapes; its path."""
        folder = self.item(name)
        for number in range(count):
            (folder / f"{number}.mov").write_bytes(b"")
        return folder

    def drop(self, *items: Path, answer: int = 0, options: Sequence[str] = ()) -> int:
        """Enqueue *items*, the dialog answering with exit code *answer*."""

        def ask(argv: Sequence[str]) -> int:
            self.asked.append((argv[-2], argv[-1]))
            return answer

        seams = dataclasses.replace(fake_seams(self.tool, self.notifier), ask=ask)
        paths = [str(item) for item in items]
        return self.run_modes(
            "--mode", "enqueue", *options, "--items", *paths, seams=seams
        )

    def waiting(self) -> int:
        """How many jobs wait in the queue."""
        return len(dk_spool.pending_names(self.kit_state))

    def test_at_the_threshold_nothing_is_asked(self) -> None:
        self.assertEqual(self.drop(self.tapes("Two", 2)), 0)
        self.assertEqual((self.asked, self.waiting()), ([], 2))

    def test_above_it_yes_queues_them_all(self) -> None:
        self.assertEqual(self.drop(self.tapes("Three", 3)), 0)
        self.assertEqual(self.asked, [("Find lyrics", "Queue 3 files from Three?")])
        self.assertEqual(self.waiting(), 3)

    def test_no_queues_nothing_at_all(self) -> None:
        loose = self.items / "loose.mov"
        loose.write_bytes(b"")
        code = self.drop(loose, self.tapes("Three", 3), answer=1)
        self.assertEqual(code, 1)
        self.assertEqual(self.waiting(), 0)
        self.assertEqual(
            self.asked, [("Find lyrics", "Queue 4 files from 2 dropped items?")]
        )
        self.assertIn(
            "refused: 4 files were not confirmed (--yes queues without asking)",
            self.err,
        )
        self.assertIn("queued 0 items, refused 2", self.out)
        # The dialog may have closed unanswered, so the drop never just disappears.
        self.assertEqual(
            self.notifier.posted, [("Find lyrics", "not queued: 4 files not confirmed")]
        )

    def test_yes_is_never_asked(self) -> None:
        self.assertEqual(self.drop(self.tapes("Three", 3), options=("--yes",)), 0)
        self.assertEqual((self.asked, self.waiting()), ([], 3))

    def test_many_dropped_files_are_a_choice_already_made(self) -> None:
        folder = self.tapes("Three", 3)
        self.assertEqual(self.drop(*sorted(folder.iterdir())), 0)
        self.assertEqual((self.asked, self.waiting()), ([], 3))

    def test_dropped_files_do_not_count_toward_the_question(self) -> None:
        loose = sorted(self.tapes("Loose", 3).iterdir())
        self.assertEqual(
            self.drop(*loose, self.tapes("Two", 2), self.tapes("No", 0)), 0
        )
        self.assertEqual((self.asked, self.waiting()), ([], 5))

    def test_two_names_for_one_file_queue_it_once(self) -> None:
        folder = self.tapes("One", 1)
        (folder / "again.mov").symlink_to(folder / "0.mov")
        self.assertEqual(self.drop(folder), 0)
        self.assertEqual(self.waiting(), 1)

    def test_yes_is_refused_beside_another_mode(self) -> None:
        self.assertIn("--yes", self.usage_error("--mode", "status", "--yes"))


class AlbumsModeTest(ModesCase):
    """expand: albums asks the finder main was given, under the library setting."""

    def setUp(self) -> None:
        super().setUp()
        self.found: list[str] = ["One", "Two"]
        self.libraries: list[Path | None] = []

    def write(self, **changes: object) -> None:
        """Write the albums manifest, declaring a folder setting named `work`."""
        accepts = {
            "folders": True,
            "extensions": [],
            "expand": "albums",
            "album_extensions": [".mp3"],
        }
        write_manifest(
            self.manifest_path.parent,
            accepts=accepts | changes,
            settings=[FOLDER],
            command=["{python}", "./tool.py", "--item", "{item}", "{settings}"],
        )

    def finder(
        self,
        folder: Path,
        _suffixes: Sequence[str],
        library: Path | None,
        _on_skip: Callable[[str], None],
    ) -> list[Path]:
        """Record the library named, and answer with ``self.found`` under *folder*."""
        self.libraries.append(library)
        return [folder / name for name in self.found]

    def drop(self, *items: Path) -> int:
        """Enqueue *items* through main with the finder."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dock_kit.main(
                ["--mode", "enqueue", "--items", *map(str, items)],
                manifest=self.manifest_path,
                entry=self.entry,
                home=self.home,
                seams=fake_seams(self.tool, self.notifier),
                albums=self.finder,
            )
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def test_each_album_is_queued_under_no_named_library(self) -> None:
        self.write()
        artist = self.item("Artist")
        self.assertEqual(self.drop(artist), 0)
        self.assertEqual(self.libraries, [None])
        self.assertEqual(self.out, "queued 2 items\n")

    def test_the_stored_library_setting_reaches_the_finder(self) -> None:
        self.write(library_setting="work")
        artist = self.item("Artist")
        self.assertEqual(self.drop(artist), 0)
        self.kit_state.mkdir(parents=True, exist_ok=True)
        dk_settings_values.write_values(self.kit_state, {"work": str(self.items)})
        self.assertEqual(self.drop(artist), 0)
        self.assertEqual(self.libraries, [None, self.items])

    def test_a_blank_library_setting_is_unset(self) -> None:
        self.write(library_setting="work")
        self.kit_state.mkdir(parents=True, exist_ok=True)
        dk_settings_values.write_values(self.kit_state, {"work": ""})
        self.assertEqual(self.drop(self.item("Artist")), 0)
        self.assertEqual(self.libraries, [None])

    def test_albums_beside_dropped_files_are_counted_as_items(self) -> None:
        self.write(extensions=[".mp3"])
        loose = self.items / "loose.mp3"
        loose.write_bytes(b"")
        with mock.patch.object(dk_enqueue, "ASK_ABOVE", 1):
            self.assertEqual(self.drop(self.item("Artist")), 1)
            self.assertIn("refused: 2 albums were not confirmed", self.err)
            self.assertEqual(self.drop(self.item("Other"), loose), 1)
        self.assertIn("refused: 3 items were not confirmed", self.err)

    def test_a_settings_file_that_does_not_read_refuses_the_folder(self) -> None:
        self.write(library_setting="work")
        self.kit_state.mkdir(parents=True, exist_ok=True)
        (self.kit_state / dk_settings_values.SETTINGS_FILE).write_bytes(b"{")
        self.assertEqual(self.drop(self.item("Artist")), 1)
        self.assertIn("settings file: it is not JSON", self.err)
        self.assertEqual(self.libraries, [])

    def test_no_album_says_so(self) -> None:
        self.write()
        self.found = []
        self.assertEqual(self.drop(self.item("Papers")), 0)
        self.assertEqual(
            self.notifier.posted, [("Papers", "nothing to queue: no album inside")]
        )

    def test_an_entry_that_passes_no_finder_cannot_run(self) -> None:
        self.write()
        code = self.run_modes("--mode", "enqueue", "--items", str(self.item("A")))
        self.assertEqual(code, 2)
        self.assertIn("album finder", self.err)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
