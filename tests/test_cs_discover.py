"""Tests for cs_discover: folder and recursive tape discovery, own-output skipping, slugs."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from hypothesis import given, strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic Hypothesis profile
import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_discover  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap

_VALID_SLUG = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


def _touch(path: Path) -> Path:
    """Create parent folders and an empty file at `path`; return `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


class DiscoverTapesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.tmp / "tapes"
        self.root.mkdir()

    def test_flat_discovery_finds_tapes_case_insensitively_sorted_skipping_hidden_and_subfolders(
        self,
    ) -> None:
        b = _touch(self.root / "b.MOV")
        a = _touch(self.root / "a.mp4")
        _touch(self.root / ".hidden.mp4")
        _touch(self.root / "notes.txt")
        _touch(self.root / "clip.mp4.part")
        _touch(self.root / "clip.part.mp4")
        _touch(self.root / "sub" / "nested.mp4")

        got = cs_discover.discover_tapes(self.root, recursive=False)
        self.assertEqual(got, [a, b])

    def test_recursive_discovery_descends_into_subfolders_skipping_hidden_dirs(
        self,
    ) -> None:
        top = _touch(self.root / "top.mp4")
        deep = _touch(self.root / "1998" / "summer" / "tape1.mkv")
        _touch(self.root / ".hidden_dir" / "secret.mp4")
        _touch(self.root / "1998" / ".scratch" / "temp.mp4")

        got = cs_discover.discover_tapes(self.root, recursive=True)
        self.assertEqual(got, [deep, top])

    def test_recursive_never_follows_symlinked_folder_or_escaping_file_symlink(
        self,
    ) -> None:
        outside = self.tmp / "outside"
        ext_tape = _touch(outside / "escape.mp4")
        real = _touch(self.root / "real.mp4")
        inside_link = self.root / "inside_link.mp4"
        inside_link.symlink_to(real)
        escape_file = self.root / "escape_link.mp4"
        escape_file.symlink_to(ext_tape)
        broken_file = self.root / "broken.mp4"
        broken_file.symlink_to(self.tmp / "nonexistent.mp4")
        loop_dir = self.root / "loop"
        loop_dir.symlink_to(self.root)
        escape_dir = self.root / "ext_dir"
        escape_dir.symlink_to(outside)

        got = cs_discover.discover_tapes(self.root, recursive=True)
        self.assertEqual(got, [inside_link, real])

    def test_skips_marked_work_root_and_legacy_run_artifact_folders(self) -> None:
        good = _touch(self.root / "good.mp4")
        # Marked work root anywhere in the tree is pruned completely.
        work_dir = self.root / "my_output"
        _touch(work_dir / cs_area.WORK_MARKER)
        _touch(work_dir / "tape1" / "run-01" / "clips" / "tape1_clip01.mp4")
        # Legacy run folder without .camsplit-work (plan.json / signals.json / splits.csv).
        for artifact in ("plan.json", "signals.json", "splits.csv"):
            legacy = self.root / f"legacy_{artifact.split('.')[0]}"
            _touch(legacy / artifact)
            _touch(legacy / "clips" / "clip01.mp4")

        got = cs_discover.discover_tapes(self.root, recursive=True)
        self.assertEqual(got, [good])

    def test_root_that_is_itself_a_work_folder_returns_empty(self) -> None:
        _touch(self.root / cs_area.WORK_MARKER)
        _touch(self.root / "tape.mp4")
        self.assertEqual(cs_discover.discover_tapes(self.root, recursive=True), [])

    def test_missing_or_file_root_raises_usage_error(self) -> None:
        missing = self.tmp / "absent"
        with self.assertRaisesRegex(UsageError, "absent"):
            cs_discover.discover_tapes(missing)
        file_path = _touch(self.tmp / "single.mp4")
        with self.assertRaisesRegex(UsageError, "single.mp4"):
            cs_discover.discover_tapes(file_path)

    def test_unreadable_root_raises_input_error(self) -> None:
        with (
            mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")),
            self.assertRaisesRegex(InputError, "tapes"),
        ):
            cs_discover.discover_tapes(self.root)

    def test_unreadable_subfolder_is_skipped_without_aborting(self) -> None:
        good = _touch(self.root / "good.mp4")
        blocked = self.root / "blocked"
        blocked.mkdir()
        real_iterdir = Path.iterdir

        def guarded_iterdir(path: Path) -> Iterator[Path]:
            if path == blocked:
                raise PermissionError("denied")
            return real_iterdir(path)

        with mock.patch.object(
            Path, "iterdir", autospec=True, side_effect=guarded_iterdir
        ):
            got = cs_discover.discover_tapes(self.root, recursive=True)
        self.assertEqual(got, [good])


class CollectTapesAndSlugsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.tmp / "tapes"
        self.root.mkdir()

    def test_no_inputs_or_dirs_raises_usage_error(self) -> None:
        with self.assertRaisesRegex(UsageError, "--input"):
            cs_discover.collect_tapes([], [])

    def test_empty_input_dir_raises_usage_error_naming_folder(self) -> None:
        with self.assertRaisesRegex(UsageError, "tapes"):
            cs_discover.collect_tapes([], [self.root])

    def test_top_level_and_explicit_inputs_keep_stem_slugs(self) -> None:
        explicit = _touch(self.tmp / "loose.mp4")
        top = _touch(self.root / "My Tape.mp4")
        items = cs_discover.collect_tapes([explicit], [self.root])
        self.assertEqual(
            [(i.path, i.source_dir, i.slug) for i in items],
            [(explicit, None, "loose"), (top, self.root, "my_tape")],
        )

    def test_recursive_subfolder_tapes_use_relative_path_slug(self) -> None:
        t1 = _touch(self.root / "1998" / "tape1.mp4")
        t2 = _touch(self.root / "1999" / "tape1.mp4")
        items = cs_discover.collect_tapes([], [self.root], recursive=True)
        self.assertEqual(
            [(i.path, i.slug) for i in items],
            [(t1, "1998_tape1"), (t2, "1999_tape1")],
        )

    def test_colliding_slugs_get_deterministic_hash_suffix(self) -> None:
        # Punctuation folding makes a/b_c.mp4 and a_b/c.mp4 both map to a_b_c.
        t1 = _touch(self.root / "a" / "b_c.mp4")
        t2 = _touch(self.root / "a_b" / "c.mp4")
        items = cs_discover.collect_tapes([], [self.root], recursive=True)
        slugs = [i.slug for i in items]
        self.assertEqual(len(set(slugs)), 2)
        for s in slugs:
            self.assertRegex(s, _VALID_SLUG)
            self.assertTrue(s.startswith("a_b_c_"))
        # Deterministic across calls.
        again = cs_discover.collect_tapes([], [self.root], recursive=True)
        self.assertEqual([i.slug for i in again], slugs)
        self.assertEqual([i.path for i in items], [t1, t2])

    def test_colliding_slugs_across_two_input_dirs_are_disambiguated(self) -> None:
        d1 = self.tmp / "box1"
        d2 = self.tmp / "box2"
        _touch(d1 / "tape1.mp4")
        _touch(d2 / "tape1.mp4")
        items = cs_discover.collect_tapes([], [d1, d2])
        slugs = [i.slug for i in items]
        self.assertEqual(len(set(slugs)), 2)
        for s in slugs:
            self.assertRegex(s, _VALID_SLUG)

    def test_colliding_explicit_inputs_are_disambiguated(self) -> None:
        t1 = _touch(self.tmp / "box1" / "tape1.mp4")
        t2 = _touch(self.tmp / "box2" / "tape1.mp4")
        items = cs_discover.collect_tapes([t1, t2], [])
        slugs = [i.slug for i in items]
        self.assertEqual(len(set(slugs)), 2)
        for s in slugs:
            self.assertRegex(s, _VALID_SLUG)

    def test_is_video_tape_rejects_hidden_files_directly(self) -> None:
        hidden = _touch(self.root / ".hidden.mp4")
        self.assertFalse(cs_discover.is_video_tape(hidden))


_NAME_CHARS = st.text(
    alphabet=st.sampled_from("abc123_-. "),
    min_size=1,
    max_size=8,
).filter(
    lambda s: (
        s not in {".", ".."}
        and "/" not in s
        and not s.isspace()
        and (sys.platform != "win32" or s[-1] not in " .")
    )
)

_SUFFIX = st.sampled_from([".mp4", ".MOV", ".mkv", ".txt", ".part", ".part.mp4"])


class DiscoverFuzzTests(unittest.TestCase):
    @given(
        entries=st.lists(
            st.tuples(
                st.lists(_NAME_CHARS, min_size=0, max_size=2),
                _NAME_CHARS,
                _SUFFIX,
            ),
            min_size=0,
            max_size=12,
        ),
        recursive=st.booleans(),
        add_work_marker=st.booleans(),
        add_symlink_escape=st.booleans(),
    )
    def test_fuzz_discover_tapes(
        self,
        entries: list[tuple[list[str], str, str]],
        recursive: bool,
        add_work_marker: bool,
        add_symlink_escape: bool,
    ) -> None:
        """Discovery never escapes root, never picks up hidden/own-output/.part, and is sorted."""
        with tempfile.TemporaryDirectory() as raw_tmp:
            tmp = Path(raw_tmp)
            root = tmp / "root"
            root.mkdir()
            outside = tmp / "outside"
            ext_tape = _touch(outside / "escape.mp4")

            for parts, stem, suffix in entries:
                target = root.joinpath(*parts, f"{stem}{suffix}")
                # Skip paths where a prefix was already created as a file or vice versa.
                if any(
                    p.is_file()
                    for p in target.parents
                    if p != root and p.is_relative_to(root)
                ):
                    continue
                if target.exists():
                    continue
                _touch(target)

            marked = root / "work_inside"
            if add_work_marker:
                _touch(marked / cs_area.WORK_MARKER)
                _touch(marked / "nested.mp4")

            if add_symlink_escape:
                (root / "escape_dir").symlink_to(outside)
                (root / "escape_file.mp4").symlink_to(ext_tape)
                (root / "self_loop").symlink_to(root)

            found = cs_discover.discover_tapes(root, recursive=recursive)
            root_resolved = root.resolve()

            # Deterministic sorted order.
            self.assertEqual(found, sorted(found))
            self.assertEqual(
                found, cs_discover.discover_tapes(root, recursive=recursive)
            )

            for path in found:
                # Never escapes root.
                self.assertTrue(path.resolve().is_relative_to(root_resolved))
                # Never hidden, never inside a hidden folder.
                rel = path.relative_to(root)
                self.assertFalse(any(part.startswith(".") for part in rel.parts))
                # Never deeper than 1 when not recursive.
                if not recursive:
                    self.assertEqual(len(rel.parts), 1)
                # Never a .part file.
                self.assertFalse(any(s.lower() == ".part" for s in path.suffixes))
                # Never inside the marked work directory.
                if add_work_marker:
                    self.assertFalse(path.is_relative_to(marked))
                # Never the outside file.
                self.assertNotEqual(path.resolve(), ext_tape.resolve())

    def test_in_tree_symlink_to_non_output_subdir_is_included(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = _touch(root / "sub" / "tape.mp4")
            link = root / "alias.mp4"
            link.symlink_to(real)
            found = cs_discover.discover_tapes(root, recursive=False)
            self.assertEqual(found, [link])


if __name__ == "__main__":
    unittest.main()
