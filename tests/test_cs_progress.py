"""Tests for cs_progress: the --progress-lines counters, their lines, and their option.

The lines are read by a later reader as `^(tape|clips): (step|clip) <n> of <total>$`, so
every form is held to that pattern here as well as to its exact text.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_progress  # noqa: E402 - import follows the sys.path bootstrap above

#: The pattern the Dock app's manifest matches a progress line with.
LINE = re.compile(
    r"^(?P<step>tape|cut|clips): (?:step|clip) (?P<done>\d+) of (?P<total>\d+)$"
)


class FlushCounter(io.StringIO):
    """A stdout stand-in that counts its flushes."""

    def __init__(self) -> None:
        super().__init__()
        self.flushes = 0

    def flush(self) -> None:
        self.flushes += 1
        super().flush()


class CounterTests(unittest.TestCase):
    def test_split_counts_eight_steps(self) -> None:
        self.assertEqual(cs_progress.SPLIT_STEPS, 8)

    def test_a_step_counter_prints_one_numbered_line_per_call(self) -> None:
        lines: list[str] = []
        announce = cs_progress.step_counter("tape", "step", 3, lines.append)
        self.assertEqual(lines, [])
        for _ in range(3):
            announce()
        self.assertEqual(
            lines, ["tape: step 1 of 3", "tape: step 2 of 3", "tape: step 3 of 3"]
        )

    def test_two_counters_count_apart(self) -> None:
        lines: list[str] = []
        first = cs_progress.step_counter("tape", "step", 8, lines.append)
        second = cs_progress.step_counter("tape", "step", 8, lines.append)
        first()
        second()
        first()
        self.assertEqual(
            lines, ["tape: step 1 of 8", "tape: step 1 of 8", "tape: step 2 of 8"]
        )

    def test_clip_line_names_the_clip_and_the_total(self) -> None:
        self.assertEqual(cs_progress.clip_line(3, 12), "clips: clip 3 of 12")
        self.assertEqual(cs_progress.cut_line(3, 12), "cut: clip 3 of 12")

    def test_every_line_matches_the_manifests_pattern(self) -> None:
        lines: list[str] = []
        cs_progress.step_counter("tape", "step", 8, lines.append)()
        for line in (*lines, cs_progress.cut_line(1, 2), cs_progress.clip_line(1, 2)):
            with self.subTest(line=line):
                self.assertIsNotNone(LINE.fullmatch(line))

    def test_silent_prints_nothing(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            cs_progress.silent()
        self.assertEqual(out.getvalue(), "")

    def test_print_flushed_writes_the_line_to_stdout_and_flushes(self) -> None:
        out = FlushCounter()
        with redirect_stdout(out):
            cs_progress.print_flushed("tape: step 1 of 8")
        self.assertEqual(out.getvalue(), "tape: step 1 of 8\n")
        self.assertGreaterEqual(out.flushes, 1)


class ClipCounterTests(unittest.TestCase):
    def test_no_hook_counts_nothing(self) -> None:
        self.assertIs(cs_progress.clip_counter(None, 4), cs_progress.silent)

    def test_the_hook_hears_each_clip_numbered_against_the_total(self) -> None:
        heard: list[tuple[int, int]] = []
        tick = cs_progress.clip_counter(lambda n, total: heard.append((n, total)), 2)
        tick()
        tick()
        self.assertEqual(heard, [(1, 2), (2, 2)])


class OptionTests(unittest.TestCase):
    def parse(self, *argv: str) -> argparse.Namespace:
        parser = argparse.ArgumentParser()
        cs_progress.add_option(parser)
        return parser.parse_args(list(argv))

    def test_the_option_is_off_unless_given(self) -> None:
        self.assertFalse(self.parse().progress_lines)
        self.assertTrue(self.parse("--progress-lines").progress_lines)

    def test_its_help_says_what_it_prints(self) -> None:
        parser = argparse.ArgumentParser()
        cs_progress.add_option(parser)
        text = " ".join(parser.format_help().split())
        self.assertIn(
            "--progress-lines prints one line per step as it starts, for a progress bar",
            text,
        )


if __name__ == "__main__":
    unittest.main()
