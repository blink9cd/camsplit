"""dk_expand: a dropped folder expanded into the files a tool takes, or passed through.

Every folder and file is made under a temporary folder; nothing outside it is read.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile
import _dk_fixtures  # noqa: E402, F401 - puts the kit's src/ on sys.path
import dk_expand  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported

_TAPES = dk_manifest.Accepts(folders=True, extensions=(".mov", ".mp4"), expand="files")
_DEEP = dataclasses.replace(_TAPES, expand="files-recursive")
_ALBUMS = dk_manifest.Accepts(
    folders=True, extensions=(), expand="albums", album_extensions=(".mp3", ".flac")
)
_PLAIN = dk_manifest.Accepts(folders=True, extensions=(".mov",))


class ExpandCase(unittest.TestCase):
    """A temporary folder to drop items from."""

    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def folder(self, name: str, *files: str) -> Path:
        """Make folder *name* holding empty *files*; its path."""
        path = self.root / name
        path.mkdir()
        for file in files:
            (path / file).write_bytes(b"")
        return path


class PassThroughTest(ExpandCase):
    """Without expand, or for a dropped file, the items pass through unchanged."""

    def test_without_expand_a_folder_is_its_own_item(self) -> None:
        folder = self.folder("Tapes", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_PLAIN, [folder]),
            dk_expand.Expanded(items=[folder], empty=[], skipped=[]),
        )

    def test_without_expand_nothing_is_listed(self) -> None:
        missing = self.root / "gone"
        self.assertEqual(dk_expand.expand_items(_PLAIN, [missing]).items, [missing])

    def test_a_dropped_file_passes_through(self) -> None:
        tape = self.root / "loose.mov"
        tape.write_bytes(b"")
        self.assertEqual(dk_expand.expand_items(_TAPES, [tape]).items, [tape])


class FolderTest(ExpandCase):
    """With expand, a dropped folder yields its matching files, sorted by name."""

    def test_matching_files_are_sorted_by_name(self) -> None:
        folder = self.folder("Tapes", "c.mov", "A.MP4", "b.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items,
            [folder / "A.MP4", folder / "b.mov", folder / "c.mov"],
        )

    def test_other_extensions_are_skipped(self) -> None:
        folder = self.folder("Tapes", "a.mov", "notes.txt", "mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_hidden_names_are_skipped(self) -> None:
        folder = self.folder("Tapes", ".hidden.mov", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_subfolders_are_skipped_and_not_entered(self) -> None:
        folder = self.folder("Tapes", "a.mov")
        (folder / "inner.mov").mkdir()
        (folder / "inner.mov" / "deep.mov").write_bytes(b"")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_a_symlink_is_followed_only_to_a_regular_file(self) -> None:
        target = self.root / "target.mov"
        target.write_bytes(b"")
        elsewhere = self.folder("Elsewhere")
        folder = self.folder("Tapes")
        os.symlink(target, folder / "linked.mov")
        os.symlink(elsewhere, folder / "folder.mov")
        os.symlink(self.root / "missing.mov", folder / "broken.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "linked.mov"]
        )

    def test_drop_order_is_kept_across_items(self) -> None:
        second = self.folder("B", "z.mov")
        first = self.folder("A", "y.mov")
        loose = self.root / "loose.mp4"
        loose.write_bytes(b"")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [second, loose, first]).items,
            [second / "z.mov", loose, first / "y.mov"],
        )

    def test_a_folder_without_a_match_is_empty(self) -> None:
        bare = self.folder("Bare", "notes.txt")
        full = self.folder("Full", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [bare, full]),
            dk_expand.Expanded(items=[full / "a.mov"], empty=[bare], skipped=[]),
        )

    def test_a_folder_that_cannot_be_listed_raises(self) -> None:
        folder = self.folder("Locked", "a.mov")
        denied = PermissionError(13, "Permission denied")
        with (
            mock.patch.object(Path, "iterdir", side_effect=denied),
            self.assertRaises(PermissionError),
        ):
            dk_expand.expand_items(_TAPES, [folder])

    def test_a_missing_item_passes_through(self) -> None:
        missing = self.root / "gone"
        self.assertEqual(dk_expand.expand_items(_TAPES, [missing]).items, [missing])

    def test_a_folder_past_the_item_cap_raises(self) -> None:
        folder = self.folder("Many", "a.mov", "b.mov", "c.mov")
        with mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 3):
            self.assertEqual(len(dk_expand.expand_items(_TAPES, [folder]).items), 3)
        with (
            mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 2),
            self.assertRaises(dk_expand.ExpandLimitError) as caught,
        ):
            dk_expand.expand_items(_TAPES, [folder])
        self.assertIn("2", str(caught.exception))


class EmptyLineTest(unittest.TestCase):
    """empty_line: what stderr says about a folder that queued nothing."""

    def test_the_line_names_the_folder_and_the_extensions(self) -> None:
        self.assertEqual(
            dk_expand.empty_line(_TAPES, Path("Tapes")),
            "nothing to queue in Tapes: no .mov or .mp4 file directly inside",
        )

    def test_the_notice_text(self) -> None:
        self.assertEqual(
            dk_expand.empty_notice(_TAPES), "nothing to queue: no matching file inside"
        )


class RecursiveTest(ExpandCase):
    """files-recursive: every matching file at any depth, in path order."""

    def deep(self, *files: str) -> Path:
        """Make folder Tapes holding empty *files*, each a path under it."""
        top = self.root / "Tapes"
        top.mkdir()
        for file in files:
            path = top / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
        return top

    def test_files_at_any_depth_are_queued_in_path_order(self) -> None:
        top = self.deep("z.mov", "b/2.mov", "b/a/1.MP4", "a/3.mov", "a/notes.txt")
        self.assertEqual(
            [
                path.relative_to(top).as_posix()
                for path in dk_expand.expand_items(_DEEP, [top]).items
            ],
            ["a/3.mov", "b/2.mov", "b/a/1.MP4", "z.mov"],
        )

    def test_hidden_files_and_folders_are_left_out(self) -> None:
        top = self.deep(".a.mov", ".Trash/b.mov", "c.mov")
        self.assertEqual(dk_expand.expand_items(_DEEP, [top]).items, [top / "c.mov"])

    def test_a_linked_folder_is_never_entered_and_a_linked_file_is_taken(self) -> None:
        elsewhere = self.folder("Elsewhere", "x.mov")
        top = self.deep("a.mov")
        (top / "loop").symlink_to(top)
        (top / "out").symlink_to(elsewhere)
        (top / "folder.mov").symlink_to(elsewhere)
        (top / "gone.mov").symlink_to(self.root / "nowhere")
        (top / "linked.mov").symlink_to(elsewhere / "x.mov")
        self.assertEqual(
            dk_expand.expand_items(_DEEP, [top]).items,
            [top / "a.mov", top / "linked.mov"],
        )

    def test_a_folder_with_none_at_any_depth_is_empty(self) -> None:
        top = self.deep("a/notes.txt")
        self.assertEqual(
            dk_expand.expand_items(_DEEP, [top]),
            dk_expand.Expanded(items=[], empty=[top], skipped=[]),
        )
        self.assertEqual(
            dk_expand.empty_line(_DEEP, Path("Tapes")),
            "nothing to queue in Tapes: no .mov or .mp4 file inside",
        )

    def refusing(self, name: str) -> None:
        """Make every listing of a folder called *name* fail."""
        real_scandir = os.scandir

        def scandir(path: str) -> object:
            if os.path.basename(path) == name:
                raise PermissionError(13, "Permission denied", path)
            return real_scandir(path)

        self.enterContext(mock.patch.object(os, "scandir", scandir))

    def test_a_folder_inside_that_cannot_be_listed_is_named_and_skipped(self) -> None:
        top = self.deep("a.mov", "Locked/b.mov")
        self.refusing("Locked")
        self.assertEqual(
            dk_expand.expand_items(_DEEP, [top]),
            dk_expand.Expanded(items=[top / "a.mov"], empty=[], skipped=["Locked"]),
        )

    def test_the_dropped_folder_that_cannot_be_listed_raises(self) -> None:
        top = self.deep("a.mov")
        self.refusing("Tapes")
        with self.assertRaises(PermissionError):
            dk_expand.expand_items(_DEEP, [top])

    def refusing_entry(self, folder: Path) -> None:
        """Let *folder* be listed but nothing in it be reached, as mode 0444 does."""
        real_access = os.access

        def access(path: str | Path, mode: int) -> bool:
            return Path(path) != folder and real_access(path, mode)

        self.enterContext(mock.patch.object(os, "access", access))

    def test_a_folder_that_lists_but_cannot_be_entered_is_named(self) -> None:
        top = self.deep("a.mov", "Half/b.mov")
        self.refusing_entry(top / "Half")
        self.assertEqual(
            dk_expand.expand_items(_DEEP, [top]),
            dk_expand.Expanded(items=[top / "a.mov"], empty=[], skipped=["Half"]),
        )

    def test_a_dropped_folder_that_cannot_be_entered_raises(self) -> None:
        top = self.deep("a.mov")
        self.refusing_entry(top)
        for mode in (_DEEP, dataclasses.replace(_DEEP, expand="files")):
            with self.subTest(mode=mode.expand), self.assertRaises(PermissionError):
                dk_expand.expand_items(mode, [top])

    def test_a_folder_holding_a_marker_is_passed_over_at_any_depth(self) -> None:
        top = self.deep(
            "a.mov", "Work/.mark", "Work/run/b.mov", "In/plan.json", "In/c.mov"
        )
        marked = dataclasses.replace(_DEEP, skip_folders_holding=(".mark", "plan.json"))
        self.assertEqual(dk_expand.expand_items(marked, [top]).items, [top / "a.mov"])
        self.assertEqual(
            dk_expand.expand_items(marked, [top / "Work"]).empty, [top / "Work"]
        )

    def test_the_cap_counts_every_depth(self) -> None:
        top = self.deep("a.mov", "b/c.mov", "b/d.mov")
        with (
            mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 2),
            self.assertRaises(dk_expand.ExpandLimitError),
        ):
            dk_expand.expand_items(_DEEP, [top])


class AlbumsTest(ExpandCase):
    """albums: the caller's finder says which albums a dropped folder stands for."""

    def test_the_finder_is_asked_and_its_albums_and_skips_kept(self) -> None:
        artist, library = self.folder("Artist"), self.root / "Library"
        asked: list[tuple[Path, tuple[str, ...], Path | None]] = []

        def finder(
            folder: Path,
            suffixes: Sequence[str],
            root: Path | None,
            on_skip: Callable[[str], None],
        ) -> list[Path]:
            asked.append((folder, tuple(suffixes), root))
            on_skip("Locked")
            return [folder / "One", folder / "Two"]

        self.assertEqual(
            dk_expand.expand_items(_ALBUMS, [artist], finder, library),
            dk_expand.Expanded(
                items=[artist / "One", artist / "Two"], empty=[], skipped=["Locked"]
            ),
        )
        self.assertEqual(asked, [(artist, (".mp3", ".flac"), library)])

    def test_past_the_cap_is_refused(self) -> None:
        artist = self.folder("Artist")
        with (
            mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 1),
            self.assertRaises(dk_expand.ExpandLimitError) as caught,
        ):
            dk_expand.expand_items(
                _ALBUMS, [artist], lambda *_args: [artist / "1", artist / "2"]
            )
        self.assertEqual(str(caught.exception), "it holds more than 1 albums")

    def test_no_finder_is_an_error_of_the_entry_script(self) -> None:
        with self.assertRaisesRegex(ValueError, "album finder"):
            dk_expand.expand_items(_ALBUMS, [self.folder("Artist")])

    def test_an_empty_drop_says_which_files_make_an_album(self) -> None:
        self.assertEqual(
            dk_expand.empty_line(_ALBUMS, Path("Papers")),
            "nothing to queue in Papers: no album inside (a folder of .mp3 or .flac files)",
        )
        self.assertEqual(
            dk_expand.empty_notice(_ALBUMS), "nothing to queue: no album inside"
        )


class RecursivePropertyTest(unittest.TestCase):
    """files-recursive over random trees against a plain reading of the rule."""

    @given(
        st.sets(
            st.lists(
                st.sampled_from(["a", "B", ".h", "c.mov", "d.MP4", "e.txt"]),
                min_size=1,
                max_size=4,
            ).map(tuple),
            max_size=12,
        )
    )
    def test_fuzz_expand_items(self, files: set[tuple[str, ...]]) -> None:
        with TemporaryDirectory() as work:
            top, outside = Path(work) / "top", Path(work) / "outside"
            top.mkdir()
            outside.mkdir()
            (outside / "escaped.mov").write_bytes(b"")
            (top / "zz").symlink_to(outside)
            made: set[Path] = set()
            for parts in files:
                path = top.joinpath(*parts)
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"")
                except OSError:
                    continue  # a name already taken as the other kind
                made.add(path)
            expected = sorted(
                path
                for path in made
                if path.name.lower().endswith((".mov", ".mp4"))
                and not any(p.startswith(".") for p in path.relative_to(top).parts)
            )
            self.assertEqual(dk_expand.expand_items(_DEEP, [top]).items, expected)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
