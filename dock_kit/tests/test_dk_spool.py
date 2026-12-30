"""dk_spool: the spool queue, one job file per dropped item, in arrival order.

Every state folder is made under a temporary folder (see ``_dk_state``), never under the
real home; every item is an invented folder there.
"""

from __future__ import annotations

import itertools
import json
import os
import stat
import sys
import threading
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_state import StateCase  # noqa: E402 - puts src/ and atomic_write on sys.path
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported

_JOB_ID = "00000000000000000042-0123abcd"


def counting_clock(start: int = 1000) -> Callable[[], int]:
    """A fake clock that ticks by one on every read."""
    ticks: Iterator[int] = itertools.count(start)
    return lambda: next(ticks)


def fixed_clock(value: int = 1000) -> Callable[[], int]:
    """A fake clock that never moves."""
    return lambda: value


def rejected_origin(path: Path) -> str:
    """The pending/ name a rejected/ entry was moved from: its name less the suffix."""
    return path.name.rsplit(".", 1)[0]


def rejected_file(state: Path, name: str) -> Path:
    """The one rejected/ entry moved from pending/*name*."""
    (found,) = [p for p in (state / "rejected").iterdir() if rejected_origin(p) == name]
    return found


class StateDirTests(unittest.TestCase):
    """The state folder is named for the tool, under the home's Application Support."""

    def test_state_dir(self) -> None:
        home = Path("/home-for-test")
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertEqual(
                dk_spool.state_dir("example-tool", home),
                home / "Library" / "Application Support" / "example-tool-dock",
            )


class EnqueueTests(StateCase):
    """enqueue writes one private job file per item, in arrival order."""

    def test_enqueue_order_across_a_fixed_clock(self) -> None:
        items = [self.item(name) for name in ("c", "a", "b")]
        jobs = dk_spool.enqueue(self.state, items, fixed_clock())
        self.assertEqual([job.item for job in jobs], items)
        self.assertEqual(
            [job.job_id for job in jobs], sorted(job.job_id for job in jobs)
        )
        self.assertEqual(dk_spool.pending(self.state), jobs)

    def test_job_id_shape(self) -> None:
        (job,) = dk_spool.enqueue(self.state, [self.item("a")], fixed_clock(42))
        self.assertRegex(job.job_id, r"^00000000000000000042-[0-9a-f]{8}$")
        self.assertEqual(job.path, self.state / "pending" / f"{job.job_id}.json")

    def test_two_enqueues_interleave_in_arrival_order(self) -> None:
        clock = counting_clock()
        first = dk_spool.enqueue(self.state, [self.item("a"), self.item("b")], clock)
        second = dk_spool.enqueue(self.state, [self.item("c")], clock)
        third = dk_spool.enqueue(self.state, [self.item("d")], clock)
        listed = dk_spool.pending(self.state)
        self.assertEqual(listed, first + second + third)

    def test_item_is_made_absolute_and_resolved(self) -> None:
        self.item("real")
        link = self.items / "link"
        link.symlink_to(self.items / "real")
        cwd = Path.cwd()
        os.chdir(self.items)
        self.addCleanup(os.chdir, cwd)
        (job,) = dk_spool.enqueue(self.state, [Path("link")], fixed_clock())
        self.assertEqual(job.item, self.items / "real")
        document = json.loads(job.path.read_text(encoding="utf-8"))
        self.assertEqual(document, {"item": str(self.items / "real"), "action": "run"})

    @unittest.skipIf(
        sys.platform == "win32", "POSIX mode bits are not meaningful on NTFS"
    )
    def test_state_folders_and_job_files_are_private(self) -> None:
        old_umask = os.umask(0o022)
        self.addCleanup(os.umask, old_umask)
        self.state.mkdir(mode=0o755)
        (job,) = dk_spool.enqueue(self.state, [self.item("a")], fixed_clock())
        for folder in ("", "pending", "running", "rejected"):
            with self.subTest(folder=folder):
                mode = stat.S_IMODE((self.state / folder).stat().st_mode)
                self.assertEqual(mode, 0o700)
        self.assertEqual(stat.S_IMODE(job.path.stat().st_mode), 0o600)

    def test_empty_enqueue_makes_the_layout_and_no_job(self) -> None:
        self.assertEqual(dk_spool.enqueue(self.state, [], fixed_clock()), [])
        self.assertTrue((self.state / "pending").is_dir())

    def test_a_clock_outside_the_id_range_is_refused(self) -> None:
        for value in (-1, 10**20):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dk_spool.enqueue(
                    self.state, [self.item(f"i{value}")], fixed_clock(value)
                )


class ClaimFinishTests(StateCase):
    """A claimed job moves to running/; a finished one is gone."""

    def test_claim_then_finish_leaves_nothing(self) -> None:
        (job,) = dk_spool.enqueue(self.state, [self.item("a")], fixed_clock())
        claimed = dk_spool.claim(job)
        self.assertEqual(claimed.path, self.state / "running" / job.path.name)
        self.assertEqual((claimed.job_id, claimed.item), (job.job_id, job.item))
        self.assertTrue(claimed.path.is_file())
        self.assertEqual(dk_spool.pending(self.state), [])
        dk_spool.finish(claimed)
        for folder in ("pending", "running", "rejected"):
            with self.subTest(folder=folder):
                self.assertEqual(list((self.state / folder).iterdir()), [])


class StrandedTests(StateCase):
    """``stranded`` lists the jobs left in running/; ``pending`` never touches them."""

    def strand(self, name: str = "a", tick: int = 1000) -> dk_spool.Job:
        """Enqueue one job at *tick* and claim it, as a drainer then stopped would."""
        (job,) = dk_spool.enqueue(self.state, [self.item(name)], fixed_clock(tick))
        return dk_spool.claim(job)

    def test_a_stranded_job_is_listed_in_place(self) -> None:
        stranded = self.strand()
        self.assertEqual(dk_spool.stranded(self.state), [stranded])
        self.assertTrue(stranded.path.is_file())

    def test_pending_leaves_a_stranded_job_where_it_is(self) -> None:
        stranded = self.strand()
        self.assertEqual(dk_spool.pending(self.state), [])
        self.assertTrue(stranded.path.is_file())

    def test_stranded_jobs_come_oldest_first(self) -> None:
        second = self.strand("b", tick=2000)
        first = self.strand("a", tick=1000)
        self.assertEqual(dk_spool.stranded(self.state), [first, second])

    def test_a_staging_file_in_running_is_ignored(self) -> None:
        self.strand()
        staging = self.state / "running" / ".x.json.tok.tmp"
        staging.write_bytes(b"")
        self.assertEqual(len(dk_spool.stranded(self.state)), 1)
        self.assertTrue(staging.exists())

    def test_a_file_in_running_that_is_not_a_job_is_rejected(self) -> None:
        dk_spool.pending(self.state)
        bad = self.state / "running" / "not-a-job.json"
        bad.write_bytes(b"{}")
        self.assertEqual(dk_spool.stranded(self.state), [])
        self.assertFalse(bad.exists())
        (moved,) = (self.state / "rejected").iterdir()
        self.assertEqual(rejected_origin(moved), "not-a-job.json")

    def test_a_fresh_state_folder_has_none(self) -> None:
        self.assertEqual(dk_spool.stranded(self.state), [])


#: How long a listing may take before a test calls it hung.
_LISTING_TIMEOUT_S = 10.0


def make_fifo(test: unittest.TestCase, path: Path) -> None:
    """Make a FIFO at *path*, or skip *test* on Windows, which has none."""
    if sys.platform == "win32":  # pragma: no cover - the suite runs on POSIX hosts
        test.skipTest("FIFOs are POSIX only")
    else:
        os.mkfifo(path, 0o600)


def release_fifo(fifo: Path) -> None:  # pragma: no cover - only for a hung listing
    """Open *fifo*'s writing end and close it, so a reader blocked opening it reads EOF."""
    if sys.platform != "win32":
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))


def listed_within_timeout(
    test: unittest.TestCase, fifo: Path, listing: Callable[[Path], list[dk_spool.Job]]
) -> list[dk_spool.Job]:
    """*listing*'s answer for the state folder above *fifo*, or a failure if it hangs.

    The listing runs on a thread. One blocked opening *fifo* is let go by opening the
    pipe's other end, so a regression fails the test instead of hanging the suite.
    """
    answers: list[list[dk_spool.Job]] = []
    worker = threading.Thread(
        target=lambda: answers.append(listing(fifo.parent.parent)), daemon=True
    )
    worker.start()
    worker.join(_LISTING_TIMEOUT_S)
    if worker.is_alive():  # pragma: no cover - reached only when the listing regresses
        release_fifo(fifo)
        worker.join(_LISTING_TIMEOUT_S)
        test.fail(f"listing hung on the pipe for {_LISTING_TIMEOUT_S} s")
    return answers[0]


class PlantCase(StateCase):
    """A state case that can plant a file of its own in pending/."""

    def plant(self, name: str, raw: bytes) -> Path:
        """Write *raw* as pending/*name* beside the real jobs."""
        path = self.state / "pending" / name
        path.write_bytes(raw)
        return path


class RejectTests(PlantCase):
    """A file in pending/ that is not a job is moved to rejected/; the rest still list."""

    def test_a_malformed_job_is_rejected_and_the_rest_list(self) -> None:
        jobs = dk_spool.enqueue(
            self.state, [self.item("a"), self.item("b")], counting_clock()
        )
        bad = self.plant(f"{_JOB_ID}.json", b"{not json")
        self.assertEqual(dk_spool.pending(self.state), jobs)
        self.assertFalse(bad.exists())
        self.assertEqual(rejected_file(self.state, bad.name).read_bytes(), b"{not json")

    def test_every_bad_shape_is_rejected(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        good = json.dumps({"item": "/x"}).encode()
        cases = {
            "notes.txt": good,
            "1-0123abcd.json": good,
            f"{_JOB_ID}.json": b"\xff",
        }
        for name, raw in cases.items():
            self.plant(name, raw)
        self.assertEqual(dk_spool.pending(self.state), [])
        self.assertEqual(
            sorted(rejected_origin(p) for p in (self.state / "rejected").iterdir()),
            sorted(cases),
        )

    def test_an_unreadable_entry_is_rejected(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        (self.state / "pending" / f"{_JOB_ID}.json").mkdir()
        self.assertEqual(dk_spool.pending(self.state), [])
        self.assertTrue(rejected_file(self.state, f"{_JOB_ID}.json").is_dir())

    def test_a_pipe_is_rejected_without_hanging(self) -> None:
        # A FIFO named like a job would block a plain open until a writer came, while
        # the drainer holds the drain lock.
        jobs = dk_spool.enqueue(self.state, [self.item("a")], counting_clock())
        fifo = self.state / "pending" / f"{_JOB_ID}.json"
        make_fifo(self, fifo)
        self.assertEqual(listed_within_timeout(self, fifo, dk_spool.pending), jobs)
        self.assertFalse(fifo.exists())
        self.assertTrue(
            stat.S_ISFIFO(rejected_file(self.state, fifo.name).lstat().st_mode)
        )

    def test_a_pipe_in_running_is_rejected_without_hanging(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        fifo = self.state / "running" / f"{_JOB_ID}.json"
        make_fifo(self, fifo)
        self.assertEqual(listed_within_timeout(self, fifo, dk_spool.stranded), [])
        self.assertTrue(
            stat.S_ISFIFO(rejected_file(self.state, fifo.name).lstat().st_mode)
        )

    @unittest.skipIf(sys.platform == "win32", "symlinks need privileges on Windows")
    def test_a_link_to_a_job_is_rejected(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        target = self.home / "elsewhere.json"
        target.write_bytes(json.dumps({"item": "/x"}).encode())
        (self.state / "pending" / f"{_JOB_ID}.json").symlink_to(target)
        self.assertEqual(dk_spool.pending(self.state), [])
        self.assertTrue(rejected_file(self.state, f"{_JOB_ID}.json").is_symlink())

    def test_a_staging_file_is_left_alone(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        staging = self.plant(f".{_JOB_ID}.json.tok.tmp", b"")
        self.assertEqual(dk_spool.pending(self.state), [])
        self.assertTrue(staging.exists())


class RejectCollisionTests(PlantCase):
    """A reject never overwrites, or is stopped by, an earlier one of the same name."""

    def test_two_rejects_of_one_name_both_survive(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        self.plant(f"{_JOB_ID}.json", b"first")
        dk_spool.pending(self.state)
        self.plant(f"{_JOB_ID}.json", b"second")
        dk_spool.pending(self.state)
        kept = sorted(p.read_bytes() for p in (self.state / "rejected").iterdir())
        self.assertEqual(kept, [b"first", b"second"])

    def test_a_same_named_folder_in_rejected_does_not_stop_the_listing(self) -> None:
        jobs = dk_spool.enqueue(self.state, [self.item("a")], fixed_clock())
        blocker = self.state / "rejected" / f"{_JOB_ID}.json"
        blocker.mkdir()
        (blocker / "inside").write_bytes(b"")
        self.plant(f"{_JOB_ID}.json", b"bad")
        self.assertEqual(dk_spool.pending(self.state), jobs)
        self.assertFalse((self.state / "pending" / f"{_JOB_ID}.json").exists())


class RaceTests(PlantCase):
    """An entry another process removes mid-listing is skipped, never raised."""

    def test_a_job_deleted_before_it_is_read_is_skipped(self) -> None:
        jobs = dk_spool.enqueue(
            self.state, [self.item("a"), self.item("b")], counting_clock()
        )
        real_read = dk_spool._read_capped

        def vanish_first(path: Path) -> bytes:
            if path == jobs[0].path:
                path.unlink()
            return real_read(path)

        with mock.patch.object(dk_spool, "_read_capped", side_effect=vanish_first):
            self.assertEqual(dk_spool.pending(self.state), jobs[1:])
        self.assertEqual(list((self.state / "rejected").iterdir()), [])

    def test_a_reject_that_vanishes_before_the_move_is_skipped(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        bad = self.plant(f"{_JOB_ID}.json", b"bad")
        real_parse = dk_spool.parse_job

        def vanish_then_refuse(path: Path, raw: bytes) -> dk_spool.Job:
            bad.unlink()
            return real_parse(path, raw)

        with mock.patch.object(dk_spool, "parse_job", side_effect=vanish_then_refuse):
            self.assertEqual(dk_spool.pending(self.state), [])
        self.assertEqual(list((self.state / "rejected").iterdir()), [])


class PendingNamesTests(PlantCase):
    """pending_names lists job file names in arrival order and changes nothing."""

    def test_missing_state_gives_nothing(self) -> None:
        self.assertEqual(dk_spool.pending_names(self.state), [])
        self.assertFalse(self.state.exists())

    def test_names_in_arrival_order(self) -> None:
        jobs = dk_spool.enqueue(
            self.state, [self.item(n) for n in "cab"], counting_clock()
        )
        self.assertEqual(
            dk_spool.pending_names(self.state), [job.path.name for job in jobs]
        )

    def test_no_side_effects(self) -> None:
        dk_spool.enqueue(self.state, [], fixed_clock())
        (self.state / "running" / f"{_JOB_ID}.json").write_bytes(b"{}")
        bad = self.plant("00000000000000000001-0123abcd.json", b"{not json")
        self.plant(".staging.json", b"")
        self.plant("notes.txt", b"")
        if sys.platform != "win32":
            for folder in ("", "pending"):
                (self.state / folder).chmod(0o750)
        self.assertEqual(dk_spool.pending_names(self.state), [bad.name])
        self.assertEqual(bad.read_bytes(), b"{not json")
        self.assertEqual(list((self.state / "rejected").iterdir()), [])
        self.assertTrue((self.state / "running" / f"{_JOB_ID}.json").exists())
        if sys.platform != "win32":
            for folder in ("", "pending"):
                with self.subTest(folder=folder):
                    mode = stat.S_IMODE((self.state / folder).stat().st_mode)
                    self.assertEqual(mode, 0o750)


class ParseJobTests(unittest.TestCase):
    """parse_job accepts one shape, with or without an action, and names what is wrong with any other."""

    def refused(self, name: str, raw: bytes) -> str:
        """The JobError message pending/*name* holding *raw* is refused with."""
        with self.assertRaises(dk_spool.JobError) as caught:
            dk_spool.parse_job(Path("/state/pending") / name, raw)
        return str(caught.exception)

    def test_a_good_job(self) -> None:
        item = Path("/a/b").resolve()
        path = Path("/state/pending") / f"{_JOB_ID}.json"
        job = dk_spool.parse_job(path, json.dumps({"item": str(item)}).encode())
        self.assertEqual(job, dk_spool.Job(_JOB_ID, item, path))

    def test_refusals(self) -> None:
        name = f"{_JOB_ID}.json"
        cases = {
            ("x.json", b'{"item": "/a"}'): "job id",
            (f"{_JOB_ID}.txt", b'{"item": "/a"}'): "job id",
            (name, b"\xff"): "not valid JSON",
            (name, b"[" * 60000): "not valid JSON",
            (name, b"[]"): "JSON object",
            (name, b'{"item": "/a", "x": 1}'): "nothing else",
            (name, b"{}"): "nothing else",
            (name, b'{"item": 3}'): "absolute path",
            (name, b'{"item": "rel"}'): "absolute path",
            (name, b'{"item": "/a\\u0000b"}'): "absolute path",
            (name, b" " * (dk_spool.MAX_JOB_BYTES + 1)): "larger",
        }
        for (job_name, raw), fragment in cases.items():
            with self.subTest(name=job_name, raw=raw[:20]):
                self.assertIn(fragment, self.refused(job_name, raw))


class ParseJobFuzzTests(unittest.TestCase):
    """parse_job never raises anything but JobError, on any name and any bytes."""

    @given(
        st.one_of(st.just(f"{_JOB_ID}.json"), st.text(max_size=40)),
        st.one_of(
            st.binary(max_size=256),
            st.builds(
                lambda item: json.dumps({"item": item}).encode(), st.text(max_size=40)
            ),
        ),
    )
    def test_fuzz_parse_job(self, name: str, raw: bytes) -> None:
        try:
            job = dk_spool.parse_job(
                Path("/state/pending") / name.replace("/", "_"), raw
            )
        except dk_spool.JobError:
            return
        assert job.item is not None
        self.assertTrue(job.item.is_absolute())
        self.assertRegex(job.job_id, dk_spool.JOB_ID_PATTERN.pattern)


class PendingFuzzTests(unittest.TestCase):
    """Whatever bytes land in pending/, a listing returns or rejects every one."""

    @given(st.binary(max_size=128))
    def test_any_job_file_lists_or_is_rejected(self, raw: bytes) -> None:
        with TemporaryDirectory() as scratch:
            state = Path(scratch)
            dk_spool.enqueue(state, [], fixed_clock())
            (state / "pending" / f"{_JOB_ID}.json").write_bytes(raw)
            listed = dk_spool.pending(state)
            rejected = list((state / "rejected").iterdir())
        self.assertEqual(len(listed) + len(rejected), 1)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
