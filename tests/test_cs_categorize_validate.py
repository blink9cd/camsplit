"""Tests for cs_categorize's checks: everything refused before any write.

Each refusal is shown to leave the whole test folder as it was, and every input file
byte for byte.
"""

from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
from _categorize_run import OrchestratorCase  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputError,
    MissingToolError,
    UsageError,
)


class ValidateTests(OrchestratorCase):
    def test_a_clips_folder_that_is_not_one_is_refused(self) -> None:
        message = self.assert_refused(InputError, self.tmp / "nowhere")
        self.assertIn("nowhere", message)

    def test_plan_and_splits_need_a_single_clips_folder(self) -> None:
        beach = self.add_tape("beach", fx.READINGS)
        for option in ("plan", "splits"):
            message = self.assert_refused(
                UsageError, self.tape.clips, beach.clips, **{option: self.tape.plan}
            )
            self.assertIn(f"--{option}", message)

    def test_an_explicit_plan_and_splits_are_used(self) -> None:
        outcome = self.run_on(plan=self.tape.plan, splits=self.tape.splits)
        self.assertEqual(len(outcome.records), 2)

    def test_a_folder_under_no_work_folder_needs_work(self) -> None:
        moved = self.tmp.resolve() / "elsewhere"
        shutil.copytree(self.tape.run, moved)
        message = self.assert_refused(UsageError, moved / "clips")
        self.assertIn("--work", message)

    def test_a_clips_folder_under_a_scratch_work_area_stays_inside_it(self) -> None:
        area = self.tmp.resolve() / "scratch" / "work" / "camsplit-family_tapes"
        run = area / "family" / "run-01"
        shutil.copytree(self.tape.run, run)
        outcome = self.run_on(run / "clips")
        self.assertEqual(outcome.run_dir, area / "categorized" / "run-01")
        self.assertFalse((area.parent / "categorized").exists())

    def test_an_explicit_work_folder_is_used(self) -> None:
        other = self.tmp / "other"
        outcome = self.run_on(work=other)
        self.assertEqual(outcome.run_dir, other.resolve() / "categorized" / "run-01")

    def test_a_work_folder_that_is_a_file_is_refused(self) -> None:
        other = self.tmp / "file"
        other.write_bytes(b"")
        self.assert_refused(UsageError, work=other)

    def test_a_work_folder_inside_an_input_folder_is_refused(self) -> None:
        message = self.assert_refused(UsageError, work=self.tape.clips)
        self.assertIn("inside an input folder", message)

    def test_min_confidence_must_be_a_share_above_0(self) -> None:
        for bad in (0.0, -0.5, 1.01, float("nan")):
            message = self.assert_refused(
                UsageError, settings=self.settings(min_confidence=bad)
            )
            self.assertIn("--min-confidence", message)
        self.assertEqual(
            len(self.run_on(settings=self.settings(min_confidence=1.0)).records), 2
        )

    def test_each_missing_program_is_named(self) -> None:
        required = self.settings(transcript="require")
        for tool in fx.TOOLS:
            path = fx.fake_tool_path(self.bin, tool)
            body = path.read_bytes()
            path.unlink()
            message = self.assert_refused(MissingToolError, settings=required)
            self.assertIn(tool, message)
            path.write_bytes(body)
            path.chmod(0o755)

    def test_a_missing_model_is_named_with_its_remedy(self) -> None:
        self.vad.unlink()
        message = self.assert_refused(
            MissingToolError, settings=self.settings(transcript="require")
        )
        self.assertIn("voice-activity model", message)
        self.assertIn("Setup models", message)

    def test_an_unreadable_clip_is_refused_before_any_write(self) -> None:
        clip = self.tape.clips / "family_clip01.mp4"
        if sys.platform == "win32":
            real_open = Path.open

            def deny(path: Path, *args: object, **kwargs: object) -> object:
                if path.resolve() == clip.resolve():
                    raise PermissionError("denied")
                return real_open(path, *args, **kwargs)  # type: ignore[call-overload]

            with (
                mock.patch.object(Path, "open", deny),
                self.assertRaises(InputError) as caught,
            ):
                self.run_on()
        else:
            clip.chmod(0)
            self.addCleanup(clip.chmod, 0o644)
            with self.assertRaises(InputError) as caught:
                self.run_on()
        self.assertIn(str(clip), str(caught.exception))
        self.assertFalse(self.categorized().exists())

    def test_work_inside_a_folder_of_only_unmatched_clips_is_refused(self) -> None:
        # Outside the plan's folder, so only the clips folder itself protects it.
        strays = self.tmp.resolve() / "strays"
        strays.mkdir()
        (strays / "stray.mp4").write_bytes(b"stray")
        message = self.assert_refused(
            UsageError, strays, plan=self.tape.plan, work=strays
        )
        self.assertIn("inside an input folder", message)

    def test_a_categorized_file_in_the_work_folder_is_refused(self) -> None:
        self.categorized().write_bytes(b"")
        message = self.assert_refused(UsageError)
        self.assertIn(str(self.categorized()), message)

    def test_link_across_volumes_is_refused_before_any_write(self) -> None:
        clips = self.tape.clips

        def device(path: Path) -> int:
            return 1 if path == clips else 2

        with mock.patch.object(cs_categorize, "_device", device):
            message = self.assert_refused(UsageError, settings=self.settings(link=True))
        self.assertIn("--link", message)
        self.assertIn("a copy needs no shared volume", message)

    def test_link_on_one_volume_reads_the_nearest_existing_folder(self) -> None:
        work = self.tmp / "new" / "work"
        outcome = self.run_on(work=work, settings=self.settings(link=True))
        self.assertTrue(outcome.run_dir.is_dir())

    def test_disambiguates_colliding_compact_tape_tags_under_clean_names(self) -> None:
        t1 = self.add_tape("summer_vacation_1997_tape_part_alpha", fx.READINGS)
        t2 = self.add_tape("summer_vacation_1997_tape_part_beta", fx.READINGS)
        settings = self.settings(clean_names=True, transcript="off", scene="off")
        outcome = self.run_on(t1.clips, t2.clips, settings=settings)
        self.assertTrue(all(r.ok for r in outcome.records))
        dests = [r.destination for r in outcome.records]
        self.assertEqual(len(set(dests)), len(dests))


if __name__ == "__main__":
    unittest.main()
