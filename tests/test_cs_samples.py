"""The hand run in samples/README.md: its committed files, its tables, and the run itself.

The committed `demo_recipe.json` must parse to the built-in demo recipe and
`demo.truth.json` must be byte for byte the truth `synth` writes for it, so neither can
drift from the code. The README's expected tables must state that truth. The
live half, which skips without ffmpeg, ffprobe, and tesseract, runs the README's own
command lines through `camsplit.main`, with this suite's own temporary folder standing
in for the README's `mktemp -d`, then checks the run against the truth within the same
0.25 s the live analyze suite allows: four clips, the three boundary kinds in order, one
rejection, and the last clip flagged short. It then stamps the committed reviewed
boundary list with the tape's fingerprint and runs the README's `evaluate --truth`,
whose printed lines must be the README's. Last it runs the README's `categorize
--no-transcript` on the clips: its run folder must hold the files the README lists, and
the third clip's text record must be `demo.categorize.txt`, apart from the span times and
the reading counts, which follow the detectors and so are masked on both sides.
The README's last five lines, which age the demo tape's picture and run `compare` on it
twice, the second time over a `--baseline`, then age its sound and run `compare --audio`,
are checked as text and parsed by camsplit's own parser, but not run: the hand run renders
every default picture filter, which takes minutes.
"""

from __future__ import annotations

import csv
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from itertools import takewhile
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_compare_variants  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_synth  # noqa: E402 - same bootstrap
import cs_truth  # noqa: E402 - same bootstrap
from cs_recipe import parse_recipe  # noqa: E402 - same bootstrap

SAMPLES = ROOT / "samples"
README = SAMPLES / "README.md"
SAMPLE_TEXT = SAMPLES / "demo.categorize.txt"
#: Every command line the README's shell blocks hold, in order, besides setting PY.
SET_DEMO = 'DEMO="$(mktemp -d "${TMPDIR:-/tmp}/camsplit.XXXXXX")/demo_area"'
MKDIR = 'mkdir -p "$DEMO/inputs"'
SYNTH = '"$PY" camsplit.py synth --out "$DEMO/inputs/demo.mp4"'
SPLIT = '"$PY" camsplit.py split --input "$DEMO/inputs/demo.mp4"'
MKDIR_REVIEWED = 'mkdir -p "$DEMO/reviewed"'
#: The README's line that fills the committed list's stand-in tape block in.
STAMP_PREFIX = '"$PY" -c \'import hashlib, json, pathlib, sys;'
EVALUATE = (
    '"$PY" camsplit.py evaluate --input "$DEMO/inputs/demo.mp4" '
    '--truth "$DEMO/reviewed/demo.boundaries.json" '
    '--plan "$DEMO/work/demo/run-01/plan.json"'
)
CATEGORIZE = (
    '"$PY" camsplit.py categorize '
    '--clips-dir "$DEMO/work/demo/run-01/clips" --no-transcript --no-scene'
)
#: The categorize run folder, relative to the README's demo area ($DEMO).
CATEGORIZED = Path("work", "categorized", "run-01")
#: The clip whose text record the sample commits: the one holding the rejected cut.
SAMPLE_TXT = Path("by_year", "2001", "2001-12-12_1925_demo_clip03.txt")
#: What the detectors decide in a text record: its span times and its reading counts.
MASKED = re.compile(r"\d{2}:\d{2}:\d{2}\.\d{3}|\d+ of \d+ readings agree, \d\.\d{2}")
#: The README's last five lines: age the demo tape, then compare cleanup filters on
#: it, and then two chroma shifts over a baseline of the steps before them; then age its
#: sound and compare the audio filters on that.
AGE = (
    'ffmpeg -v error -nostdin -n -i "$DEMO/inputs/demo.mp4" -vf '
    '"noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,chromashift=cbh=3:crh=3,'
    'drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill" -an -c:v libx264 '
    '-crf 18 -pix_fmt yuv420p "$DEMO/inputs/demo_aged.mp4"'
)
COMPARE = (
    '"$PY" camsplit.py compare '
    '--input "$DEMO/inputs/demo_aged.mp4" --start 2 --seconds 4'
)
BASELINE = (
    "bwdif=mode=send_frame:parity=auto:deint=all,"
    "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill"
)
COMPARE_BASELINE = (
    f'{COMPARE} --baseline "{BASELINE}" --variants \'[{{"name": "chroma_left_2", '
    '"filter": "chromashift=cbh=-2:crh=-2"}, {"name": "chroma_left_4", '
    '"filter": "chromashift=cbh=-4:crh=-4"}]\''
)
AGE_AUDIO = (
    'ffmpeg -v error -nostdin -n -i "$DEMO/inputs/demo.mp4" -filter_complex '
    '"anoisesrc=color=white:amplitude=0.006:sample_rate=48000[hiss];'
    "sine=frequency=60:sample_rate=48000,volume=0.5[hum];"
    '[0:a][hiss][hum]amix=inputs=3:duration=first:normalize=0[aged]" '
    '-map 0:v -map "[aged]" -c:v copy -c:a aac "$DEMO/inputs/demo_noisy.mp4"'
)
COMPARE_AUDIO = (
    '"$PY" camsplit.py compare '
    '--input "$DEMO/inputs/demo_noisy.mp4" --start 2 --seconds 4 --audio'
)
#: The README's first line, which names the interpreter the rest run under.
SET_PY = 'PY="$PWD/.venv/bin/python"'
#: The live run must land every edge within this of the truth, as the analyze suite does.
# Includes the 0.1 s gap-edge guard added to keep sub-step snow/fade bleed out of clips.
LIVE_EDGE_TOLERANCE_S = 0.35
#: The run folder, relative to the README's demo area ($DEMO).
RUN = Path("work", "demo", "run-01")
#: The repository root, where the README's command lines are run from.
REPO_ROOT = ROOT
#: The bound on the README's list-stamping line, which only hashes the demo tape.
STAMP_TIMEOUT_S = 60


def _readme() -> str:
    """The README's text."""
    return README.read_text(encoding="utf-8")


def readme_commands() -> list[str]:
    """Every command line of the README's `bash` blocks, in order.

    Blank lines and comments (the blocks' shellcheck directives) are left out.
    """
    blocks = re.findall(r"```bash\n(.*?)```", _readme(), re.DOTALL)
    return [
        line
        for block in blocks
        for line in block.splitlines()
        if line.strip() and not line.startswith("#")
    ]


def readme_table(heading: str) -> list[list[str]]:
    """The body rows of the first table after `heading`, cells stripped of `|` and `."""
    lines = _readme().split(f"\n{heading}\n", 1)[1].splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("|"))
    body = takewhile(lambda line: line.startswith("|"), lines[start + 2 :])
    return [
        [cell.strip().strip("`") for cell in row.strip("|").split("|")] for row in body
    ]


def readme_blocks() -> list[list[str]]:
    """The lines of each of the README's `text` blocks, in order."""
    blocks = re.findall(r"```text\n(.*?)```", _readme(), re.DOTALL)
    return [block.splitlines() for block in blocks]


def readme_output() -> list[str]:
    """The README's first `text` block: what its evaluate prints."""
    return readme_blocks()[0]


def readme_tree() -> list[str]:
    """The README's second `text` block: the files its categorize run folder holds."""
    return readme_blocks()[1]


def masked(text: str) -> str:
    """`text` with the times and counts the detectors decide hidden."""
    return MASKED.sub("#", text)


def run_stamp(line: str, demo: Path) -> int:
    """Run the README's stamping line from the repository root, with this interpreter."""
    argv = shlex.split(line.replace("$DEMO", str(demo)))
    done = subprocess.run(
        [sys.executable, *argv[1:]], cwd=REPO_ROOT, check=False, timeout=STAMP_TIMEOUT_S
    )
    return done.returncode


def argv_of(line: str, demo: Path) -> list[str]:
    """The camsplit arguments of one README command line, with `demo` as its `$DEMO`."""
    return shlex.split(line.replace("$DEMO", str(demo)))[2:]


def edges(boundary: dict[str, Any]) -> tuple[float, float]:
    """A truth boundary's (start, end); a cut's single `at` is both."""
    at: Any = boundary.get("at")  # absent from a gap, which has its own start and end
    return float(boundary.get("start", at)), float(boundary.get("end", at))


def truth() -> dict[str, list[dict[str, Any]]]:
    """The demo recipe's truth, read back as the committed file holds it.

    Typed loosely on purpose: it is parsed JSON, and each test reads the keys it names.
    """
    doc = json.loads(json.dumps(cs_synth.truth_of(cs_synth.DEFAULT_RECIPE)))
    assert isinstance(doc, dict)
    return doc


class CommittedSampleTests(unittest.TestCase):
    def test_the_recipe_file_is_the_built_in_demo_recipe(self) -> None:
        text = (SAMPLES / "demo_recipe.json").read_text(encoding="utf-8")
        self.assertEqual(parse_recipe(text), cs_synth.DEFAULT_RECIPE)

    def test_the_truth_file_is_what_synth_writes_for_the_demo_recipe(self) -> None:
        want = json.dumps(cs_synth.truth_of(cs_synth.DEFAULT_RECIPE), indent=2) + "\n"
        got = (SAMPLES / "demo.truth.json").read_text(encoding="utf-8")
        self.assertEqual(got, want)

    def test_the_readme_holds_the_commands_the_live_run_runs(self) -> None:
        *first, stamp, evaluate, categorize, age, compare, based, aged, heard = (
            readme_commands()
        )
        self.assertEqual(first, [SET_PY, SET_DEMO, MKDIR, SYNTH, SPLIT, MKDIR_REVIEWED])
        self.assertTrue(stamp.startswith(STAMP_PREFIX))
        self.assertEqual(evaluate, EVALUATE)
        self.assertEqual(
            (categorize, age, compare, based, aged, heard),
            (CATEGORIZE, AGE, COMPARE, COMPARE_BASELINE, AGE_AUDIO, COMPARE_AUDIO),
        )

    def test_the_sample_text_record_has_the_layout_and_the_clips_name(self) -> None:
        lines = SAMPLE_TEXT.read_text(encoding="utf-8").splitlines()
        labels = [line.split(":", 1)[0] for line in lines]
        self.assertEqual(
            labels,
            ["Clip", "Camera date", "Flags", "Title text", "Scene", "Transcript"],
        )
        self.assertIn("demo_clip03.mp4", lines[0])
        self.assertEqual(lines[4], "Scene:       not made (--no-scene)")
        self.assertIn("not made (--no-transcript)", lines[5])

    def test_the_readmes_compare_line_is_one_camsplit_accepts(self) -> None:
        args = camsplit.build_parser().parse_args(argv_of(COMPARE, Path("demo")))
        self.assertEqual(
            (args.command, args.input, args.start, args.seconds),
            ("compare", Path("demo", "inputs", "demo_aged.mp4"), 2.0, 4.0),
        )

    def test_the_readmes_baseline_line_parses_and_passes_its_checks(self) -> None:
        args = camsplit.build_parser().parse_args(
            argv_of(COMPARE_BASELINE, Path("demo"))
        )
        self.assertEqual(cs_compare_variants.parse_baseline(args.baseline), BASELINE)
        self.assertEqual(
            [v.name for v in cs_compare_variants.parse_variants(args.variants)],
            ["chroma_left_2", "chroma_left_4"],
        )

    def test_the_readmes_audio_line_is_an_audio_run_camsplit_accepts(self) -> None:
        args = camsplit.build_parser().parse_args(argv_of(COMPARE_AUDIO, Path("demo")))
        self.assertEqual(
            (args.input, args.start, args.seconds, args.audio, args.variants),
            (Path("demo", "inputs", "demo_noisy.mp4"), 2.0, 4.0, True, None),
        )

    def test_the_list_judges_the_truths_boundaries_and_its_rejection(self) -> None:
        listed = cs_truth.load_truth(SAMPLES / "demo.boundaries.json")
        want = sorted(
            [edges(b) for b in truth()["boundaries"]]
            + [(r["at"], r["at"]) for r in truth()["rejected"]]
        )
        self.assertEqual([(e.start, e.end) for e in listed.entries], want)
        self.assertEqual(listed.tape.name, "demo.mp4")

    def test_the_list_spells_each_judge_in_the_current_words(self) -> None:
        # Read raw: loading would map a legacy word to its current one and hide it.
        text = (SAMPLES / "demo.boundaries.json").read_text(encoding="utf-8")
        judges = {e["judged_by"] for e in json.loads(text)["entries"]}
        self.assertEqual(judges, {"self", "assisted"})


class ReadmeTableTests(unittest.TestCase):
    def test_the_clips_table_states_the_truths_clips(self) -> None:
        want = [
            [str(c["index"]), c["start"], c["end"], ", ".join(c["flags"])]
            for c in truth()["clips"]
        ]
        got = [
            [r[0], float(r[1]), float(r[2]), r[3]] for r in readme_table("### Clips")
        ]
        self.assertEqual(got, want)

    def test_the_boundaries_table_states_the_truths_boundaries(self) -> None:
        want = [(b["kind"], *edges(b)) for b in truth()["boundaries"]]
        got = [(r[1], float(r[2]), float(r[3])) for r in readme_table("### Boundaries")]
        self.assertEqual(got, want)

    def test_the_rejected_table_states_the_truths_rejection(self) -> None:
        want = [[r["at"], r["reason"]] for r in truth()["rejected"]]
        got = [[float(r[1]), r[2]] for r in readme_table("### Rejected")]
        self.assertEqual(got, want)


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in _cli_case.TOOLS),
    "ffmpeg, ffprobe and tesseract are needed for the live sample run",
)
class SampleRunTests(unittest.TestCase):
    # One run of the README's commands serves every assertion.
    codes: list[int]
    plan: cs_plan.Plan
    rows: list[dict[str, str]]
    written_truth: str
    has_report: bool
    evaluated: tuple[int, list[str]]
    evaluate_doc: dict[str, Any]
    demo: str
    categorized: tuple[int, list[str], str]

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # The README's DEMO line: demo_area inside a fresh temporary folder.
            demo = Path(tmp) / "demo_area"
            # The README's mkdir line, done here as mkdir -p would.
            Path(argv_of(MKDIR, demo)[0]).mkdir(parents=True)
            with mock.patch.object(cs_scratch, "LIVE_FSTAB", None):
                cls.codes = [
                    _cli_case.run_main(argv_of(line, demo))[0]
                    for line in (SYNTH, SPLIT)
                ]
            run = demo / RUN
            cls.plan = cs_plan.load_plan(run / "plan.json")
            with (run / "splits.csv").open(encoding="utf-8", newline="") as handle:
                cls.rows = list(csv.DictReader(handle))
            cls.written_truth = (demo / "inputs" / "demo.truth.json").read_text(
                encoding="utf-8"
            )
            cls.has_report = (run / "report.html").is_file()
            cls._evaluate_by_the_list(demo)
            cls._categorize(demo)

    @classmethod
    def _evaluate_by_the_list(cls, demo: Path) -> None:
        """Run the README's evaluate lines: make the folder, stamp the list, score."""
        stamp = next(c for c in readme_commands() if c.startswith(STAMP_PREFIX))
        Path(argv_of(MKDIR_REVIEWED, demo)[0]).mkdir()
        cls.codes.append(run_stamp(stamp, demo))
        code, out, _ = _cli_case.run_main(argv_of(EVALUATE, demo))
        cls.evaluated = (code, out.splitlines())
        cls.demo = str(demo)
        cls.evaluate_doc = json.loads(
            (demo / RUN / "evaluate.json").read_text(encoding="utf-8")
        )

    @classmethod
    def _categorize(cls, demo: Path) -> None:
        """Run the README's categorize; keep its code, its folder's files and a record."""
        code = _cli_case.run_main(argv_of(CATEGORIZE, demo))[0]
        folder = demo / CATEGORIZED
        files = sorted(
            p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
        )
        text = (folder / SAMPLE_TXT).read_text(encoding="utf-8")
        cls.categorized = (code, files, text)

    def test_both_commands_exit_0_and_the_report_is_written(self) -> None:
        self.assertEqual(self.codes, [0, 0, 0])
        self.assertTrue(self.has_report)

    def test_synth_writes_the_committed_truth(self) -> None:
        committed = (SAMPLES / "demo.truth.json").read_text(encoding="utf-8")
        self.assertEqual(self.written_truth, committed)

    def test_four_clips_each_within_tolerance_of_the_truth(self) -> None:
        clips = truth()["clips"]
        self.assertEqual(len(self.plan.clips), 4)
        for got, want in zip(self.plan.clips, clips, strict=True):
            with self.subTest(clip=got.index):
                self.assertAlmostEqual(
                    got.start, want["start"], delta=LIVE_EDGE_TOLERANCE_S
                )
                self.assertAlmostEqual(
                    got.end, want["end"], delta=LIVE_EDGE_TOLERANCE_S
                )

    def test_splits_csv_lists_the_plans_clips_and_flags_the_last_short(self) -> None:
        self.assertEqual(
            [(r["index"], float(r["start"]), r["flags"]) for r in self.rows],
            [
                (str(c.index), round(c.start, 3), ";".join(c.flags))
                for c in self.plan.clips
            ],
        )
        self.assertEqual([r["flags"] for r in self.rows], ["", "", "", "short"])

    def test_the_three_boundaries_match_the_truth_in_kind_order_and_place(self) -> None:
        boundaries = truth()["boundaries"]
        self.assertEqual(
            [b.kind for b in self.plan.boundaries], ["cut+clock", "gap", "cut+clock"]
        )
        for got, want in zip(self.plan.boundaries, boundaries, strict=True):
            with self.subTest(kind=got.kind):
                self.assertEqual(got.kind, want["kind"])
                start, end = edges(want)
                self.assertAlmostEqual(got.start, start, delta=LIVE_EDGE_TOLERANCE_S)
                self.assertAlmostEqual(got.end, end, delta=LIVE_EDGE_TOLERANCE_S)

    def test_the_one_continuous_cut_is_rejected(self) -> None:
        [want] = truth()["rejected"]
        [got] = self.plan.rejected
        self.assertEqual(got.reason, "clock continuous")
        self.assertAlmostEqual(got.t, want["at"], delta=LIVE_EDGE_TOLERANCE_S)

    def test_evaluate_by_the_list_prints_the_readmes_lines_and_exits_0(self) -> None:
        want = [line.replace("$DEMO", self.demo) for line in readme_output()]
        self.assertEqual(self.evaluated, (0, want))
        self.assertEqual(
            (self.evaluate_doc["hand"], self.evaluate_doc["truth"]["doubtful"]),
            (None, 1),
        )

    def test_categorize_exits_0_and_makes_the_files_the_readme_lists(self) -> None:
        code, files, _ = self.categorized
        self.assertEqual(code, 0)
        self.assertEqual(files, readme_tree())

    def test_categorize_writes_the_committed_text_record(self) -> None:
        text = SAMPLE_TEXT.read_text(encoding="utf-8")
        self.assertEqual(masked(self.categorized[2]), masked(text))


if __name__ == "__main__":
    unittest.main()
