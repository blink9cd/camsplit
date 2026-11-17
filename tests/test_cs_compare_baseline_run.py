"""Tests for a compare run with --baseline: its measuring pass, its graphs, and its record.

The fakes are _compare_case's, so no real program runs. Its baseline pass answers a
picture half the clip's width at twice its frames, so a run that checked the videos
against the clip's own size or frame count would fail every variant.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import _compare_case  # noqa: E402 - same bootstrap
from _compare_case import SETTINGS, W, CompareCase  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap
from test_cs_compare_cli import CompareCliCase  # noqa: E402 - same bootstrap

BASELINE = "bwdif=mode=send_field,crop=iw/2:ih"
BASED = dataclasses.replace(SETTINGS, baseline=BASELINE)
BASED_FRAMES = 118


def _filter_of(argv: list[str]) -> str:
    """The -vf chain or -filter_complex graph an ffmpeg argv runs."""
    flag = "-vf" if "-vf" in argv else "-filter_complex"
    return argv[argv.index(flag) + 1]


class BaselineRunCase(CompareCase):
    def setUp(self) -> None:
        super().setUp()
        self.ffmpeg.stack = (2 * (W // 2), BASED_FRAMES)


class BaselineRunTests(BaselineRunCase):
    def test_idet_reads_the_source_then_the_baseline_is_measured(self) -> None:
        self._compare(BASED)
        ffmpeg_calls = [c for c in self.ffmpeg.calls if c[0] == "ffmpeg"]
        self.assertEqual(_filter_of(ffmpeg_calls[0]), "idet")
        self.assertEqual(_filter_of(ffmpeg_calls[1]), f"{BASELINE},idet")

    def test_every_picture_starts_from_the_baseline(self) -> None:
        _, results = self._compare(BASED)
        self.assertEqual([r.ok for r in results], [True, True])
        graphs = [_filter_of(c) for c in self.ffmpeg.calls[2:] if c[0] == "ffmpeg"]
        self.assertTrue(graphs[0].startswith(f"[0:v]{BASELINE},split=2[s0][s1];"))
        self.assertEqual(graphs[1], f"{BASELINE},hqdn3d=4")
        self.assertTrue(graphs[2].startswith(f"[0:v]{BASELINE},split=2[o][f];"))
        self.assertIn("[f]hqdn3d=4,split=", graphs[2])

    def test_the_json_names_the_baseline_and_gives_its_picture(self) -> None:
        folder, _ = self._compare(BASED)
        doc = self._doc(folder)
        self.assertEqual(
            doc["baseline"],
            {"filter": BASELINE,
             "idet": {"tff": 0, "bff": 0, "progressive": 118, "undetermined": 0,
                      "verdict": "progressive"}},
        )  # fmt: skip
        self.assertEqual(
            (doc["width"], doc["frames"], doc["picks"]), (W // 2, 118, [30, 88])
        )
        idet = doc["idet"]
        assert isinstance(idet, dict)
        self.assertEqual(idet["verdict"], "interlaced")
        page = (folder / "compare.html").read_text(encoding="utf-8")
        self.assertIn(f"<code>{BASELINE}</code>", page)

    def test_the_videos_are_checked_against_the_baselined_picture(self) -> None:
        self.ffmpeg.stack = (2 * W, BASED_FRAMES)
        _, results = self._compare(BASED)
        self.assertEqual(
            results[0].reason,
            "the filter changed the picture's size: the side-by-side video is "
            f"{2 * W}x480, not {W}x480",
        )

    def test_a_failing_measuring_pass_stops_the_run_before_any_folder(self) -> None:
        self.ffmpeg.fail_baseline = True
        with self.assertRaisesRegex(ProcessError, "No option name"):
            self._compare(BASED)
        self.assertFalse(self.work.exists())

    def test_a_baseline_past_a_cap_stops_the_run_before_any_folder(self) -> None:
        huge = f"Output #0, null:\n  Stream #0:0: Video: raw, {4 * W + 1}x480 ,\n"
        log = (
            huge
            + "Multi frame detection: TFF: 0 BFF: 0 Progressive: 9 Undetermined: 0\n"
        )
        with (
            mock.patch.object(_compare_case, "BASELINE_LOG", log),
            self.assertRaisesRegex(UsageError, "--baseline makes the picture wider"),
        ):
            self._compare(BASED)
        self.assertFalse(self.work.exists())

    def test_with_no_baseline_there_is_no_measuring_pass_and_none_recorded(
        self,
    ) -> None:
        self.ffmpeg.stack = (2 * W, 59)
        folder, _ = self._compare()
        self.assertFalse([c for c in self.ffmpeg.calls if ",idet" in " ".join(c)])
        self.assertIsNone(self._doc(folder)["baseline"])


class BaselineCliTests(CompareCliCase):
    def test_the_option_reaches_the_run(self) -> None:
        self.ffmpeg.stack = (2 * (W // 2), BASED_FRAMES)
        code, out, _ = self._main("--baseline", BASELINE)
        self.assertEqual(code, 0, out)
        folder = Path(out.splitlines()[-1].removeprefix("-> "))
        baseline = self._doc(folder)["baseline"]
        assert isinstance(baseline, dict)
        self.assertEqual(baseline["filter"], BASELINE)

    def test_a_refused_baseline_exits_2_naming_it_before_anything_runs(self) -> None:
        for chain in ["metadata=mode=print:file=c.mp4", "deshake=rx=8\\"]:
            with self.subTest(chain=chain):
                code, _, err = _cli_case.run_main(
                    ["compare", "--input", str(self.clip), "--baseline", chain]
                )
                self.assertEqual(code, 2)
                self.assertIn("--baseline:", err)
        self.assertEqual(self.ffmpeg.calls, [])


if __name__ == "__main__":
    unittest.main()
