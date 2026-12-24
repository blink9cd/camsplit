"""Tests for cs_cuts: scene starts become cut candidates through a fake PySceneDetect, the
pair detector through fake frame scores, the detector registry, and live runs on synthetic
tapes."""

from __future__ import annotations

import importlib.util
import math
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth_write  # noqa: E402 - import follows the sys.path bootstrap above
import cs_types  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import InputError, UsageError  # noqa: E402 - import follows the sys.path bootstrap above
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above

# The live tape: rec pattern 0 for 3 s, then rec pattern 1 for 3 s, one hard cut at 3.0 s.
LIVE_RECIPE = (
    Segment("rec", 3.0, datetime(2000, 1, 1, 10, 0, 0), 0),
    Segment("rec", 3.0, datetime(2003, 6, 1, 18, 30, 0), 1),
)
LIVE_CUT_S = 3.0
# How far the detected cut may sit from the true one: a few frames of detector slop.
LIVE_TOLERANCE_S = 0.2
W, H = 320, 240
# How far a score of ours may sit from the library's: both come from the same arithmetic.
SCORE_EPS = 1e-9


class FakeTimecode:
    # Only the `seconds` property: 0.7.2 deprecates get_seconds(), so a call to it fails here.
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds


def fake_detect(scenes: list[tuple[float, float]]) -> cs_cuts.DetectFn:
    def _detect(
        *_args: object, **_kwargs: object
    ) -> list[tuple[FakeTimecode, FakeTimecode]]:
        return [(FakeTimecode(a), FakeTimecode(b)) for a, b in scenes]

    return _detect


class SceneDetectCutsTests(unittest.TestCase):
    def test_every_scene_start_but_the_first_is_a_cut(self) -> None:
        detector = cs_cuts.SceneDetectCuts(
            detect_fn=fake_detect([(0, 4.5), (4.5, 9.0), (9.0, 12.0)])
        )
        self.assertEqual([c.t for c in detector.detect(Path("x.mp4"))], [4.5, 9.0])
        self.assertTrue(
            all(c.source == "scenedetect" for c in detector.detect(Path("x.mp4")))
        )

    def test_single_scene_has_no_cuts(self) -> None:
        detector = cs_cuts.SceneDetectCuts(detect_fn=fake_detect([(0, 12.0)]))
        self.assertEqual(detector.detect(Path("x.mp4")), [])

    def test_no_scenes_has_no_cuts(self) -> None:
        # PySceneDetect returns an empty list, not one whole-tape scene, when it finds no cut.
        detector = cs_cuts.SceneDetectCuts(detect_fn=fake_detect([]))
        self.assertEqual(detector.detect(Path("x.mp4")), [])

    def test_detect_fn_receives_the_path_and_a_configured_detector(self) -> None:
        seen: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def _record(
            *args: object, **kwargs: object
        ) -> list[tuple[FakeTimecode, FakeTimecode]]:
            seen.append((args, kwargs))
            return []

        cs_cuts.SceneDetectCuts(
            adaptive_threshold=4.0, min_scene_len=10, detect_fn=_record
        ).detect(Path("tape.mp4"))
        ((args, kwargs),) = seen
        # Absolute, so OpenCV's FFmpeg layer can never read the name as a protocol such as
        # concat: or tcp://, which a relative path typed from the right folder could be.
        self.assertEqual(args, (os.path.abspath("tape.mp4"),))
        self.assertIs(kwargs["show_progress"], False)
        self.assertEqual(kwargs["adaptive_threshold"], 4.0)
        self.assertEqual(kwargs["min_scene_len"], 10)

    def test_unreadable_video_is_input_error_naming_the_file(self) -> None:
        def _fail(
            *_args: object, **_kwargs: object
        ) -> list[tuple[FakeTimecode, FakeTimecode]]:
            raise OSError("could not open")

        detector = cs_cuts.SceneDetectCuts(detect_fn=_fail)
        with self.assertRaisesRegex(InputError, "broken.mp4") as caught:
            detector.detect(Path("broken.mp4"))
        self.assertIsInstance(caught.exception.__cause__, OSError)

    def test_name_is_scenedetect(self) -> None:
        self.assertEqual(cs_cuts.SceneDetectCuts.name, "scenedetect")


# Frames at 10 fps: a quiet background of 4 with a change split over frames 20 and 21,
# each half under the single-frame threshold, and the frame before it unlike its second frame.
PAIR_SCORES = tuple(
    0.0 if t == 0 else 30.0 if t in (20, 21) else 4.0 for t in range(40)
)
PAIR_SKIPS = tuple(60.0 for _ in range(40))
PAIR_SECONDS = tuple(t / 10 for t in range(40))


def fake_scores(
    scores: tuple[float, ...] = PAIR_SCORES, skips: tuple[float, ...] = PAIR_SKIPS
) -> cs_cuts.ScoreFn:
    def _score(*_args: object, **_kwargs: object) -> cs_cuts.FrameScores:
        return cs_cuts.FrameScores(scores, skips, PAIR_SECONDS)

    return _score


class PairCutsTests(unittest.TestCase):
    def test_a_change_split_over_two_frames_is_a_pairs_cut_at_its_time(self) -> None:
        cuts = cs_cuts.PairCuts(score_fn=fake_scores()).detect(Path("x.mp4"))
        self.assertEqual(cuts, [cs_cuts.CutCandidate(2.0, "pairs")])

    def test_a_flash_is_no_cut(self) -> None:
        skips = tuple(2.0 if t == 20 else 60.0 for t in range(40))
        detector = cs_cuts.PairCuts(score_fn=fake_scores(skips=skips))
        self.assertEqual(detector.detect(Path("x.mp4")), [])

    def test_the_pair_threshold_is_the_detectors(self) -> None:
        detector = cs_cuts.PairCuts(pair_threshold=16.0, score_fn=fake_scores())
        self.assertEqual(detector.detect(Path("x.mp4")), [])

    def test_the_single_threshold_is_the_detectors(self) -> None:
        # A lone 18 over a background of 4 is 4.5: a cut at 3.0, none at 6.0. Paired with
        # a neighbor it sums to 22, 5.5 times the background, under the pair threshold.
        scores = tuple(0.0 if t == 0 else 18.0 if t == 20 else 4.0 for t in range(40))
        found = cs_cuts.PairCuts(score_fn=fake_scores(scores)).detect(Path("x.mp4"))
        self.assertEqual([c.t for c in found], [2.0])
        strict = cs_cuts.PairCuts(adaptive_threshold=6.0, score_fn=fake_scores(scores))
        self.assertEqual(strict.detect(Path("x.mp4")), [])

    def test_min_scene_len_is_the_detectors(self) -> None:
        scores = tuple(
            0.0 if t == 0 else 60.0 if t in (12, 16) else 4.0 for t in range(40)
        )
        short = cs_cuts.PairCuts(min_scene_len=4, score_fn=fake_scores(scores))
        self.assertEqual([c.t for c in short.detect(Path("x.mp4"))], [1.2, 1.6])
        default = cs_cuts.PairCuts(score_fn=fake_scores(scores))
        self.assertEqual([c.t for c in default.detect(Path("x.mp4"))], [1.2])

    def test_score_fn_receives_the_path_and_no_progress_bar(self) -> None:
        seen: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def _record(*args: object, **kwargs: object) -> cs_cuts.FrameScores:
            seen.append((args, kwargs))
            return cs_cuts.FrameScores((), (), ())

        self.assertEqual(
            cs_cuts.PairCuts(score_fn=_record).detect(Path("tape.mp4")), []
        )
        rule = cs_cuts.DEFAULT_RULE
        self.assertEqual(
            seen,
            [((os.path.abspath("tape.mp4"),), {"rule": rule, "show_progress": False})],
        )

    def test_score_fn_receives_the_rule_at_the_detectors_thresholds(self) -> None:
        rules: list[object] = []

        def _record(*_args: object, **kwargs: object) -> cs_cuts.FrameScores:
            rules.append(kwargs["rule"])
            return cs_cuts.FrameScores((), (), ())

        detector = cs_cuts.PairCuts(2.5, 7.0, 4, score_fn=_record)
        detector.detect(Path("tape.mp4"))
        self.assertEqual(
            rules,
            [
                cs_cuts.cs_pair_rule.PairRule(
                    single_threshold=2.5, pair_threshold=7.0, min_scene_len=4
                )
            ],
        )

    def test_unreadable_video_is_input_error_naming_the_file(self) -> None:
        def _fail(*_args: object, **_kwargs: object) -> cs_cuts.FrameScores:
            raise OSError("could not open")

        with self.assertRaisesRegex(InputError, "broken.mp4") as caught:
            cs_cuts.PairCuts(score_fn=_fail).detect(Path("broken.mp4"))
        self.assertIsInstance(caught.exception.__cause__, OSError)

    def test_name_is_pairs(self) -> None:
        self.assertEqual(cs_cuts.PairCuts.name, "pairs")


class DetectScoredTests(unittest.TestCase):
    """detect_scored: the candidates detect returns, and the per-frame scores behind them."""

    def test_pairs_hands_on_the_frame_scores_its_rule_read(self) -> None:
        found = cs_cuts.PairCuts(score_fn=fake_scores()).detect_scored(Path("x.mp4"))
        self.assertEqual(found.cuts, (cs_cuts.CutCandidate(2.0, "pairs"),))
        self.assertEqual(
            found.frames, cs_cuts.FrameScores(PAIR_SCORES, PAIR_SKIPS, PAIR_SECONDS)
        )

    def test_scenedetect_has_no_frame_scores_to_hand_on(self) -> None:
        detector = cs_cuts.SceneDetectCuts(detect_fn=fake_detect([(0, 4.5), (4.5, 9)]))
        found = detector.detect_scored(Path("x.mp4"))
        self.assertEqual(found.cuts, (cs_cuts.CutCandidate(4.5, "scenedetect"),))
        self.assertIsNone(found.frames)

    def test_frame_scores_are_the_shared_record_signals_carry(self) -> None:
        self.assertIs(cs_cuts.FrameScores, cs_types.FrameScores)


class RegistryTests(unittest.TestCase):
    def test_make_detector_builds_scenedetect(self) -> None:
        self.assertIsInstance(
            cs_cuts.make_detector("scenedetect"), cs_cuts.SceneDetectCuts
        )

    def test_make_detector_builds_pairs(self) -> None:
        self.assertIsInstance(cs_cuts.make_detector("pairs"), cs_cuts.PairCuts)

    def test_the_default_detector_is_pairs(self) -> None:
        self.assertEqual(cs_cuts.DEFAULT_DETECTOR, "pairs")
        self.assertIn(cs_cuts.DEFAULT_DETECTOR, cs_cuts.DETECTORS)

    def test_registry_names_match_their_detectors(self) -> None:
        for name, factory in cs_cuts.DETECTORS.items():
            made = factory(
                cs_cuts.DEFAULT_CUT_THRESHOLD, cs_cuts.DEFAULT_PAIR_THRESHOLD
            )
            self.assertEqual(made.name, name)

    def test_make_detector_passes_both_thresholds_to_pairs(self) -> None:
        detector = cs_cuts.make_detector("pairs", threshold=2.5, pair_threshold=7.0)
        assert isinstance(detector, cs_cuts.PairCuts)
        self.assertEqual(detector.adaptive_threshold, 2.5)
        self.assertEqual(detector.pair_threshold, 7.0)

    def test_the_default_pair_threshold_is_6(self) -> None:
        detector = cs_cuts.make_detector("pairs")
        assert isinstance(detector, cs_cuts.PairCuts)
        self.assertEqual(detector.adaptive_threshold, 3.0)
        self.assertEqual(detector.pair_threshold, 6.0)

    def test_make_detector_passes_the_threshold_on(self) -> None:
        detector = cs_cuts.make_detector("scenedetect", threshold=2.5)
        assert isinstance(detector, cs_cuts.SceneDetectCuts)
        self.assertEqual(detector.adaptive_threshold, 2.5)

    def test_the_default_threshold_is_the_shipped_3(self) -> None:
        detector = cs_cuts.make_detector("scenedetect")
        assert isinstance(detector, cs_cuts.SceneDetectCuts)
        self.assertEqual(detector.adaptive_threshold, 3.0)


class ThresholdTypeTests(unittest.TestCase):
    def test_a_positive_number_is_accepted(self) -> None:
        self.assertEqual(cs_cuts.positive("2.5"), 2.5)

    def test_zero_negative_and_non_finite_are_refused(self) -> None:
        for text in ("0", "-1", "inf", "nan"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cs_cuts.positive(text)

    def test_unknown_detector_name_is_usage_error(self) -> None:
        with self.assertRaisesRegex(UsageError, "transnet"):
            cs_cuts.make_detector("transnet")

    def test_monotonic_second_clamps_backward_pts(self) -> None:
        self.assertEqual(cs_cuts._monotonic_second([], 1.0), 1.0)
        self.assertEqual(cs_cuts._monotonic_second([1.0], 1.5), 1.5)
        self.assertEqual(cs_cuts._monotonic_second([1.0, 1.5], 1.2), 1.5)


@unittest.skipIf(
    importlib.util.find_spec("scenedetect") is None or shutil.which("ffmpeg") is None,
    "scenedetect and ffmpeg are needed for a live cut",
)
class SceneDetectLiveTests(unittest.TestCase):
    def test_live_tape_has_one_cut_at_the_recording_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(out, LIVE_RECIPE, width=W, height=H)
            cuts = cs_cuts.SceneDetectCuts().detect(out)
        self.assertEqual(len(cuts), 1, cuts)
        self.assertLessEqual(abs(cuts[0].t - LIVE_CUT_S), LIVE_TOLERANCE_S)
        self.assertEqual(cuts[0].source, "scenedetect")

    def test_live_missing_video_is_input_error_naming_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "absent.mp4"
            with self.assertRaisesRegex(InputError, "absent.mp4"):
                cs_cuts.SceneDetectCuts().detect(missing)

    def test_live_garbage_video_is_input_error_naming_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            garbage = Path(tmp) / "garbage.mp4"
            garbage.write_bytes(b"not a video at all\n" * 64)
            with self.assertRaisesRegex(InputError, "garbage.mp4"):
                cs_cuts.SceneDetectCuts().detect(garbage)


def library_content_vals(video: Path) -> list[float]:
    """Each frame's content_val past the first, as AdaptiveDetector's own run records it."""
    import scenedetect

    manager = scenedetect.SceneManager(scenedetect.StatsManager())
    manager.add_detector(scenedetect.AdaptiveDetector())
    count = manager.detect_scenes(scenedetect.open_video(str(video)))
    stats = manager.stats_manager
    assert stats is not None
    # Frame 0 has no frame before it, so the library records no content_val for it.
    return [stats.get_metrics(t, ["content_val"])[0] for t in range(1, count)]


def library_detect(video: Path) -> list[float]:
    """Each scene start past the first, as scenedetect.detect finds them at the defaults."""
    import scenedetect

    detector = scenedetect.AdaptiveDetector(
        adaptive_threshold=cs_cuts.DEFAULT_CUT_THRESHOLD,
        min_scene_len=cs_cuts.MIN_SCENE_LEN,
    )
    scenes = scenedetect.detect(str(video), detector)
    return [float(start.seconds) for start, _ in scenes[1:]]


def fresh_skip_scores(video: Path) -> list[float]:
    """For each frame t inside the tape, a fresh ContentDetector's score of frame t+1
    against frame t-1, its first frame: the skip score the pair seam must give at t.

    The frames are read straight from the video and downscaled as SceneManager would
    before any detector sees them, so the scores are comparable with the seam's.
    """
    import cv2
    import scenedetect
    from scenedetect.scene_manager import Interpolation, compute_downscale_factor

    video_stream = scenedetect.open_video(str(video))
    width, height = video_stream.frame_size
    factor = compute_downscale_factor(max(width, height))
    size = (max(1, round(width / factor)), max(1, round(height / factor)))
    window: list[Any] = []
    skips: list[float] = []
    while (frame := video_stream.read()) is not False:
        if factor > 1.0:
            frame = cv2.resize(frame, size, interpolation=Interpolation.LINEAR.value)
        window = [*window[-2:], frame]
        if len(window) == 3:
            detector = scenedetect.ContentDetector()
            # The private scorer is the one the seam calls: the first call only primes it.
            detector._calculate_frame_score(None, window[0])
            skips.append(detector._calculate_frame_score(None, window[2]))
    return skips


@unittest.skipIf(
    importlib.util.find_spec("scenedetect") is None or shutil.which("ffmpeg") is None,
    "scenedetect and ffmpeg are needed for a live cut",
)
class PairCutsLiveTests(unittest.TestCase):
    """The pair detector against the shipped one, and its scoring pass against the
    library's own scores, on the demo tape: written once, then decoded by each run."""

    # Each detector's cut times, in seconds: the shipped one, pairs, and pairs' single half.
    shipped: list[float]
    # The shipped detector's cut times as scenedetect.detect finds them.
    detected: list[float]
    pairs: list[float]
    single: list[float]
    # The pair seam's own pass, and the library's scores to check it against.
    frames: cs_cuts.FrameScores
    content_vals: list[float]
    fresh_skips: list[float]

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "demo.mp4"
            cs_synth_write.write_tape(out, cs_synth.DEFAULT_RECIPE, width=W, height=H)
            cls.shipped = [c.t for c in cs_cuts.SceneDetectCuts().detect(out)]
            cls.detected = library_detect(out)
            cls.pairs = [c.t for c in cs_cuts.PairCuts().detect(out)]
            # The pair rule turned off: no pair ratio reaches past the 255 cap.
            single = cs_cuts.PairCuts(pair_threshold=math.inf)
            cls.single = [c.t for c in single.detect(out)]
            cls.frames = cs_cuts._run_frame_scores(
                str(out), rule=cs_cuts.DEFAULT_RULE, show_progress=False
            )
            cls.content_vals = library_content_vals(out)
            cls.fresh_skips = fresh_skip_scores(out)

    def test_each_frame_score_is_the_librarys_content_val(self) -> None:
        self.assertEqual(self.frames.scores[0], 0.0)
        self.assertEqual(len(self.frames.scores), len(self.content_vals) + 1)
        pairs = zip(self.frames.scores[1:], self.content_vals, strict=True)
        off = [
            t for t, (a, b) in enumerate(pairs, start=1) if not abs(a - b) <= SCORE_EPS
        ]
        self.assertEqual(off, [])

    def test_each_skip_score_is_the_frame_before_against_the_frame_after(self) -> None:
        inner = self.frames.skips[1:-1]
        self.assertEqual(len(inner), len(self.fresh_skips))
        # The demo tape has cuts, so some skip scores are far from zero.
        self.assertGreater(max(self.fresh_skips), 15.0)
        pairs = zip(inner, self.fresh_skips, strict=True)
        off = [
            t for t, (a, b) in enumerate(pairs, start=1) if not abs(a - b) <= SCORE_EPS
        ]
        self.assertEqual(off, [])

    def test_the_first_and_last_skip_scores_are_unknown(self) -> None:
        self.assertTrue(math.isnan(self.frames.skips[0]))
        self.assertTrue(math.isnan(self.frames.skips[-1]))
        self.assertEqual(len(self.frames.skips), len(self.frames.scores))

    def test_the_hold_series_has_a_value_a_frame_and_holds_inside_a_shot(self) -> None:
        hold = self.frames.hold
        assert hold is not None
        self.assertEqual(len(hold), len(self.frames.scores))
        self.assertTrue(all(math.isnan(v) for v in hold[:3] + hold[-2:]))
        # Most frames of the demo tape lie inside a shot, where the picture holds.
        inside = sorted(v for v in hold if not math.isnan(v))
        self.assertGreater(inside[len(inside) // 2], 0.5)

    def test_the_motion_series_is_measured_at_every_candidate_and_only_there(
        self,
    ) -> None:
        # The motion rule's frames: the candidates before min_scene_len, at analyze's thresholds.
        frames = self.frames
        motion = frames.motion
        assert motion is not None
        found = cs_cuts.cs_pair_rule.candidate_frames(
            frames.scores, frames.skips, cs_cuts.DEFAULT_RULE
        )
        self.assertTrue(found)
        self.assertEqual(len(motion), len(frames.scores))
        known = {t for t, v in enumerate(motion) if math.isfinite(v)}
        self.assertEqual(known, found)
        self.assertTrue(
            all(v is math.nan for t, v in enumerate(motion) if t not in found)
        )

    def test_the_shipped_detector_finds_what_scenedetect_detect_finds(self) -> None:
        self.assertTrue(self.detected)
        self.assertEqual(self.shipped, self.detected)

    def test_the_single_frame_half_agrees_with_the_shipped_detector(self) -> None:
        self.assertTrue(self.shipped)
        self.assertEqual(self.single, self.shipped)

    def test_pairs_finds_every_cut_the_shipped_detector_finds(self) -> None:
        # The union keeps each shipped cut, or one at most min_scene_len frames before it.
        slack_s = 8 * cs_synth.DEFAULT_FPS_DEN / cs_synth.DEFAULT_FPS_NUM
        for t in self.shipped:
            with self.subTest(t=t):
                self.assertTrue(any(t - slack_s < u <= t for u in self.pairs))

    def test_live_missing_video_is_input_error_naming_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(InputError, "absent.mp4"):
                cs_cuts.PairCuts().detect(Path(tmp) / "absent.mp4")

    def test_live_garbage_video_is_input_error_naming_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            garbage = Path(tmp) / "garbage.mp4"
            garbage.write_bytes(b"not a video at all\n" * 64)
            with self.assertRaisesRegex(InputError, "garbage.mp4"):
                cs_cuts.PairCuts().detect(garbage)


if __name__ == "__main__":
    unittest.main()
