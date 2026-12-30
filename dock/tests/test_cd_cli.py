"""Tests for cd_cli: the run, show, and report subcommands, against the fake camsplit."""

from __future__ import annotations

import argparse
import io
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - in tests/; puts the dock and camsplit on sys.path
from dock_case import FAKE_CAMSPLIT, PROJECT, entry  # noqa: E402 - same

import cd_cli  # noqa: E402 - on sys.path through dock_case


class CliTest(dock_case.JobCase):
    """Each subcommand, its settings argv routed, and its refusals."""

    def setUp(self) -> None:
        super().setUp()
        self.opened: list[list[str]] = []

    def open(self, argv: Sequence[str]) -> None:
        """The `open` seam: note the argv."""
        self.opened.append(list(argv))

    def main(self, *argv: str) -> tuple[int, str, str]:
        """Run the command line with *argv*; (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cd_cli.main(
                list(argv),
                camsplit_py=FAKE_CAMSPLIT,
                python=sys.executable,
                opener=self.open,
            )
        return code, out.getvalue(), err.getvalue()

    def run_tape(self, *settings: str) -> tuple[int, str, str]:
        """Run the tape with the work folder and *settings*."""
        self.script("split", self.cut())
        self.script("clean", self.cleaned())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        return self.main(
            "run", "--item", str(self.tape), "--work", str(self.work), *settings
        )

    def test_run_routes_each_setting_to_its_command(self) -> None:
        code, out, err = self.run_tape("--crf", "20", "--language", "-x", "--link")
        self.assertEqual(code, 0, err)
        self.assertIn("clips 1 · dated 1 · look 0", out)
        split, clean, categorize = self.calls()
        self.assertEqual(split[-3:], ["--no-clean", "--progress-lines", "--crf=20"])
        self.assertIn("--audio", clean)
        self.assertIn("--crf=20", clean)
        self.assertEqual(
            categorize[-3:], ["--progress-lines", "--language=-x", "--link"]
        )

    def test_a_setting_value_like_a_help_flag_is_passed_whole(self) -> None:
        code, out, err = self.run_tape("--language", "-hi")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls()[-1][-1], "--language=-hi")

    def test_a_setting_value_like_the_item_is_passed_whole(self) -> None:
        code, out, err = self.run_tape("--language", "--item=x")
        self.assertEqual(code, 0, err)
        split, _clean, categorize = self.calls()
        self.assertEqual(split[split.index("--input") + 1], str(self.tape))
        self.assertEqual(categorize[-1], "--language=--item=x")

    def test_the_item_may_be_joined_to_its_option(self) -> None:
        self.script("split", self.cut())
        self.script("clean", self.cleaned())
        self.script("categorize", self.categorized([entry("a.mp4")]))
        code, _out, err = self.main(
            "run", f"--item={self.tape}", "--work", str(self.work), "--crf", "20"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls()[0][-1], "--crf=20")

    def test_a_subcommands_help_still_works(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            cd_cli.main(["run", "--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--item", out.getvalue())

    def test_an_unknown_setting_is_a_usage_error(self) -> None:
        code, out, err = self.run_tape("--bogus")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "setting argv: --bogus is no option of either command\n")
        self.assertEqual(self.calls(), [])

    def test_show_and_report_open_the_finished_runs_folders(self) -> None:
        self.assertEqual(self.run_tape()[0], 0)
        item = ["--item", str(self.tape), "--work", str(self.work), "--crf", "20"]
        self.assertEqual(self.main("show", *item), (0, "shown 1\n", ""))
        self.assertEqual(self.main("report", *item), (0, "opened 1\n", ""))
        self.assertEqual(
            self.opened,
            [
                ["/usr/bin/open", "-R", "--", str(self.categorize_run / "by_year")],
                ["/usr/bin/open", "--", str(self.split_run / "report.html")],
            ],
        )

    def test_show_without_a_work_folder_is_refused(self) -> None:
        code, _out, err = self.main("show", "--item", str(self.tape))
        self.assertEqual((code, err), (2, "work folder: not set\n"))

    def test_the_item_is_required(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            self.main("run", "--work", str(self.work))
        self.assertEqual(caught.exception.code, 2)

    def test_help_names_the_prerequisites(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cd_cli.main(["--help"])
        self.assertIn("Prerequisites", out.getvalue())

    def test_doctor_and_setup_models_global_commands(self) -> None:
        from unittest import mock

        with mock.patch("cd_doctor.run_doctor", return_value=(0, [])) as doc_mock:
            code, _out, err = self.main(
                "doctor",
                "--work",
                str(self.work),
                "--caption-model",
                "qwen2.5vl:3b",
                "--whisper-model",
                "/tmp/w.bin",
                "--vad-model",
                "/tmp/v.bin",
                "--ollama-models",
                str(self.work),
            )
            self.assertEqual((code, err), (0, ""))
            doc_mock.assert_called_once()
            kwargs = doc_mock.call_args.kwargs
            self.assertEqual(kwargs["work"], self.work)
            self.assertEqual(kwargs["caption_model"], "qwen2.5vl:3b")
            self.assertEqual(kwargs["whisper_model"], Path("/tmp/w.bin"))
            self.assertEqual(kwargs["vad_model"], Path("/tmp/v.bin"))
            self.assertEqual(kwargs["ollama_models"], self.work)

        with mock.patch(
            "cd_setup_models.run_setup_models", return_value=(0, [])
        ) as setup_mock:
            code2, _out2, err2 = self.main(
                "setup-models",
                "--caption-model",
                "qwen2.5vl:3b",
                "--whisper-model",
                "/tmp/w.bin",
                "--vad-model",
                "/tmp/v.bin",
                "--ollama-models",
                str(self.work),
            )
            self.assertEqual((code2, err2), (0, ""))
            setup_mock.assert_called_once()
            setup_kwargs = setup_mock.call_args.kwargs
            self.assertEqual(setup_kwargs["whisper_model"], Path("/tmp/w.bin"))
            self.assertEqual(setup_kwargs["vad_model"], Path("/tmp/v.bin"))
            self.assertEqual(setup_kwargs["ollama_models"], self.work)
            self.assertEqual(setup_kwargs["caption_model"], "qwen2.5vl:3b")

    def test_the_default_camsplit_is_the_projects_own(self) -> None:
        self.assertEqual(cd_cli.CAMSPLIT_PY, PROJECT / "camsplit.py")

    def test_review_defaults_rejects_zero_min_confidence(self) -> None:
        import cd_route

        routed_zero = cd_route.Routed(self.work, [], ["--min-confidence=0.0"])
        self.assertNotIn("min_confidence", cd_cli._global_defaults(routed_zero))
        routed_pos = cd_route.Routed(self.work, [], ["--min-confidence=0.5"])
        self.assertEqual(cd_cli._global_defaults(routed_pos)["min_confidence"], 0.5)


class ParserTest(unittest.TestCase):
    """The parser registers each subcommand by name, so a doc gate can read it."""

    def test_add_command_registers_a_subcommand_requiring_the_item(self) -> None:
        group = argparse.ArgumentParser().add_subparsers(dest="command")
        command = cd_cli.add_command(group, "show")
        self.assertIs(group.choices["show"], command)
        item = command.parse_args(["--item", "tape.mp4"]).item
        self.assertEqual(item, Path("tape.mp4"))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            command.parse_args([])

    def test_the_parser_registers_exactly_the_commands(self) -> None:
        group = next(
            action
            for action in cd_cli.build_parser()._actions
            if isinstance(action, argparse._SubParsersAction)
        )
        self.assertEqual(tuple(group.choices), cd_cli.COMMANDS)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
