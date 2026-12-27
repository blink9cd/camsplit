"""Tests for cd_route: the option tables and splitting the settings argv between commands."""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402, F401 - in tests/; puts the dock and camsplit on sys.path

import camsplit  # noqa: E402 - on sys.path through dock_case
import cd_route  # noqa: E402 - on sys.path through dock_case

SPLIT = {"--crf": 1, "--preset": 1}
CATEGORIZE = {"--link": 0, "--language": 1, "--no-scene": 0}


def _parser() -> argparse.ArgumentParser:
    """A parser with every action kind the tables meet, and two app-supplied options."""
    parser = argparse.ArgumentParser(prog="example")
    parser.add_argument("--input", action="append")
    parser.add_argument("--progress-lines", action="store_true")
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--link", action="store_true")
    parser.add_argument("--scene", dest="scene", action="store_const", const="on")
    parser.add_argument("--no-scene", dest="scene", action="store_const", const="off")
    parser.add_argument("-q", "--quiet", action="store_false")
    return parser


class OptionTableTest(unittest.TestCase):
    """Each option string to its value count, help and app-supplied ones left out."""

    def test_flags_count_zero_and_values_count_one(self) -> None:
        self.assertEqual(
            cd_route.option_table(_parser()),
            {
                "--crf": 1,
                "--link": 0,
                "--scene": 0,
                "--no-scene": 0,
                "-q": 0,
                "--quiet": 0,
            },
        )

    def test_the_real_tables_leave_out_what_the_app_supplies(self) -> None:
        split, categorize = cd_route.command_tables(camsplit.build_parser())
        for table in (split, categorize):
            self.assertFalse(set(table) & cd_route.APP_SUPPLIED)
            self.assertNotIn("--help", table)
        self.assertEqual(split["--crf"], 1)
        self.assertEqual(categorize["--link"], 0)
        self.assertEqual(categorize["--no-transcript"], 0)
        self.assertEqual(categorize["--language"], 1)

    def test_no_option_belongs_to_both_commands(self) -> None:
        split, categorize = cd_route.command_tables(camsplit.build_parser())
        self.assertEqual(set(split) & set(categorize), set(cd_route.SHARED_FLAGS))

    def test_shared_resume_flag_routes_to_both_commands(self) -> None:
        parser = camsplit.build_parser()
        routed = cd_route.route(["--resume"], *cd_route.command_tables(parser))
        self.assertEqual(routed.split, ["--resume"])
        self.assertEqual(routed.categorize, ["--resume"])


class RouteTest(unittest.TestCase):
    """The argv walk: each option to its command, with its value taken whole."""

    def route(self, *argv: str) -> cd_route.Routed:
        """Route *argv* through the example tables."""
        return cd_route.route(argv, SPLIT, CATEGORIZE)

    def test_nothing_routes_to_nothing(self) -> None:
        self.assertEqual(
            self.route(), cd_route.Routed(None, [], [], clean="video+audio")
        )

    def test_each_option_goes_to_its_own_command_in_order(self) -> None:
        routed = self.route(
            "--link", "--crf", "20", "--language", "de", "--preset", "slow"
        )
        self.assertEqual(routed.split, ["--crf=20", "--preset=slow"])
        self.assertEqual(routed.categorize, ["--link", "--language=de"])
        self.assertIsNone(routed.work)

    def test_the_work_folder_is_taken_out(self) -> None:
        routed = self.route("--crf", "20", "--work", "/Videos/work", "--no-scene")
        self.assertEqual(routed.work, Path("/Videos/work"))
        self.assertEqual(routed.split, ["--crf=20"])
        self.assertEqual(routed.categorize, ["--no-scene"])

    def test_a_value_starting_with_a_dash_is_taken_whole(self) -> None:
        routed = self.route("--language", "--crf", "--crf", "-5")
        self.assertEqual(routed.categorize, ["--language=--crf"])
        self.assertEqual(routed.split, ["--crf=-5"])

    def test_camsplit_reads_a_routed_value_starting_with_a_dash_as_the_value(
        self,
    ) -> None:
        parser = camsplit.build_parser()
        routed = cd_route.route(
            ["--ollama-models", "--help", "--hiss-rms-db-min", "-1e-05"],
            *cd_route.command_tables(parser),
        )
        split = parser.parse_args(["split", "--input", "/tapes/a.mp4", *routed.split])
        categorize = parser.parse_args(
            ["categorize", "--clips-dir", "/work/clips", *routed.categorize]
        )
        self.assertEqual(categorize.ollama_models, Path("--help"))
        self.assertEqual(split.junk_hiss_rms_db_min, -1e-05)

    def test_a_value_with_spaces_stays_one_part(self) -> None:
        routed = self.route("--work", "/My Videos/work dir")
        self.assertEqual(routed.work, Path("/My Videos/work dir"))

    def test_an_unknown_option_is_refused(self) -> None:
        with self.assertRaises(cd_route.UsageError) as caught:
            self.route("--crf", "20", "--bogus")
        self.assertEqual(
            str(caught.exception),
            "setting argv: --bogus is no option of either command",
        )

    def test_an_option_both_commands_take_is_refused(self) -> None:
        with self.assertRaises(cd_route.UsageError) as caught:
            cd_route.route(["--crf", "1"], SPLIT, {"--crf": 1})
        self.assertEqual(
            str(caught.exception), "setting argv: --crf is an option of both commands"
        )

    def test_a_missing_value_is_refused(self) -> None:
        for argv in (("--crf",), ("--link", "--language"), ("--work",)):
            with (
                self.subTest(argv=argv),
                self.assertRaises(cd_route.UsageError) as caught,
            ):
                self.route(*argv)
            self.assertEqual(
                str(caught.exception), f"setting argv: {argv[-1]} needs a value"
            )

    def test_an_app_supplied_option_is_refused(self) -> None:
        split, categorize = cd_route.command_tables(camsplit.build_parser())
        with self.assertRaises(cd_route.UsageError):
            cd_route.route(["--input", "/x.mp4"], split, categorize)

    def test_dock_clean_routes_mode_and_refuses_unknown_mode(self) -> None:
        self.assertEqual(self.route().clean, "video+audio")
        self.assertIsNone(self.route("--dock-clean", "off").clean)
        self.assertEqual(self.route("--dock-clean", "video").clean, "video")
        self.assertEqual(self.route("--dock-clean", "video+audio").clean, "video+audio")
        with self.assertRaisesRegex(cd_route.UsageError, "bogus"):
            self.route("--dock-clean", "bogus")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
