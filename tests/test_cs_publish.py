"""Tests for cs_publish: outputs publish by hard link, never over a name already taken."""

from __future__ import annotations

import errno
import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_publish  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import UsageError  # noqa: E402 - same bootstrap

# The error os.link raises on a volume without hard links (exFAT, FAT).
NO_LINKS = OSError(errno.EPERM, "hard links not supported")


class PublishCase(unittest.TestCase):
    """A scratch folder holding the target name each test publishes to."""

    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.dir / "out.bin"
        self.tmp = self.dir / "work.tmp"

    def assert_only(self, *names: str) -> None:
        """The scratch folder holds exactly `names`: no temp file was left behind."""
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(names))

    def bytes_temp(self) -> Path:
        """The temp name publish_bytes writes beside the target."""
        return self.target.with_name(f"out.bin.tmp-{os.getpid()}")

    def recording_link(self, calls: list[tuple[str, str]]) -> Callable[..., None]:
        """An os.link stand-in that records each call, then links for real."""
        real = os.link

        def record(src: Path, dst: Path) -> None:
            calls.append((str(src), str(dst)))
            real(src, dst)

        return record

    def racing_link(self) -> Callable[..., None]:
        """An os.link stand-in that claims the name first, as another program might."""
        real = os.link

        def race(src: Path, dst: Path) -> None:
            Path(dst).write_bytes(b"theirs")
            real(src, dst)

        return race


class PublishBytesTests(PublishCase):
    def test_publishes_by_hard_link_and_leaves_no_temp(self) -> None:
        calls: list[tuple[str, str]] = []
        with mock.patch.object(os, "link", side_effect=self.recording_link(calls)):
            cs_publish.publish_bytes(self.target, b"data")
        self.assertEqual(calls, [(str(self.bytes_temp()), str(self.target))])
        self.assertEqual(self.target.read_bytes(), b"data")
        self.assert_only("out.bin")

    def test_a_stale_temp_is_refused_by_name_and_kept(self) -> None:
        self.bytes_temp().write_bytes(b"stale")
        with self.assertRaises(UsageError) as caught:
            cs_publish.publish_bytes(self.target, b"data")
        self.assertIn(self.bytes_temp().name, str(caught.exception))
        self.assertEqual(self.bytes_temp().read_bytes(), b"stale")
        self.assertFalse(self.target.exists())

    def test_never_uses_replace(self) -> None:
        with mock.patch.object(os, "replace", side_effect=AssertionError):
            cs_publish.publish_bytes(self.target, b"data")
        self.assert_only("out.bin")

    def test_existing_name_is_refused(self) -> None:
        self.target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            cs_publish.publish_bytes(self.target, b"data")
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assert_only("out.bin")

    def test_name_taken_after_the_temp_survives(self) -> None:
        with mock.patch.object(os, "link", side_effect=self.racing_link()):
            with self.assertRaises(FileExistsError):
                cs_publish.publish_bytes(self.target, b"data")
        self.assertEqual(self.target.read_bytes(), b"theirs")
        self.assert_only("out.bin")

    def test_no_hard_links_falls_back_to_exclusive_create(self) -> None:
        with mock.patch.object(os, "link", side_effect=NO_LINKS):
            cs_publish.publish_bytes(self.target, b"data")
        self.assertEqual(self.target.read_bytes(), b"data")
        if sys.platform != "win32":
            self.assertEqual(self.target.stat().st_mode & 0o777, 0o644 & ~_umask())
        self.assert_only("out.bin")

    def test_fallback_refuses_an_existing_name(self) -> None:
        self.target.write_bytes(b"keep")
        with mock.patch.object(os, "link", side_effect=NO_LINKS):
            with self.assertRaises(FileExistsError):
                cs_publish.publish_bytes(self.target, b"data")
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assert_only("out.bin")

    def test_fallback_failing_mid_write_removes_only_its_partial(self) -> None:
        other = self.dir / "other.bin"
        other.write_bytes(b"keep")
        # The first fsync syncs the temp; the second, in the fallback, fails.
        fsyncs = [None, OSError("disk")]
        with (
            mock.patch.object(os, "link", side_effect=NO_LINKS),
            mock.patch.object(os, "fsync", side_effect=fsyncs),
        ):
            with self.assertRaisesRegex(OSError, "disk"):
                cs_publish.publish_bytes(self.target, b"data")
        self.assert_only("other.bin")

    def test_failed_temp_write_leaves_nothing(self) -> None:
        with mock.patch.object(os, "fsync", side_effect=OSError("disk")):
            with self.assertRaisesRegex(OSError, "disk"):
                cs_publish.publish_bytes(self.target, b"data")
        self.assert_only()


class PublishFileTests(PublishCase):
    def setUp(self) -> None:
        super().setUp()
        self.tmp.write_bytes(b"data")

    def test_publishes_by_hard_link_and_removes_the_temp(self) -> None:
        calls: list[tuple[str, str]] = []
        with mock.patch.object(os, "link", side_effect=self.recording_link(calls)):
            cs_publish.publish_file(self.tmp, self.target)
        self.assertEqual(calls, [(str(self.tmp), str(self.target))])
        self.assertEqual(self.target.read_bytes(), b"data")
        self.assert_only("out.bin")

    def test_existing_name_is_refused_and_the_temp_removed(self) -> None:
        self.target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            cs_publish.publish_file(self.tmp, self.target)
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assert_only("out.bin")

    def test_name_taken_before_the_link_survives(self) -> None:
        with mock.patch.object(os, "link", side_effect=self.racing_link()):
            with self.assertRaises(FileExistsError):
                cs_publish.publish_file(self.tmp, self.target)
        self.assertEqual(self.target.read_bytes(), b"theirs")
        self.assert_only("out.bin")

    def test_no_hard_links_copies_to_an_exclusive_file(self) -> None:
        with mock.patch.object(os, "link", side_effect=NO_LINKS):
            cs_publish.publish_file(self.tmp, self.target)
        self.assertEqual(self.target.read_bytes(), b"data")
        self.assert_only("out.bin")

    def test_fallback_refuses_an_existing_name(self) -> None:
        self.target.write_bytes(b"keep")
        with mock.patch.object(os, "link", side_effect=NO_LINKS):
            with self.assertRaises(FileExistsError):
                cs_publish.publish_file(self.tmp, self.target)
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assert_only("out.bin")

    def test_fallback_failing_mid_copy_removes_only_its_partial(self) -> None:
        full = OSError(errno.ENOSPC, "No space left on device")
        with (
            mock.patch.object(os, "link", side_effect=NO_LINKS),
            mock.patch.object(cs_publish.shutil, "copyfileobj", side_effect=full),
        ):
            with self.assertRaisesRegex(OSError, "No space"):
                cs_publish.publish_file(self.tmp, self.target)
        self.assert_only()

    def test_a_missing_temp_raises_and_publishes_nothing(self) -> None:
        self.tmp.unlink()
        with self.assertRaises(FileNotFoundError):
            cs_publish.publish_file(self.tmp, self.target)
        self.assert_only()


def _umask() -> int:
    """The process umask, read without changing it for longer than one call."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


if __name__ == "__main__":
    unittest.main()
