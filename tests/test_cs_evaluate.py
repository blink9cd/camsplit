"""Tests for cs_evaluate: natural order, locating a hand clip, and scoring a plan."""

from __future__ import annotations

import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_evaluate  # noqa: E402 - same bootstrap
import cs_frames  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError, InputError  # noqa: E402 - same bootstrap
from cs_evaluate import HandResult, Located, Score  # noqa: E402 - same bootstrap
from cs_types import Boundary, ProbeFacts  # noqa: E402 - same bootstrap

#: The seed every random picture here is drawn from, so a failure reproduces.
SEED = 15
#: How many fingerprint slots the random tapes here hold.
RAW_FRAMES = 400
#: The window length of every planted fingerprint, in slots.
WINDOW = 30
#: Where the exact fingerprint is planted, and where its near-duplicate is.
PLANTED_AT, DUPLICATE_AT = 137, 60
#: The brightness the near-duplicate's later frames are shifted by.
DUPLICATE_SHIFT = 20
#: The static-opening construction: a static shot of STATIC_SLOTS slots, a
#: hand clip starting LEAD_SLOTS before the scene change, and sigma-1 noise on the tape
#: and, independently, on the clip. Each seed in STATIC_SEEDS is one trial.
STATIC_SLOTS, LEAD_SLOTS, BEFORE_SLOTS, AFTER_SLOTS = 200, 10, 50, 100
NOISE_SIGMA = 1.0
STATIC_SEEDS = range(20)


def _random_frames(count: int, rng: np.random.Generator) -> np.ndarray:
    """`count` random gray fingerprint frames."""
    shape = (count, cs_evaluate.FP_H, cs_evaluate.FP_W)
    return rng.integers(0, 256, size=shape, dtype=np.uint8)


def _noisy(frames: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """`frames` plus sigma-1 gaussian noise, back on the 0 to 255 grid."""
    noise = rng.normal(0.0, NOISE_SIGMA, size=frames.shape)
    return np.clip(np.rint(frames + noise), 0, 255).astype(np.uint8)


def _static_opening(seed: int) -> tuple[np.ndarray, np.ndarray, int]:
    """A tape with a long static shot, a clip opening on its last second, its start."""
    rng = np.random.default_rng(seed)
    still = _random_frames(1, rng)
    clean = np.concatenate(
        [
            _random_frames(BEFORE_SLOTS, rng),
            np.repeat(still, STATIC_SLOTS, axis=0),
            _random_frames(AFTER_SLOTS, rng),
        ]
    ).astype(np.float64)
    start = BEFORE_SLOTS + STATIC_SLOTS - LEAD_SLOTS
    clip = _noisy(clean[start : start + WINDOW], rng)
    return _noisy(clean, rng), clip, start


def _located(name: str, start: float, end: float) -> Located:
    """A located clip with no error."""
    return Located(name, start, end, 0.0)


class NaturalKeyTests(unittest.TestCase):
    def test_digit_runs_sort_by_their_number(self) -> None:
        names = ["10.mp4", "2.mp4", "1.mp4"]
        self.assertEqual(
            sorted(names, key=cs_evaluate.natural_key), ["1.mp4", "2.mp4", "10.mp4"]
        )

    def test_case_is_ignored_and_the_name_breaks_a_tie(self) -> None:
        names = ["b2.mp4", "B10.mp4", "a1.mp4", "clip01.mp4", "clip1.mp4"]
        self.assertEqual(
            sorted(names, key=cs_evaluate.natural_key),
            ["a1.mp4", "b2.mp4", "B10.mp4", "clip01.mp4", "clip1.mp4"],
        )

    def test_a_name_that_is_a_prefix_sorts_first(self) -> None:
        names = ["a1b2", "a1b"]
        self.assertEqual(sorted(names, key=cs_evaluate.natural_key), ["a1b", "a1b2"])

    @given(st.lists(st.text()))
    def test_fuzz_natural_key(self, names: list[str]) -> None:
        # Any names sort without a type error, and only equal names share a key.
        ordered = sorted(names, key=cs_evaluate.natural_key)
        self.assertEqual(sorted(ordered), sorted(names))
        keys = {cs_evaluate.natural_key(n) for n in names}
        self.assertEqual(len(keys), len(set(names)))


class LocateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rng = np.random.default_rng(SEED)
        self.raw = _random_frames(RAW_FRAMES, self.rng)
        self.fingerprint = self.raw[PLANTED_AT : PLANTED_AT + WINDOW].copy()

    def test_a_planted_fingerprint_is_found_with_no_error(self) -> None:
        offset, error = cs_evaluate.locate(self.fingerprint, self.raw)
        self.assertEqual(offset, PLANTED_AT)
        self.assertAlmostEqual(error, 0.0)

    def test_the_exact_match_beats_a_near_duplicate_earlier(self) -> None:
        # The duplicate shares the first frame exactly, so only the window tells them apart.
        near = self.fingerprint.astype(np.int16)
        near[1:] = np.clip(near[1:] + DUPLICATE_SHIFT, 0, 255)
        self.raw[DUPLICATE_AT : DUPLICATE_AT + WINDOW] = near.astype(np.uint8)
        offset, _ = cs_evaluate.locate(self.fingerprint, self.raw)
        self.assertEqual(offset, PLANTED_AT)

    def test_a_clip_opening_on_a_long_static_shot_is_found(self) -> None:
        # Every slot of the static shot ties on the first frame, so a first-frame-only
        # coarse pass keeps arbitrary ones and misses the true start.
        for seed in STATIC_SEEDS:
            raw, clip, start = _static_opening(seed)
            with self.subTest(seed=seed):
                offset, _ = cs_evaluate.locate(clip, raw)
                self.assertLessEqual(abs(offset - start), 1)

    def test_a_float32_tape_is_used_as_given(self) -> None:
        tape = self.raw.astype(np.float32)
        self.assertEqual(cs_evaluate.locate(self.fingerprint, tape)[0], PLANTED_AT)

    def test_noise_on_the_tape_is_the_error(self) -> None:
        noisy = np.clip(self.raw.astype(np.int16) + 2, 0, 255).astype(np.uint8)
        offset, error = cs_evaluate.locate(self.fingerprint, noisy)
        self.assertEqual(offset, PLANTED_AT)
        self.assertLess(error, 2.5)
        self.assertGreater(error, 1.5)

    def test_a_fingerprint_at_the_very_end_is_found(self) -> None:
        tail = self.raw[-WINDOW:].copy()
        self.assertEqual(cs_evaluate.locate(tail, self.raw)[0], RAW_FRAMES - WINDOW)

    def test_a_tape_shorter_than_the_coarse_keep_still_works(self) -> None:
        short = self.raw[: WINDOW + 5]
        self.assertEqual(cs_evaluate.locate(short[3 : 3 + WINDOW], short)[0], 3)

    def test_an_empty_or_too_long_fingerprint_is_an_input_error(self) -> None:
        for fingerprint in (self.raw[:0], np.concatenate([self.raw, self.raw[:1]])):
            with self.subTest(frames=len(fingerprint)):
                with self.assertRaises(InputError):
                    cs_evaluate.locate(fingerprint, self.raw)


class ReferenceCutsTests(unittest.TestCase):
    def test_each_junction_between_clips_is_a_cut(self) -> None:
        located = [
            _located("1", 0.0, 10.0),
            _located("2", 12.0, 20.0),
            _located("3", 20.0, 30.0),
        ]
        self.assertEqual(
            cs_evaluate.reference_cuts(located), [(10.0, 12.0), (20.0, 20.0)]
        )

    def test_a_slight_overlap_becomes_the_span_between(self) -> None:
        located = [_located("1", 0.0, 10.1), _located("2", 10.0, 20.0)]
        self.assertEqual(cs_evaluate.reference_cuts(located), [(10.0, 10.1)])

    def test_one_clip_or_none_has_no_cuts(self) -> None:
        self.assertEqual(cs_evaluate.reference_cuts([]), [])
        self.assertEqual(cs_evaluate.reference_cuts([_located("1", 0, 5)]), [])


class SequenceTests(unittest.TestCase):
    def test_clips_in_order_pass(self) -> None:
        slack = cs_evaluate.OVERLAP_SLACK_S
        cs_evaluate.check_sequence(
            [_located("1", 0.0, 10.0), _located("2", 10.0 - slack, 20.0)]
        )

    def test_a_clip_located_before_its_predecessor_names_both(self) -> None:
        with self.assertRaises(InputError) as caught:
            cs_evaluate.check_sequence(
                [_located("a.mp4", 10.0, 20.0), _located("b.mp4", 2.0, 5.0)]
            )
        self.assertIn("a.mp4", str(caught.exception))
        self.assertIn("b.mp4", str(caught.exception))
        self.assertIn("before", str(caught.exception))

    def test_a_clip_overlapping_its_predecessor_names_both(self) -> None:
        with self.assertRaises(InputError) as caught:
            cs_evaluate.check_sequence(
                [_located("a.mp4", 0.0, 10.0), _located("b.mp4", 9.0, 15.0)]
            )
        self.assertIn("a.mp4", str(caught.exception))
        self.assertIn("b.mp4", str(caught.exception))
        self.assertIn("overlaps", str(caught.exception))


class HandClipsTests(_fakes.FakeToolsCase):
    def test_only_visible_video_files_in_natural_order(self) -> None:
        hand = self.tmp / "hand"
        hand.mkdir()
        for name in ("10.mp4", "2.MOV", "1.mp4", "._1.mp4", "notes.txt", ".DS_Store"):
            (hand / name).write_bytes(b"x")
        (hand / "3.mp4").mkdir()
        got = [p.name for p in cs_evaluate.hand_clips(hand)]
        self.assertEqual(got, ["1.mp4", "2.MOV", "10.mp4"])

    def test_a_missing_or_empty_folder_is_an_input_error(self) -> None:
        empty = self.tmp / "empty"
        empty.mkdir()
        for folder in (self.tmp / "absent", empty):
            with self.subTest(folder=folder.name):
                with self.assertRaises(InputError) as caught:
                    cs_evaluate.hand_clips(folder)
                self.assertIn(str(folder), str(caught.exception))


TAPE_FACTS = ProbeFacts(duration=40.0, fps=10.0, width=720, height=480, has_audio=True)


class EvaluateCase(_fakes.FakeToolsCase):
    """A tape and two hand clips under inputs/, a plan under work/, decoding faked.

    The fake decoder hands back a random 40 s tape at the fingerprint rate, and each
    hand clip as the slice of it that `self.spans` names.
    """

    def setUp(self) -> None:
        super().setUp()
        self.rng = np.random.default_rng(SEED)
        frames = round(TAPE_FACTS.duration * cs_evaluate.FP_FPS)
        self.raw = _random_frames(frames, self.rng)
        inputs = self.tmp / "area" / "inputs"
        self.hand = inputs / "hand"
        self.hand.mkdir(parents=True)
        self.tape = inputs / "tape.mp4"
        self.tape.write_bytes(b"tape bytes")
        # Clip name to (first slot, slot count) in the tape.
        self.spans = {"1.mp4": (20, 100), "2.mp4": (150, 200)}
        for name in self.spans:
            (self.hand / name).write_bytes(name.encode())
        self.plan_path = self.tmp / "area" / "work" / "tape" / "run-01" / "plan.json"
        self.plan_path.parent.mkdir(parents=True)
        self._save_plan((Boundary(12.0, 15.0, "gap", "high", ""),))
        self.on_decode: dict[str, object] = {}
        self.enterContext(mock.patch.object(cs_probe, "probe", self._probe))
        self.enterContext(mock.patch.object(cs_frames, "iter_planes", self._planes))

    def _save_plan(self, boundaries: tuple[Boundary, ...]) -> None:
        """Write a plan for this case's tape holding `boundaries` and no clips."""
        plan = cs_plan.Plan(
            cs_plan.tape_id(self.tape, TAPE_FACTS), "tape", None, {}, boundaries,
            (), (), "0.1.0",
        )  # fmt: skip
        cs_plan.save_plan(self.plan_path, plan)

    def _probe(self, path: Path) -> ProbeFacts:
        """The tape's facts, or a hand clip's, its duration from its span."""
        if path == self.tape:
            return TAPE_FACTS
        _, count = self.spans[path.name]
        return ProbeFacts(count / cs_evaluate.FP_FPS, 10.0, 720, 480, True)

    def _planes(
        self, path: Path, **options: object
    ) -> Iterator[tuple[float, np.ndarray]]:
        """The fake decoder: check the options, run any hook, yield the frames."""
        self.assertEqual(
            (options["fps"], options["width"], options["height"]),
            (cs_evaluate.FP_FPS, cs_evaluate.FP_W, cs_evaluate.FP_H),
        )
        self.assertEqual((options["pix_fmt"], options["scale_flags"]), ("gray", "area"))
        hook = self.on_decode.get(path.name)
        if callable(hook):
            hook()
        if path == self.tape:
            frames = self.raw
        else:
            first, count = self.spans[path.name]
            frames = self.raw[first : first + count]
        for index, frame in enumerate(frames):
            yield index / cs_evaluate.FP_FPS, frame

    def evaluate(self) -> tuple[Score, list[Located]]:
        """Run cs_evaluate.evaluate on this case's hand clips with a 1 s tolerance."""
        got = cs_evaluate.evaluate(self.tape, self.plan_path, 1.0, hand_dir=self.hand)
        assert got.hand is not None and got.truth is None
        return got.hand.score, list(got.hand.located)


class EvaluateTests(EvaluateCase):
    def test_each_clip_is_located_and_the_plan_scored(self) -> None:
        got, located = self.evaluate()
        self.assertEqual(
            located,
            [Located("1.mp4", 2.0, 12.0, 0.0), Located("2.mp4", 15.0, 35.0, 0.0)],
        )
        self.assertEqual(got, Score(1.0, (0,), (), 0, 0))

    def test_the_span_runs_from_the_first_clip_to_the_last(self) -> None:
        # The clips lie at 2-12 and 15-35 s: the cuts at 1 and 35 s are outside and on
        # the edge, 20 s inside, and the gap at 12-15 s matches the one reference cut.
        self.plan_path.unlink()  # setUp's plan, a test fixture of our own
        self._save_plan(
            tuple(
                Boundary(a, b, "cut", "high", "")
                for a, b in ((1.0, 1.0), (12.0, 15.0), (20.0, 20.0), (35.0, 35.0))
            )
        )
        got, _ = self.evaluate()
        self.assertEqual((got.extra, got.extra_inside), (3, 2))

    def test_a_clip_with_no_frames_is_an_input_error_naming_it(self) -> None:
        self.spans["2.mp4"] = (0, 0)
        with self.assertRaises(InputError) as caught:
            self.evaluate()
        self.assertIn("2.mp4", str(caught.exception))

    def test_a_plan_for_another_tape_is_refused(self) -> None:
        self.tape.write_bytes(b"another tape")
        with self.assertRaises(InputError) as caught:
            self.evaluate()
        self.assertIn("different tape", str(caught.exception))

    def test_a_missing_tape_is_an_input_error_naming_it(self) -> None:
        self.tape.unlink()
        with self.assertRaises(InputError) as caught:
            self.evaluate()
        self.assertIn(str(self.tape), str(caught.exception))

    def test_clips_out_of_order_are_refused(self) -> None:
        self.spans = {"1.mp4": (150, 50), "2.mp4": (20, 50)}
        with self.assertRaises(InputError) as caught:
            self.evaluate()
        self.assertIn("1.mp4", str(caught.exception))

    def test_a_hand_clip_changed_mid_run_exits_1(self) -> None:
        self.on_decode["tape.mp4"] = lambda: (self.hand / "1.mp4").write_bytes(b"new")
        with self.assertRaises(InputChangedError) as caught:
            self.evaluate()
        self.assertEqual(caught.exception.exit_code, 1)
        self.assertIn("1.mp4", str(caught.exception))

    def test_a_clip_added_to_the_hand_folder_mid_run_exits_1(self) -> None:
        self.on_decode["2.mp4"] = lambda: (self.hand / "3.mp4").write_bytes(b"x")
        with self.assertRaises(InputChangedError) as caught:
            self.evaluate()
        self.assertIn(str(self.hand), str(caught.exception))


class ResultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.located = (_located("1.mp4", 1.5, 12.5), _located("2.mp4", 14.5, 20.0))
        self.reference = ((12.5, 14.5),)

    def test_the_hand_lines_name_each_clip_the_recall_misses_and_extras(self) -> None:
        hand = HandResult(Score(0.0, (), (0,), 2, 1), self.located, self.reference)
        self.assertEqual(
            cs_evaluate.hand_lines(hand),
            [
                "located 1.mp4 at 1.500-12.500 s (error 0.00)",
                "located 2.mp4 at 14.500-20.000 s (error 0.00)",
                "recall 0.00 (0 of 1 reference cuts matched)",
                "missed reference cut at 12.500-14.500 s",
                "extra boundaries: 2 (1 inside the hand-split span)",
            ],
        )

    def test_a_weak_match_is_warned_of_and_recorded(self) -> None:
        weak = cs_evaluate.WEAK_MATCH_ERROR + 0.5
        located = (self.located[0], Located("2.mp4", 14.5, 20.0, weak))
        hand = HandResult(Score(1.0, (0,), (), 0, 0), located, self.reference)
        lines = cs_evaluate.hand_lines(hand)
        self.assertIn(f"warning: 2.mp4 matches weakly (error {weak:.2f})", lines)
        self.assertFalse(any("1.mp4 matches weakly" in line for line in lines))
        entries = cs_evaluate.hand_doc(hand)["located"]
        assert isinstance(entries, list)
        self.assertEqual([c["weak"] for c in entries], [False, True])


class OptionTypeTests(unittest.TestCase):
    def test_nonnegative_takes_zero_and_up_and_refuses_the_rest(self) -> None:
        self.assertEqual(cs_evaluate.nonnegative("0"), 0.0)
        self.assertEqual(cs_evaluate.nonnegative("2.5"), 2.5)
        for text in ("-0.1", "nan", "inf", "x"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cs_evaluate.nonnegative(text)

    def test_fraction_takes_zero_to_one_and_refuses_the_rest(self) -> None:
        self.assertEqual(cs_evaluate.fraction("1"), 1.0)
        self.assertEqual(cs_evaluate.fraction("0"), 0.0)
        for text in ("1.01", "-0.5", "nan"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cs_evaluate.fraction(text)


if __name__ == "__main__":
    unittest.main()
