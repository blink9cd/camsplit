"""Tests for cs_categorize_inputs: a clips folder's plan, signals, splits rows, and clips."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_categorize_inputs as ci  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cut  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from _plan_fixtures import sample_plan  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from cs_plan import PlanClip  # noqa: E402 - same bootstrap
from cs_types import ClockReading, Signals  # noqa: E402 - same bootstrap

READINGS = (
    ClockReading(0.5, datetime(1997, 6, 14, 15, 41), "JUN 14 1997", date(1997, 6, 14)),
    ClockReading(12.0, None, "", None),
)
HEADER = ",".join(cs_cut.SPLITS_COLUMNS)
#: Longer than the csv module's default field size limit, so the reader itself refuses it.
PAST_FIELD_LIMIT = 200_000
#: An integer with more digits than any float holds, so it overflows a float conversion.
HUGE_DIGITS = 400


def signals_file(plan: cs_plan.Plan) -> cs_signals.SignalsFile:
    """A signals file for the plan's tape holding the two sample readings."""
    signals = Signals(
        duration=plan.tape.duration, step=0.5, junk=(), cuts=(), clock=READINGS
    )
    return cs_signals.SignalsFile(
        tape=plan.tape,
        slug=plan.slug,
        stamp_box=plan.stamp_box,
        settings={},
        tool_version="0.1.0",
        signals=signals,
    )


def row_line(index: int, file: str, start: float, end: float) -> str:
    """One splits row as cut writes it, with no flags and no first stamp."""
    clip = PlanClip(index, start, end, (), None)
    return cs_cut.splits_csv([(clip, file)]).decode("utf-8").splitlines()[1]


class RunCase(unittest.TestCase):
    """A run folder holding plan.json, signals.json, and a cut's clips and splits.csv."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved, as the loader resolves its paths: a temporary folder may sit behind a link.
        self.run_dir = Path(tmp.name).resolve() / "run"
        self.run_dir.mkdir()
        self.plan = sample_plan()
        cs_plan.save_plan(self.run_dir / "plan.json", self.plan)
        text = cs_signals.signals_to_text(signals_file(self.plan))
        (self.run_dir / "signals.json").write_text(text, encoding="utf-8", newline="\n")
        self.clips = self.make_cut("clips", "splits.csv")

    def make_cut(self, folder: str, splits: str) -> Path:
        """A clips folder with the plan's two clips, and its splits file beside the plan."""
        clips = self.run_dir / folder
        clips.mkdir()
        rows = []
        for clip in self.plan.clips:
            name = cs_cut.clip_name(self.plan.slug, clip.index)
            (clips / name).write_bytes(b"")
            rows.append((clip, f"{folder}/{name}"))
        (self.run_dir / splits).write_bytes(cs_cut.splits_csv(rows))
        return clips

    def write_splits(self, name: str, *lines: str) -> Path:
        """A splits file `name` beside the plan, with the header and `lines`."""
        path = self.run_dir / name
        path.write_text(
            "\n".join((HEADER, *lines)) + "\n", encoding="utf-8", newline="\n"
        )
        return path

    def load(
        self,
        clips: Path | None = None,
        *,
        plan: Path | None = None,
        splits: Path | None = None,
        use_latest_signals: bool = False,
    ) -> ci.TapeInputs:
        """Load the inputs of `clips` (the cut's folder by default)."""
        return ci.load_tape_inputs(
            clips or self.clips,
            plan=plan,
            splits=splits,
            use_latest_signals=use_latest_signals,
        )


class FindTests(RunCase):
    """The plan, signals, and splits file are found beside the clips folder."""

    def test_finds_everything(self) -> None:
        got = self.load()
        self.assertEqual(got.plan_path, self.run_dir / "plan.json")
        self.assertEqual(got.signals_path, self.run_dir / "signals.json")
        self.assertEqual(got.splits_path, self.run_dir / "splits.csv")
        self.assertEqual(got.readings, READINGS)
        self.assertEqual(got.unmatched, ())
        first, second = got.clips
        self.assertEqual(first.path, self.clips / "family_clip01.mp4")
        self.assertEqual(
            (first.tape_slug, first.tape_name, first.index, first.start, first.end),
            ("family", "tape.mp4", 1, 0.0, 10.0),
        )
        self.assertEqual(first.stamp_box, self.plan.stamp_box)
        self.assertEqual((second.index, second.start, second.end), (2, 11.5, 30.0))

    def test_relative_paths_are_resolved(self) -> None:
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.clips)
        got = self.load(Path("."))
        self.assertEqual(got.plan_path, (self.run_dir / "plan.json").resolve())
        self.assertEqual(got.splits_path, (self.run_dir / "splits.csv").resolve())
        self.assertEqual(len(got.clips), 2)
        os.chdir(self.run_dir)
        given_paths = self.load(
            Path("clips"), plan=Path("plan.json"), splits=Path("splits.csv")
        )
        self.assertEqual(given_paths.splits_path, got.splits_path)
        self.assertEqual(given_paths.clips_dir, self.clips.resolve())

    def test_explicit_plan_elsewhere(self) -> None:
        other = self.run_dir / "elsewhere"
        other.mkdir()
        for name in ("plan.json", "signals.json", "splits.csv"):
            (other / name).write_bytes((self.run_dir / name).read_bytes())
        (self.run_dir / "splits.csv").unlink()
        got = self.load(plan=other / "plan.json")
        self.assertEqual(got.signals_path, other / "signals.json")
        self.assertEqual(got.splits_path, other / "splits.csv")

    def test_missing_plan(self) -> None:
        (self.run_dir / "plan.json").unlink()
        with self.assertRaisesRegex(InputError, "plan.json"):
            self.load()

    def test_missing_signals(self) -> None:
        (self.run_dir / "signals.json").unlink()
        with self.assertRaisesRegex(InputError, "signals.json"):
            self.load()

    def test_missing_clips_folder(self) -> None:
        with self.assertRaisesRegex(InputError, "nowhere"):
            self.load(self.run_dir / "nowhere")

    def test_signals_for_another_tape(self) -> None:
        other = replace(self.plan.tape, size=self.plan.tape.size + 1)
        saved = replace(signals_file(self.plan), tape=other)
        path = self.run_dir / "signals.json"
        path.write_text(
            cs_signals.signals_to_text(saved), encoding="utf-8", newline="\n"
        )
        with self.assertRaisesRegex(InputError, "another tape"):
            self.load()

    def test_picks_the_splits_file_naming_the_folder(self) -> None:
        second = self.make_cut("clips-2", "splits-2.csv")
        self.assertEqual(self.load().splits_path, self.run_dir / "splits.csv")
        self.assertEqual(self.load(second).splits_path, self.run_dir / "splits-2.csv")

    def test_explicit_splits(self) -> None:
        path = self.write_splits("mine.csv", row_line(7, "x/family_clip01.mp4", 1, 2))
        got = self.load(splits=path)
        self.assertEqual(got.splits_path, path)
        self.assertEqual([c.index for c in got.clips], [7])
        self.assertEqual(got.unmatched, (self.clips / "family_clip02.mp4",))

    def test_two_files_naming_the_folder_is_a_usage_error(self) -> None:
        self.write_splits("splits-3.csv", row_line(1, "clips/family_clip01.mp4", 0, 10))
        with self.assertRaisesRegex(UsageError, "--splits"):
            self.load()

    def test_an_empty_splits_file_names_no_folder(self) -> None:
        self.write_splits("splits-3.csv")
        self.assertEqual(self.load().splits_path, self.run_dir / "splits.csv")

    def test_no_splits_file_beside_the_plan_is_refused(self) -> None:
        (self.run_dir / "splits.csv").unlink()
        with self.assertRaises(InputError) as caught:
            self.load()
        self.assertIn(str(self.run_dir), str(caught.exception))
        self.assertIn("--splits", str(caught.exception))

    def test_splits_read_is_every_file_read_or_the_one_given(self) -> None:
        self.make_cut("clips-2", "splits-2.csv")
        got = self.load()
        self.assertEqual(got.splits_path, self.run_dir / "splits.csv")
        self.assertEqual(
            got.splits_read,
            (self.run_dir / "splits-2.csv", self.run_dir / "splits.csv"),
        )
        path = self.write_splits("mine.csv", row_line(1, "x/family_clip01.mp4", 0, 5))
        self.assertEqual(self.load(splits=path).splits_read, (path,))


class CleanedCopyTests(RunCase):
    """A folder no splits file names is matched clip by clip across every splits file."""

    def setUp(self) -> None:
        super().setUp()
        self.copy = self.run_dir / "cleaned"
        self.copy.mkdir()
        for name in ("family_clip02.mp4", "family_clip01.mp4", "stray.mp4"):
            (self.copy / name).write_bytes(b"")

    def test_matched_by_name(self) -> None:
        self.make_cut("clips-2", "splits-2.csv")
        got = self.load(self.copy)
        self.assertIsNone(got.splits_path)
        self.assertEqual(
            [c.path.name for c in got.clips], ["family_clip01.mp4", "family_clip02.mp4"]
        )
        self.assertEqual(got.unmatched, (self.copy / "stray.mp4",))
        self.assertEqual(
            got.splits_read,
            (self.run_dir / "splits-2.csv", self.run_dir / "splits.csv"),
        )

    def test_two_spans_for_one_name_is_a_usage_error(self) -> None:
        self.write_splits(
            "splits-2.csv", row_line(1, "clips-2/family_clip01.mp4", 0, 9)
        )
        with self.assertRaisesRegex(UsageError, "family_clip01.mp4.*--splits"):
            self.load(self.copy)


class ClipFileTests(RunCase):
    """Clip files are the folder's regular .mp4 files, in tape order."""

    def test_only_regular_mp4_files(self) -> None:
        (self.clips / "notes.txt").write_bytes(b"")
        (self.clips / "sub.mp4").mkdir()
        self.assertEqual(len(self.load().clips), 2)

    def test_a_leftover_part_file_is_not_a_clip(self) -> None:
        part = cs_cut.part_path(self.clips / "family_clip03.mp4")
        part.write_bytes(b"")
        got = self.load()
        self.assertEqual((len(got.clips), got.unmatched), (2, ()))

    def test_hidden_mp4_files_are_skipped(self) -> None:
        (self.clips / "._family_clip01.mp4").write_bytes(b"")
        (self.clips / ".hidden.mp4").write_bytes(b"")
        got = self.load()
        self.assertEqual((len(got.clips), got.unmatched), (2, ()))

    def test_unnamed_clip_is_unmatched(self) -> None:
        (self.clips / "family_clip10.mp4").write_bytes(b"")
        (self.clips / "family_clip9.mp4").write_bytes(b"")
        got = self.load()
        self.assertEqual(
            [p.name for p in got.unmatched], ["family_clip9.mp4", "family_clip10.mp4"]
        )

    def test_clips_in_tape_order(self) -> None:
        path = self.write_splits(
            "mine.csv",
            row_line(1, "clips/family_clip01.mp4", 20, 30),
            row_line(2, "clips/family_clip02.mp4", 0, 10),
        )
        got = self.load(splits=path)
        self.assertEqual([c.index for c in got.clips], [2, 1])


class SplitsReadTests(RunCase):
    """A splits file is refused when it is unreadable or any row is malformed."""

    def refused(self, *lines: str, header: str = HEADER) -> str:
        """The InputError message for a splits file holding `lines` under `header`."""
        path = self.run_dir / "bad.csv"
        path.write_text(
            "\n".join((header, *lines)) + "\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(InputError) as caught:
            self.load(splits=path)
        return str(caught.exception)

    def test_unreadable(self) -> None:
        with self.assertRaisesRegex(InputError, "absent.csv"):
            self.load(splits=self.run_dir / "absent.csv")

    def test_an_odd_name_is_spelled_as_it_is(self) -> None:
        # str(OSError) would show the no-break space escaped, as a backslash-x escape.
        path = self.run_dir / "a\u00a0b.csv"
        with self.assertRaises(InputError) as caught:
            ci.read_splits(path)
        self.assertIn(f": '{path}'", str(caught.exception))

    def test_not_utf8(self) -> None:
        path = self.run_dir / "bad.csv"
        path.write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(InputError, "bad.csv"):
            self.load(splits=path)

    def test_bad_header(self) -> None:
        self.assertIn("header", self.refused(header="index,file"))

    def test_empty_file(self) -> None:
        path = self.run_dir / "bad.csv"
        path.write_bytes(b"")
        with self.assertRaisesRegex(InputError, "header"):
            self.load(splits=path)

    def test_wrong_cell_count(self) -> None:
        self.assertIn("row 2", self.refused("1,clips/a.mp4,0,1"))

    def test_bad_numbers(self) -> None:
        for line in (
            "x,clips/a.mp4,0,1,1,,",
            "0,clips/a.mp4,0,1,1,,",
            "1,clips/a.mp4,zero,1,1,,",
            "1,clips/a.mp4,nan,1,1,,",
            "1,clips/a.mp4,-1,1,2,,",
            "1,clips/a.mp4,2,1,1,,",
            "1,clips/a.mp4,0,inf,1,,",
            "1" * HUGE_DIGITS + ",clips/a.mp4,0,1,1,,",
        ):
            with self.subTest(line=line):
                self.assertIn("row 2", self.refused(line))

    def test_a_span_past_a_week_is_refused(self) -> None:
        bound = ci.MAX_SPAN_S
        self.assertEqual(bound, 7 * 24 * 3600)
        path = self.write_splits(
            "mine.csv", row_line(1, "a/family_clip01.mp4", 0, bound)
        )
        self.assertEqual(self.load(splits=path).clips[0].end, bound)
        for end in (f"{bound + 0.001}", "1e306"):
            with self.subTest(end=end):
                message = self.refused(f"1,clips/family_clip01.mp4,0,{end},1,,")
                self.assertIn("row 2", message)
                self.assertIn("week", message)

    def test_unsafe_name(self) -> None:
        self.assertIn("..", self.refused("1,clips/..,0,1,1,,"))

    def test_name_twice(self) -> None:
        message = self.refused("1,clips/a.mp4,0,1,1,,", "2,clips/a.mp4,1,2,1,,")
        self.assertIn("twice", message)

    def test_csv_error(self) -> None:
        self.assertIn(
            "bad.csv", self.refused("1," + "x" * PAST_FIELD_LIMIT + ",0,1,1,,")
        )

    def test_blank_lines_are_skipped(self) -> None:
        path = self.write_splits(
            "mine.csv", "", row_line(1, "a/family_clip01.mp4", 0, 5)
        )
        self.assertEqual(len(self.load(splits=path).clips), 1)

    def test_inert_cells_are_read_back(self) -> None:
        path = self.write_splits("mine.csv", row_line(1, "-family_clip01.mp4", 0, 5))
        self.assertIn("'-family", path.read_text(encoding="utf-8"))
        (self.clips / "-family_clip01.mp4").write_bytes(b"")
        got = self.load(splits=path)
        self.assertEqual([c.path.name for c in got.clips], ["-family_clip01.mp4"])


class SafeNameTests(unittest.TestCase):
    """A splits cell's name may not climb out of the folder."""

    def test_refused(self) -> None:
        for cell in ("", "a/b", "a\\b", "..", "x..mp4", "0:"):
            with self.subTest(cell=cell), self.assertRaises(InputError):
                ci.safe_name(cell)

    def test_allowed(self) -> None:
        self.assertEqual(ci.safe_name("family_clip01.mp4"), "family_clip01.mp4")

    @given(st.text())
    def test_fuzz_safe_name(self, cell: str) -> None:
        try:
            name = ci.safe_name(cell)
        except InputError:
            return
        self.assertEqual(name, cell)
        self.assertEqual(Path(name).name, name)
        self.assertNotIn("..", name)


#: Numeric cells from short to far past any float's range.
_DIGIT_RUNS = st.integers(min_value=0, max_value=10**450).map(str)


def _numeric_row(index: str, start: str, end: str) -> str:
    """A splits file whose one row holds the given index, start, and end cells."""
    return f"{HEADER}\n{index},clips/a.mp4,{start},{end},1,,\n"


class ParseSplitsPropertyTests(unittest.TestCase):
    """Any text either parses to well-formed rows or is refused with InputError."""

    @given(
        st.text(max_size=200)
        | st.builds(lambda s: HEADER + "\n" + s, st.text())
        | st.builds(_numeric_row, _DIGIT_RUNS, _DIGIT_RUNS, _DIGIT_RUNS)
    )
    def test_fuzz_parse_splits(self, text: str) -> None:
        try:
            rows = ci.parse_splits(text)
        except InputError:
            return
        for row in rows:
            self.assertGreaterEqual(row.index, 1)
            self.assertLessEqual(0.0, row.start)
            self.assertLess(row.start, row.end)
            self.assertLessEqual(row.end, ci.MAX_SPAN_S)
            self.assertEqual(ci.safe_name(row.name), row.name)


if __name__ == "__main__":
    unittest.main()
