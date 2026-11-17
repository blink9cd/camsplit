"""Tests for cs_compare_parts: part files, publishing, the claimed folder, the tripwire.

Each works on real files in a temporary folder, with no ffmpeg: a test plays ffmpeg's
part by writing, or not writing, into the part files the module made.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    ProcessError,
    UsageError,
)

THEIRS = b"another program's"


class PartsCase(unittest.TestCase):
    """A temporary folder, and the final paths of three outputs in it."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.finals = [self.tmp / f"still_{i:02d}.png" for i in (1, 2, 3)]

    def _names(self) -> list[str]:
        """Every name in the folder, sorted."""
        return sorted(p.name for p in self.tmp.iterdir())

    def _written_parts(self) -> list[Path]:
        """The three part files, each holding bytes as a finished render leaves them."""
        parts = cs_compare_parts.make_parts(self.finals)
        for part in parts:
            part.write_bytes(part.name.encode())
        return parts


class MakePartsTests(PartsCase):
    def test_each_final_gets_an_empty_part_file(self) -> None:
        parts = cs_compare_parts.make_parts(self.finals)
        self.assertEqual(parts, [cs_compare.part_path(f) for f in self.finals])
        self.assertEqual([p.stat().st_size for p in parts], [0, 0, 0])
        self.assertEqual(
            self._names(),
            ["still_01.part.png", "still_02.part.png", "still_03.part.png"],
        )

    def test_a_taken_part_name_is_left_and_the_parts_already_made_removed(self) -> None:
        held = cs_compare.part_path(self.finals[1])
        held.write_bytes(THEIRS)
        with self.assertRaisesRegex(
            ProcessError, r"still_02\.part\.png is taken by another program"
        ):
            cs_compare_parts.make_parts(self.finals)
        self.assertEqual(self._names(), ["still_02.part.png"])
        self.assertEqual(held.read_bytes(), THEIRS)

    def test_no_finals_make_no_parts(self) -> None:
        self.assertEqual(cs_compare_parts.make_parts([]), [])
        self.assertEqual(self._names(), [])


class RemovePartsTests(PartsCase):
    def test_the_parts_are_removed_and_a_missing_one_is_no_error(self) -> None:
        parts = cs_compare_parts.make_parts(self.finals)
        parts[0].unlink()
        cs_compare_parts.remove_parts(parts)
        self.assertEqual(self._names(), [])


class CheckWrittenTests(PartsCase):
    LABELS = ("first still", "second still", "video")

    def test_parts_that_all_hold_bytes_pass(self) -> None:
        cs_compare_parts.check_written(self._written_parts(), self.LABELS)

    def test_an_empty_part_is_named_by_its_label(self) -> None:
        parts = self._written_parts()
        parts[1].write_bytes(b"")
        with self.assertRaisesRegex(ProcessError, "^ffmpeg wrote no second still$"):
            cs_compare_parts.check_written(parts, self.LABELS)

    def test_a_missing_part_is_named_by_its_label(self) -> None:
        parts = self._written_parts()
        parts[2].unlink()
        with self.assertRaisesRegex(ProcessError, "^ffmpeg wrote no video$"):
            cs_compare_parts.check_written(parts, self.LABELS)

    def test_the_first_unwritten_part_is_the_one_named(self) -> None:
        parts = self._written_parts()
        parts[0].write_bytes(b"")
        parts[2].unlink()
        with self.assertRaisesRegex(ProcessError, "^ffmpeg wrote no first still$"):
            cs_compare_parts.check_written(parts, self.LABELS)


class PublishTests(PartsCase):
    def test_a_part_is_published_as_its_final_and_removed(self) -> None:
        [part] = cs_compare_parts.make_parts(self.finals[:1])
        part.write_bytes(b"picture")
        cs_compare_parts.publish(part, self.finals[0])
        self.assertEqual(self._names(), ["still_01.png"])
        self.assertEqual(self.finals[0].read_bytes(), b"picture")

    def test_a_taken_final_is_a_usage_error_and_is_never_overwritten(self) -> None:
        [part] = cs_compare_parts.make_parts(self.finals[:1])
        part.write_bytes(b"picture")
        self.finals[0].write_bytes(THEIRS)
        with self.assertRaisesRegex(
            UsageError, r"still_01\.png already exists; an output is never overwritten"
        ) as caught:
            cs_compare_parts.publish(part, self.finals[0])
        self.assertIsInstance(caught.exception.__cause__, FileExistsError)
        self.assertEqual(self.finals[0].read_bytes(), THEIRS)
        self.assertEqual(self._names(), ["still_01.png"])


class PublishPageTests(PartsCase):
    def test_the_bytes_are_published_under_the_final_name(self) -> None:
        final = self.tmp / "compare.json"
        cs_compare_parts.publish_page(final, b"{}")
        self.assertEqual(self._names(), ["compare.json"])
        self.assertEqual(final.read_bytes(), b"{}")

    def test_a_taken_name_is_a_usage_error_and_is_never_overwritten(self) -> None:
        final = self.tmp / "compare.json"
        final.write_bytes(THEIRS)
        with self.assertRaisesRegex(
            UsageError, r"compare\.json already exists; an output is never overwritten"
        ) as caught:
            cs_compare_parts.publish_page(final, b"{}")
        self.assertIsInstance(caught.exception.__cause__, FileExistsError)
        self.assertEqual(final.read_bytes(), THEIRS)
        self.assertEqual(self._names(), ["compare.json"])


class PublishPartsTests(PartsCase):
    def test_every_part_is_published_in_order_and_recorded(self) -> None:
        parts = self._written_parts()
        pending = list(parts)
        published: list[Path] = []
        cs_compare_parts.publish_parts(parts, self.finals, pending, published)
        self.assertEqual((pending, published), ([], self.finals))
        self.assertEqual(
            self._names(), ["still_01.png", "still_02.png", "still_03.png"]
        )
        self.assertEqual(self.finals[2].read_bytes(), b"still_03.part.png")

    def test_a_collision_partway_leaves_pending_and_published_as_they_stand(
        self,
    ) -> None:
        parts = self._written_parts()
        self.finals[1].write_bytes(THEIRS)
        pending = list(parts)
        published: list[Path] = []
        with self.assertRaisesRegex(UsageError, r"still_02\.png already exists"):
            cs_compare_parts.publish_parts(parts, self.finals, pending, published)
        # The second part was handed on, and removed by the publish that refused it.
        self.assertEqual((pending, published), ([parts[2]], [self.finals[0]]))
        self.assertEqual(self.finals[1].read_bytes(), THEIRS)
        self.assertEqual(
            self._names(), ["still_01.png", "still_02.png", "still_03.part.png"]
        )
        cs_compare_parts.remove_parts(pending)
        self.assertEqual(self._names(), ["still_01.png", "still_02.png"])


def _injected(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A runner a test would pass: it runs nothing."""
    return subprocess.CompletedProcess(list(argv), 0, "", "")


class ProgramTests(unittest.TestCase):
    def test_the_real_runner_gets_the_tools_path_on_path(self) -> None:
        with mock.patch.object(
            cs_proc, "require_tool", return_value="found/ffmpeg"
        ) as require:
            name = cs_compare_parts.program("ffmpeg", cs_proc.run)
        self.assertEqual(name, "found/ffmpeg")
        require.assert_called_once_with("ffmpeg")

    def test_an_injected_runner_gets_the_bare_name_and_path_is_not_searched(
        self,
    ) -> None:
        with mock.patch.object(cs_proc, "require_tool") as require:
            name = cs_compare_parts.program("ffprobe", _injected)
        self.assertEqual(name, "ffprobe")
        require.assert_not_called()


class RaiseIfChangedTests(PartsCase):
    def setUp(self) -> None:
        super().setUp()
        self.clip = self.tmp / "Tape One.mp4"
        self.clip.write_bytes(b"clip")
        self.before = cs_area.fingerprint_input(self.clip)

    def test_an_unchanged_clip_raises_nothing(self) -> None:
        cs_compare_parts.raise_if_changed(self.clip, self.before, ProcessError("x"))

    def test_a_changed_clip_raises_the_change_from_the_error(self) -> None:
        self.clip.write_bytes(b"changed")
        stopped = ProcessError("ffmpeg exited 1")
        with self.assertRaisesRegex(InputChangedError, "input changed") as caught:
            cs_compare_parts.raise_if_changed(self.clip, self.before, stopped)
        self.assertIs(caught.exception.__cause__, stopped)

    def test_a_clip_that_went_missing_raises_the_change_from_the_error(self) -> None:
        self.clip.unlink()
        stopped = UsageError("taken")
        with self.assertRaisesRegex(InputChangedError, "no longer readable") as caught:
            cs_compare_parts.raise_if_changed(self.clip, self.before, stopped)
        self.assertIs(caught.exception.__cause__, stopped)


class ClaimFolderTests(PartsCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.tmp / "work"
        self.clip = self.tmp / "Tape One.mp4"

    def _tree(self) -> list[str]:
        """Every folder under the work root, relative to it, sorted."""
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))

    def test_the_first_claim_is_compare_with_the_given_subfolders(self) -> None:
        folder = cs_compare_parts.claim_folder(
            self.root, self.clip, (cs_compare.STILLS_DIR, cs_compare.VIDEOS_DIR)
        )
        self.assertEqual(folder, self.root / "tape_one" / "compare")
        self.assertEqual(
            self._tree(),
            ["tape_one", "tape_one/compare", "tape_one/compare/stills",
             "tape_one/compare/videos"],
        )  # fmt: skip
        self.assertTrue(all((self.root / p).is_dir() for p in self._tree()))

    def test_a_taken_compare_folder_is_left_and_compare_2_claimed(self) -> None:
        first = cs_compare_parts.claim_folder(self.root, self.clip, ("stills",))
        second = cs_compare_parts.claim_folder(self.root, self.clip, ("audio",))
        self.assertEqual(second, self.root / "tape_one" / "compare-2")
        self.assertEqual(
            self._tree(),
            ["tape_one", "tape_one/compare", "tape_one/compare-2",
             "tape_one/compare-2/audio", "tape_one/compare/stills"],
        )  # fmt: skip
        self.assertTrue((first / "stills").is_dir())

    def test_no_subfolders_claim_an_empty_folder(self) -> None:
        folder = cs_compare_parts.claim_folder(self.root, self.clip, ())
        self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
