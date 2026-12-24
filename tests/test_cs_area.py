"""Tests for cs_area: the inputs/work layout, refusals, numbering, fingerprints."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_area  # noqa: E402 - import follows the sys.path bootstrap above
import cs_scratch  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError, InputError, UsageError  # noqa: E402 - same bootstrap


class SlugTests(unittest.TestCase):
    def test_spaces_and_punctuation_become_single_underscores(self) -> None:
        self.assertEqual(cs_area.slug("My Tape  (2) - Final"), "my_tape_2_final")

    def test_empty_result_falls_back(self) -> None:
        self.assertEqual(cs_area.slug("!!!"), "tape")


class AreaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = self.tmp / "area" / "inputs" / "video1" / "raw" / "t.mp4"
        self.raw.parent.mkdir(parents=True)
        self.raw.write_bytes(b"data")

    def test_find_area_is_parent_of_nearest_inputs(self) -> None:
        self.assertEqual(cs_area.find_area(self.raw), (self.tmp / "area").resolve())

    def test_find_area_none_without_inputs_ancestor(self) -> None:
        loose = self.tmp / "loose.mp4"
        loose.write_bytes(b"x")
        self.assertIsNone(cs_area.find_area(loose))

    def test_work_root_defaults_beside_inputs_when_scratch_unconfigured(self) -> None:
        with mock.patch.object(cs_scratch, "default_work_dir", return_value=None):
            got = cs_area.work_root(self.raw, None)
        self.assertEqual(got, (self.tmp / "area" / "work").resolve())

    def test_work_root_routes_to_scratch_area_when_configured(self) -> None:
        routed = self.tmp / "scratch" / "work" / "camsplit-area"
        with mock.patch.object(
            cs_scratch, "default_work_dir", return_value=routed
        ) as lookup:
            got = cs_area.work_root(self.raw, None)
        lookup.assert_called_once_with("area")
        self.assertEqual(got, routed.resolve())

    def test_work_root_explicit_wins_and_is_resolved(self) -> None:
        explicit = self.tmp / "elsewhere" / ".." / "chosen"
        got = cs_area.work_root(self.raw, explicit)
        self.assertEqual(got, (self.tmp / "chosen").resolve())

    def test_work_root_requires_explicit_without_area(self) -> None:
        loose = self.tmp / "loose.mp4"
        loose.write_bytes(b"x")
        with self.assertRaisesRegex(UsageError, "--work"):
            cs_area.work_root(loose, None)

    def test_output_inside_inputs_is_refused(self) -> None:
        target = self.tmp / "area" / "inputs" / "video1" / "out"
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            cs_area.check_output_allowed(target, [self.raw])

    def test_output_at_the_inputs_folder_itself_is_refused(self) -> None:
        with self.assertRaises(UsageError):
            cs_area.check_output_allowed(self.tmp / "area" / "inputs", [self.raw])

    def test_output_through_symlink_into_inputs_is_refused(self) -> None:
        link = self.tmp / "sneaky"
        link.symlink_to(self.tmp / "area" / "inputs")
        with self.assertRaises(UsageError):
            cs_area.check_output_allowed(link / "x", [self.raw])

    def test_output_beside_inputs_is_allowed(self) -> None:
        cs_area.check_output_allowed(self.tmp / "area" / "work" / "t", [self.raw])

    def test_loose_input_refuses_its_own_folder(self) -> None:
        loose = self.tmp / "loose.mp4"
        loose.write_bytes(b"x")
        with self.assertRaises(UsageError):
            cs_area.check_output_allowed(self.tmp / "sub", [loose])

    def test_directory_input_protects_its_own_tree_but_allows_sibling(self) -> None:
        tapes_dir = self.tmp / "1998"
        (tapes_dir / "sub").mkdir(parents=True)
        for target in (tapes_dir, tapes_dir / "out", tapes_dir / "sub" / "work"):
            with self.subTest(target=target), self.assertRaises(UsageError):
                cs_area.check_output_allowed(target, [tapes_dir])
        cs_area.check_output_allowed(self.tmp / "1998-work", [tapes_dir])

    def test_work_root_for_input_dir_without_inputs_defaults_to_sibling_or_scratch(
        self,
    ) -> None:
        tapes_dir = self.tmp / "1998"
        tape = tapes_dir / "tape1.mp4"
        tapes_dir.mkdir()
        tape.write_bytes(b"x")
        with mock.patch.object(cs_scratch, "default_work_dir", return_value=None):
            got = cs_area.work_root(tape, None, input_dir=tapes_dir)
        self.assertEqual(got, (self.tmp / "1998-work").resolve())

        routed = self.tmp / "scratch" / "work" / "camsplit-1998"
        with mock.patch.object(
            cs_scratch, "default_work_dir", return_value=routed
        ) as lookup:
            got_scratch = cs_area.work_root(tape, None, input_dir=tapes_dir)
        lookup.assert_called_once_with("1998")
        self.assertEqual(got_scratch, routed.resolve())

    def test_mark_work_root_creates_marker_and_refuses_non_regular_marker(self) -> None:
        work = self.tmp / "out_work"
        marker = cs_area.mark_work_root(work)
        self.assertEqual(marker, work / cs_area.WORK_MARKER)
        self.assertTrue(marker.is_file())
        # Idempotent when already present.
        self.assertEqual(cs_area.mark_work_root(work), marker)

        bad_work = self.tmp / "bad_work"
        (bad_work / cs_area.WORK_MARKER).mkdir(parents=True)
        with self.assertRaises(UsageError):
            cs_area.mark_work_root(bad_work)


class CaseVariantTests(unittest.TestCase):
    def test_case_variant_of_inputs_is_refused(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = tmp / "area" / "inputs" / "v" / "t.mp4"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"x")
        variant = tmp / "area" / "INPUTS"
        if not variant.exists():
            self.skipTest("filesystem is case-sensitive: INPUTS is another folder")
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            cs_area.check_output_allowed(variant / "v" / "out", [raw])


class CaseSpelledInputsTests(unittest.TestCase):
    """An inputs folder is known by what is on disk, not by how it was typed."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        real = self.tmp / "area" / "inputs" / "v" / "t.mp4"
        real.parent.mkdir(parents=True)
        real.write_bytes(b"x")
        (self.tmp / "other" / "inputs").mkdir(parents=True)
        if not (self.tmp / "area" / "INPUTS").exists():
            self.skipTest("filesystem is case-sensitive: INPUTS is another folder")
        self.given = self.tmp / "area" / "INPUTS" / "v" / "t.mp4"

    def test_input_typed_in_another_case_keeps_its_area(self) -> None:
        self.assertEqual(cs_area.find_area(self.given), (self.tmp / "area").resolve())

    def test_input_typed_in_another_case_protects_the_real_folder(self) -> None:
        area = self.tmp / "area"
        for target in (area / "INPUTS" / "w" / "x", area / "inputs" / "w" / "x"):
            with self.subTest(target=target), self.assertRaises(UsageError):
                cs_area.check_output_allowed(target, [self.given])

    def test_case_variant_of_an_unrelated_inputs_folder_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            cs_area.check_output_allowed(
                self.tmp / "other" / "INPUTS" / "out", [self.given]
            )


class InputsFolderAsTargetTests(unittest.TestCase):
    def test_a_target_that_is_itself_an_inputs_folder_is_refused(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = tmp / "area" / "inputs" / "t.mp4"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"x")
        (tmp / "other" / "inputs").mkdir(parents=True)
        for target in (tmp / "other" / "inputs", tmp / "area" / "work" / "inputs"):
            with self.subTest(target=target):
                with self.assertRaisesRegex(UsageError, "inside an input folder"):
                    cs_area.check_output_allowed(target, [raw])


class SymlinkLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.footage = self.tmp / "ext" / "footage"
        self.footage.mkdir(parents=True)
        (self.footage / "tape.mp4").write_bytes(b"data")

    def test_linked_file_in_inputs_keeps_its_area_and_both_folders(self) -> None:
        # Layout A: area3/inputs/t.mp4 -> ext/footage/tape.mp4.
        inputs = self.tmp / "area3" / "inputs"
        inputs.mkdir(parents=True)
        link = inputs / "t.mp4"
        link.symlink_to(self.footage / "tape.mp4")
        self.assertEqual(cs_area.find_area(link), (self.tmp / "area3").resolve())
        alias = self.tmp / "alias"
        alias.symlink_to(inputs)
        for target in (alias / "sub", self.footage / "x", inputs / "sub"):
            with self.subTest(target=target), self.assertRaises(UsageError):
                cs_area.check_output_allowed(target, [link])

    def test_linked_inputs_folder_keeps_its_area(self) -> None:
        # Layout B: area2/inputs -> ext/footage, the footage on another volume.
        area = self.tmp / "area2"
        area.mkdir()
        (area / "inputs").symlink_to(self.footage)
        given = area / "inputs" / "tape.mp4"
        with mock.patch.object(cs_scratch, "default_work_dir", return_value=None):
            self.assertEqual(cs_area.work_root(given, None), (area / "work").resolve())
        with self.assertRaises(UsageError):
            cs_area.check_output_allowed(self.footage / "x", [given])
        cs_area.check_output_allowed(area / "work" / "t", [given])

    def test_link_from_outside_finds_the_area_of_its_target(self) -> None:
        raw = self.tmp / "area" / "inputs" / "t.mp4"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"x")
        loose = self.tmp / "loose.mp4"
        loose.symlink_to(raw)
        self.assertEqual(cs_area.find_area(loose), (self.tmp / "area").resolve())

    def test_link_into_a_subfolder_of_a_loose_input_folder_is_refused(self) -> None:
        loose_dir = self.tmp / "loose"
        (loose_dir / "sub1").mkdir(parents=True)
        loose = loose_dir / "t.mp4"
        loose.write_bytes(b"x")
        hop = self.tmp / "hop"
        hop.symlink_to(loose_dir / "sub1")
        with self.assertRaises(UsageError):
            cs_area.check_output_allowed(hop / "x", [loose])

    def test_missing_input_does_not_break_the_check(self) -> None:
        ghost = self.tmp / "area" / "inputs" / "ghost" / "t.mp4"
        cs_area.check_output_allowed(self.tmp / "area" / "work" / "t", [ghost])


class NestedInputsTests(unittest.TestCase):
    def test_every_inputs_ancestor_is_protected(self) -> None:
        # a4/inputs/x/inputs/t.mp4. The nearest inputs decides the area, so the
        # default work folder lands inside the outer inputs and is refused.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = tmp / "a4" / "inputs" / "x" / "inputs" / "t.mp4"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"x")
        with mock.patch.object(cs_scratch, "default_work_dir", return_value=None):
            default = cs_area.work_root(raw, None)
        self.assertEqual(default, (tmp / "a4" / "inputs" / "x" / "work").resolve())
        for target in (default / "t", tmp / "a4" / "inputs" / "y"):
            with self.subTest(target=target), self.assertRaises(UsageError):
                cs_area.check_output_allowed(target, [raw])
        cs_area.check_output_allowed(tmp / "a4" / "work" / "t", [raw])

    def test_any_target_under_a_folder_named_inputs_is_refused(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = tmp / "area" / "inputs" / "t.mp4"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"x")
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            cs_area.check_output_allowed(tmp / "other" / "inputs" / "out", [raw])


class NumberingTests(unittest.TestCase):
    def test_next_free_skips_a_dangling_symlink(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "clips").symlink_to(folder / "missing" / "newdir")
        self.assertEqual(cs_area.next_free(folder, "clips"), folder / "clips-2")

    def test_next_free_returns_the_bare_name_when_free(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertEqual(
            cs_area.next_free(folder, "plan", ".json"), folder / "plan.json"
        )

    def test_next_free_skips_used_names(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "clips").mkdir()
        (folder / "clips-2").mkdir()
        self.assertEqual(cs_area.next_free(folder, "clips"), folder / "clips-3")

    def test_claim_first_free_asks_again_when_a_name_is_taken_first(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        taken, free = folder / "clips", folder / "clips-2"
        taken.mkdir()
        proposals = iter([taken, free])
        got = cs_area.claim_first_free(lambda: next(proposals), Path.mkdir)
        self.assertEqual(got, free)
        self.assertTrue(free.is_dir())

    def test_new_run_dir_counts_up_and_creates(self) -> None:
        tape = Path(self.enterContext(tempfile.TemporaryDirectory()))
        first = cs_area.new_run_dir(tape)
        second = cs_area.new_run_dir(tape)
        self.assertEqual([first.name, second.name], ["run-01", "run-02"])
        self.assertTrue(second.is_dir())

    def test_new_run_dir_creates_a_missing_tape_folder(self) -> None:
        tape = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "work" / "my_tape"
        )
        self.assertEqual(cs_area.new_run_dir(tape), tape / "run-01")

    def test_new_run_dir_skips_a_run_another_process_already_made(self) -> None:
        # A concurrent run that created run-01 first, as a folder or even as a file, must
        # never be shared: mkdir itself is the test, so the existing name is skipped.
        tape = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tape / "run-01").mkdir()
        (tape / "run-02").write_bytes(b"")
        got = cs_area.new_run_dir(tape)
        self.assertEqual(got.name, "run-03")
        self.assertEqual(
            sorted(p.name for p in tape.iterdir()), ["run-01", "run-02", "run-03"]
        )

    def test_new_run_dir_survives_a_creator_racing_past_any_exists_check(self) -> None:
        # exists() answering False for a taken name is what a racing creator looks like to
        # a check-then-mkdir: the name was free when checked and taken by the mkdir. An
        # exists()-based version raises FileExistsError here; mkdir-as-test moves on.
        tape = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tape / "run-01").mkdir()
        with mock.patch.object(Path, "exists", return_value=False):
            got = cs_area.new_run_dir(tape)
        self.assertEqual(got.name, "run-02")


class FingerprintTests(unittest.TestCase):
    def test_unchanged_file_passes(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "f.bin"
        path.write_bytes(b"abc")
        cs_area.confirm_unchanged(path, cs_area.fingerprint(path))

    def test_fingerprint_records_size_mtime_and_hash(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "empty.bin"
        path.write_bytes(b"")
        got = cs_area.fingerprint(path)
        self.assertEqual(got.size, 0)
        self.assertEqual(got.mtime_ns, path.stat().st_mtime_ns)
        self.assertEqual(
            got.sha256,
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        )

    def test_an_inputs_fingerprint_is_its_fingerprint(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "f.bin"
        path.write_bytes(b"abc")
        self.assertEqual(cs_area.fingerprint_input(path), cs_area.fingerprint(path))

    def test_a_missing_input_is_an_input_error_naming_it(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent.mp4"
        with self.assertRaises(InputError) as caught:
            cs_area.fingerprint_input(path)
        self.assertIn(f"cannot read {path}", str(caught.exception))
        self.assertNotIsInstance(caught.exception, InputChangedError)

    def test_changed_content_fails_loudly(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "f.bin"
        path.write_bytes(b"abc")
        before = cs_area.fingerprint(path)
        path.write_bytes(b"abd")
        os.utime(path, ns=(before.mtime_ns, before.mtime_ns))
        with self.assertRaisesRegex(InputError, "changed"):
            cs_area.confirm_unchanged(path, before)

    def test_changed_input_raises_the_exit_1_error(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "f.bin"
        path.write_bytes(b"abc")
        before = cs_area.fingerprint(path)
        path.write_bytes(b"abcd")
        with self.assertRaises(InputChangedError) as caught:
            cs_area.confirm_unchanged(path, before)
        self.assertEqual(caught.exception.exit_code, 1)

    def test_input_deleted_mid_run_raises_the_exit_1_error(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "f.bin"
        path.write_bytes(b"abc")
        before = cs_area.fingerprint(path)
        path.unlink()
        with self.assertRaisesRegex(InputChangedError, "changed") as caught:
            cs_area.confirm_unchanged(path, before)
        self.assertEqual(caught.exception.exit_code, 1)
        self.assertIsInstance(caught.exception.__cause__, OSError)


if __name__ == "__main__":
    unittest.main()
