"""Tests for cs_compare_cli: a compare run, its refusals, and the command line.

The fakes are _compare_case's: ffmpeg, ffprobe and the clock, so no real program runs.
"""

from __future__ import annotations

import argparse
import functools
import itertools
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_compare_cli  # noqa: E402 - same bootstrap
import cs_compare_variants  # noqa: E402 - same bootstrap
from _compare_case import (  # noqa: E402 - same bootstrap
    REAL_COMPARE_CLIP,
    TWO,
    CompareCase,
    folder_files,
)
from cs_compare import CompareSettings  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    ProcessError,
    UsageError,
)


class CompareRunTests(CompareCase):
    def test_a_run_writes_every_still_video_and_both_pages(self) -> None:
        folder, results = self._compare()
        self.assertEqual(folder, self.work / "tape_one" / "compare")
        self.assertEqual(
            folder_files(folder),
            ["compare.html", "compare.json",
             "stills/original_01.png", "stills/original_02.png",
             "stills/shake_01.png", "stills/shake_02.png",
             "stills/soft_01.png", "stills/soft_02.png",
             "videos/shake.mp4", "videos/soft.mp4"],
        )  # fmt: skip
        self.assertEqual([r.ok for r in results], [True, True])
        self.assertEqual(self.reported, list(results))
        self.assertEqual(results[0].realtime, 4.0)
        self.assertEqual(results[0].filter_seconds, 0.5)
        self.assertEqual(results[0].video, "videos/soft.mp4")

    def test_the_json_records_the_run(self) -> None:
        folder, _ = self._compare()
        doc = self._doc(folder)
        self.assertEqual(doc["tool_version"], "9.9.9")
        self.assertEqual(doc["clip"], "Tape One.mp4")
        self.assertEqual((doc["start"], doc["seconds"], doc["frames"]), (1.0, 2.0, 59))
        self.assertEqual(doc["picks"], [15, 44])
        self.assertEqual(
            doc["idet"],
            {"tff": 40, "bff": 2, "progressive": 10, "undetermined": 7,
             "verdict": "interlaced"},
        )  # fmt: skip
        self.assertIn("soft", (folder / "compare.html").read_text(encoding="utf-8"))

    def test_the_calls_are_idet_the_original_stills_then_each_variant(self) -> None:
        self._compare()
        kinds = [
            "probe" if c[0] == "ffprobe" else "idet" if "idet" in c
            else "time" if "null" in c else "render" if "-c:v" in c else "stills"
            for c in self.ffmpeg.calls
        ]  # fmt: skip
        self.assertEqual(
            kinds,
            ["idet", "stills", "time", "render", "probe", "time", "render", "probe"],
        )

    def test_a_second_run_takes_the_next_free_folder(self) -> None:
        first, _ = self._compare()
        second, _ = self._compare()
        self.assertEqual((first.name, second.name), ("compare", "compare-2"))

    def test_an_explicit_work_folder_is_used(self) -> None:
        # A folder of its own: the clip's folder and every folder above it are refused.
        clip = self.tmp / "loose" / "loose.mp4"
        clip.parent.mkdir()
        clip.write_bytes(b"clip")
        self.clip = clip
        folder, _ = self._compare(work=self.tmp / "elsewhere")
        self.assertEqual(folder, self.tmp.resolve() / "elsewhere" / "loose" / "compare")

    def test_a_missing_idet_line_records_unknown(self) -> None:
        self.ffmpeg.idet = "nothing\n"
        folder, _ = self._compare()
        idet = self._doc(folder)["idet"]
        assert isinstance(idet, dict)
        self.assertEqual(idet["verdict"], "unknown")


class FailingVariantTests(CompareCase):
    def _assert_failed_cleanly(self, folder: Path, name: str) -> None:
        """No file of the variant `name` is left, the other variant's are."""
        left = folder_files(folder)
        self.assertFalse([f for f in left if f"/{name}" in f], left)
        self.assertIn("videos/shake.mp4", left)

    def test_a_failing_render_is_recorded_its_parts_removed_and_the_next_runs(
        self,
    ) -> None:
        self.ffmpeg.fail_render = {"hqdn3d=4"}
        folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        # The reason is the first line of ffmpeg's tail, the one naming the problem.
        self.assertEqual(results[0].reason, "ffmpeg exited 1: Input 1 height")
        self.assertEqual((results[0].stills, results[0].video), ((), None))
        self._assert_failed_cleanly(folder, "soft")
        variants = self._doc(folder)["variants"]
        assert isinstance(variants, list)
        self.assertEqual([v["status"] for v in variants], ["FAIL", "OK"])

    def test_a_failing_timing_pass_skips_the_render(self) -> None:
        self.ffmpeg.fail_timing = {"hqdn3d=4"}
        folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertIn("No such filter", results[0].reason or "")
        renders = [c for c in self.ffmpeg.calls if "-c:v" in c]
        self.assertEqual(len(renders), 1)
        self._assert_failed_cleanly(folder, "soft")

    def test_a_render_hstack_refuses_is_explained_by_the_filtered_size(self) -> None:
        self.ffmpeg.fail_render = {"hqdn3d=4"}
        self.ffmpeg.halve = {"hqdn3d=4"}
        _, results = self._compare()
        self.assertEqual(
            results[0].reason,
            "the filter changed the picture's size: the filtered picture is 720x240, "
            "not 720x480",
        )

    def test_a_failing_size_probe_leaves_the_renders_own_reason(self) -> None:
        self.ffmpeg.fail_render = {"hqdn3d=4"}
        self.ffmpeg.fail_size = True
        _, results = self._compare()
        self.assertEqual(results[0].reason, "ffmpeg exited 1: Input 1 height")

    def test_a_filter_that_changes_the_picture_size_fails(self) -> None:
        self.ffmpeg.narrow = {"soft"}
        folder, results = self._compare()
        self.assertFalse(results[0].ok)
        self.assertEqual(
            results[0].reason,
            "the filter changed the picture's size: the side-by-side video is "
            "1080x480, not 1440x480",
        )
        self._assert_failed_cleanly(folder, "soft")

    def test_failing_original_stills_stop_the_run_and_leave_no_part(self) -> None:
        self.ffmpeg.fail_stills = True
        with self.assertRaisesRegex(ProcessError, "stills broke"):
            self._compare()
        folder = self.work / "tape_one" / "compare"
        self.assertEqual(folder_files(folder), [])

    def test_a_failing_idet_pass_stops_the_run_before_any_folder(self) -> None:
        self.ffmpeg.fail_idet = True
        with self.assertRaises(ProcessError):
            self._compare()
        self.assertFalse(self.work.exists())


class RefusalTests(CompareCase):
    def test_a_start_at_the_clips_end_is_refused_before_any_write(self) -> None:
        settings = CompareSettings(start=20.0, seconds=2.0, stills=2, variants=TWO)
        with self.assertRaisesRegex(UsageError, "--start"):
            self._compare(settings)
        self.assertEqual(self.ffmpeg.calls, [])
        self.assertFalse(self.work.exists())

    def test_a_clip_outside_an_inputs_folder_needs_work(self) -> None:
        self.clip = self.tmp / "loose.mp4"
        self.clip.write_bytes(b"clip")
        with self.assertRaisesRegex(UsageError, "--work"):
            self._compare()

    def test_a_work_folder_inside_the_inputs_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "input folder"):
            self._compare(work=self.inputs / "work")

    def test_a_name_another_program_claims_is_never_overwritten(self) -> None:
        folder = self.work / "tape_one" / "compare"
        self.ffmpeg.also_write = folder / "stills" / "original_01.png"
        with self.assertRaisesRegex(UsageError, "never overwritten"):
            self._compare()
        self.assertEqual(
            (folder / "stills" / "original_01.png").read_bytes(), b"another program's"
        )

    def test_a_page_name_another_program_claims_is_never_overwritten(self) -> None:
        taken = self.work / "tape_one" / "compare" / "compare.json"
        self.ffmpeg.also_write = taken
        with self.assertRaisesRegex(UsageError, "never overwritten"):
            self._compare()
        self.assertEqual(taken.read_bytes(), b"another program's")

    def test_an_input_changed_mid_run_raises_after_the_pages(self) -> None:
        self.ffmpeg.on_timing = [self.clip]
        with self.assertRaises(InputChangedError):
            self._compare()
        self.assertTrue((self.work / "tape_one" / "compare" / "compare.html").is_file())


class CompareCliCase(CompareCase):
    """camsplit.main with compare_clip bound to this case's fakes."""

    def setUp(self) -> None:
        super().setUp()
        bound = functools.partial(
            REAL_COMPARE_CLIP, runner=self.ffmpeg, prober=self.prober,
            clock=functools.partial(next, itertools.count(0.0, 0.5)),
        )  # fmt: skip
        self.enterContext(mock.patch.object(cs_compare_cli, "compare_clip", bound))

    def _main(self, *extra: str) -> tuple[int, str, str]:
        """Run `compare` on the clip over 2 s with 2 stills and the two variants."""
        variants = json.dumps([{"name": v.name, "filter": v.filter} for v in TWO])
        argv = ["compare", "--input", str(self.clip), "--start", "1",
                "--seconds", "2", "--stills", "2", "--variants", variants, *extra]  # fmt: skip
        return _cli_case.run_main(argv)


class CompareCliTests(CompareCliCase):
    def test_all_passing_prints_each_variant_then_the_folder_and_exits_0(self) -> None:
        code, out, _ = self._main()
        folder = self.work / "tape_one" / "compare"
        self.assertEqual(
            (code, out.splitlines()),
            (0, ["OK soft (4.00x real time)", "OK shake (4.00x real time)",
                 f"-> {folder}"]),
        )  # fmt: skip

    def test_a_failing_variant_prints_fail_and_exits_1(self) -> None:
        self.ffmpeg.fail_timing = {"deshake"}
        code, out, _ = self._main()
        self.assertEqual(code, 1)
        self.assertIn("FAIL shake: ffmpeg exited 1: No such filter 'deshake'", out)

    def test_a_failure_reason_holding_a_control_character_is_escaped(self) -> None:
        real_timing = self.ffmpeg._timing

        def timing(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "deshake" in argv:
                raise ProcessError("ffmpeg exited 1: x\x1b[2J\x07OK forged")
            return real_timing(argv)

        self.ffmpeg._timing = timing  # type: ignore[method-assign]
        _, out, _ = self._main()
        self.assertIn(
            "FAIL shake: ffmpeg exited 1: x\\x1b[2J\\x07OK forged", out.splitlines()
        )

    def test_an_input_changed_mid_run_exits_1(self) -> None:
        self.ffmpeg.on_timing = [self.clip]
        code, _, err = self._main()
        self.assertEqual(code, 1)
        self.assertIn("input changed", err)

    def test_bad_variants_exit_2_naming_the_variant(self) -> None:
        code, _, err = _cli_case.run_main(
            ["compare", "--input", str(self.clip), "--variants", '[{"name": "original",'
             ' "filter": "hqdn3d"}]']
        )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertIn("variant 1", err)

    def test_the_default_variants_are_used_when_none_are_given(self) -> None:
        code, out, _ = _cli_case.run_main(
            ["compare", "--input", str(self.clip), "--seconds", "2", "--stills", "2"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            [line.split()[1] for line in out.splitlines()[:-1]],
            [v.name for v in cs_compare_variants.DEFAULT_VARIANTS],
        )

    def test_a_missing_ffmpeg_exits_2_before_anything_runs(self) -> None:
        (self.bin / "ffmpeg").unlink()
        code, _, err = self._main()
        self.assertEqual(code, 2)
        self.assertIn("ffmpeg", err)
        self.assertEqual(self.ffmpeg.calls, [])

    def test_an_out_of_range_option_is_a_usage_error(self) -> None:
        for flag, value in (("--seconds", "121"), ("--stills", "9"), ("--start", "-1")):
            with (
                self.subTest(flag=flag),
                mock.patch("sys.stderr"),
                self.assertRaises(SystemExit) as caught,
            ):
                camsplit.main(["compare", "--input", str(self.clip), flag, value])
            self.assertEqual(caught.exception.code, 2)


class ParserTests(unittest.TestCase):
    def _compare_parser(self) -> argparse.ArgumentParser:
        """The parser build_parser() gives `compare`."""
        parser = camsplit.build_parser()
        [commands] = [
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        ]
        sub = commands.choices["compare"]
        assert isinstance(sub, argparse.ArgumentParser)
        return sub

    def test_compare_has_its_options_and_their_defaults(self) -> None:
        sub = self._compare_parser()
        self.assertEqual(
            {a.dest for a in sub._actions},
            {"help", "input", "work", "start", "seconds", "stills", "variants",
             "baseline", "audio"},
        )  # fmt: skip
        args = sub.parse_args(["--input", "c.mp4"])
        self.assertEqual(
            (
                args.work,
                args.start,
                args.seconds,
                args.stills,
                args.variants,
                args.baseline,
            ),
            (None, 0.0, 10.0, 3, None, None),
        )

    def test_the_help_names_the_prerequisites(self) -> None:
        self.assertIn("ffmpeg", self._compare_parser().format_help())

    def test_the_help_asks_for_libx264_only_for_a_picture_run(self) -> None:
        # An --audio run encodes no video, so the epilog must not demand the encoder
        # of every run; the epilog is read raw, before the help's line wrapping.
        epilog = self._compare_parser().epilog or ""
        self.assertIn("libx264 for a picture run", epilog)
        self.assertIn("an --audio run encodes no video", epilog)


if __name__ == "__main__":
    unittest.main()
