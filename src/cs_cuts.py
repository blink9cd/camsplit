"""Hard-cut detectors: each turns a video into CutCandidates, one per scene start.

Detectors are pluggable by name through `DETECTORS`, so a later detector (a learned one,
say) slots in without touching the caller. Every candidate a detector finds is reported;
filtering and merging near-duplicates is `cs_decide`'s job, not this module's.

`scenedetect` is PySceneDetect's AdaptiveDetector as it ships. `pairs`, the default, adds
a flash-guarded rule for a change that lands across two frames (`cs_pair_rule`): it reads
the per-frame scores from one PySceneDetect pass and decides in pure code.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, Protocol

import cs_names
import cs_opencv_open
import cs_pair_rule
from cs_errors import InputError, UsageError
from cs_types import CutCandidate, FrameScores

# PySceneDetect's detect(), injectable so the pure tests never load OpenCV. The one Any in
# camsplit: PySceneDetect returns its own FrameTimecode pairs and ships no types, so the
# seam is typed only at its boundary and the result is converted to CutCandidate at once.
# It is called as detect_fn(video_path, *, adaptive_threshold, min_scene_len, show_progress)
# and returns PySceneDetect's (start, end) scene pairs; an unreadable video is an OSError.
DetectFn = Callable[..., list[tuple[Any, Any]]]

SCENEDETECT_NAME = "scenedetect"
#: The detector's sensitivity: AdaptiveDetector's adaptive_threshold, which a frame's
#: change must exceed, as a ratio to its neighbors' average, to be a cut. Kept at 3.0 by
#: the calibration on real tapes: 2.0 found more hand cuts but about tripled the boundaries.
DEFAULT_CUT_THRESHOLD = 3.0
PAIRS_NAME = "pairs"
#: The detector analyze runs unless told otherwise: on the owner's tapes it matched
#: more real changes than `scenedetect`, with fewer false boundaries.
DEFAULT_DETECTOR = PAIRS_NAME
#: The pair rule's sensitivity: two consecutive frames' summed change over the mean of the
#: two frames before them and the two after. Chosen at 6.0 by simulation.
DEFAULT_PAIR_THRESHOLD = 6.0
#: The fewest frames between two cuts, for both detectors.
MIN_SCENE_LEN = 8
#: The pair rule at the defaults analyze runs the `pairs` detector at.
DEFAULT_RULE = cs_pair_rule.PairRule(
    single_threshold=DEFAULT_CUT_THRESHOLD,
    pair_threshold=DEFAULT_PAIR_THRESHOLD,
    min_scene_len=MIN_SCENE_LEN,
)


class DetectedCuts(NamedTuple):
    """A detector's cut candidates, and the per-frame scores it found them by, if any."""

    cuts: tuple[CutCandidate, ...]
    frames: FrameScores | None


# The pair detector's scoring pass, injectable like DetectFn. It is called as
# score_fn(video_path, *, rule, show_progress), `rule` the cut rule whose candidates it
# measures the motion residual at, and returns FrameScores; an unreadable video is an
# OSError.
ScoreFn = Callable[..., FrameScores]


class CutDetector(Protocol):
    """Anything that names itself and proposes cut candidates for one video."""

    name: str

    def detect(self, video: Path) -> list[CutCandidate]:
        """Every hard cut the detector finds in `video`, in time order."""
        ...

    def detect_scored(self, video: Path) -> DetectedCuts:
        """The cuts detect finds, and the per-frame scores behind them if the detector has them."""
        ...


def opencv_path(video: Path) -> str:
    """`video` as the absolute path PySceneDetect hands to OpenCV.

    OpenCV's FFmpeg layer reads a name such as `concat:a.ts|b.ts` or `tcp://host:port` as a
    protocol, so a relative path typed from the right folder could read other files or open
    a connection. An absolute path starts with `/` (or a drive letter), which it never reads
    as one. The ffmpeg command lines get `file:` instead (cs_proc.ffmpeg_file).
    """
    return os.path.abspath(video)


# A real-library seam: tests replace it via detect_fn, and the live test runs it where
# ffmpeg and scenedetect exist.
def _run_scenedetect(  # pragma: no cover - the real-library seam above
    video_path: str,
    *,
    adaptive_threshold: float,
    min_scene_len: int,
    show_progress: bool,
) -> list[tuple[Any, Any]]:
    """Run PySceneDetect's AdaptiveDetector over `video_path`; return its scene list.

    The import is lazy so `--help` and the pure tests never load OpenCV. The video is
    opened by cs_opencv_open.open_video, so only through FFmpeg, and then run as scenedetect.detect
    runs it (a SceneManager with no stats, no start or end time, not starting in a
    scene), so the scenes are the ones detect returns. VideoOpenFailure is re-raised as
    OSError, as in cs_opencv_open.open_video.
    """
    import scenedetect

    detector = scenedetect.AdaptiveDetector(
        adaptive_threshold=adaptive_threshold, min_scene_len=min_scene_len
    )
    # In-process and offering no timeout parameter: its run time is bounded by the tape's
    # length, since it decodes each frame once. The per-call timeout every blocking call
    # carries is for subprocess and network calls, which this is not.
    video = cs_opencv_open.open_video(video_path)
    try:
        manager = scenedetect.SceneManager()
        manager.add_detector(detector)
        manager.detect_scenes(video=video, show_progress=show_progress)
    except scenedetect.VideoOpenFailure as exc:
        raise OSError(str(exc)) from exc
    scenes: list[tuple[Any, Any]] = manager.get_scene_list(start_in_scene=False)
    return scenes


class SceneDetectCuts:
    """PySceneDetect's AdaptiveDetector: a cut at every scene start but the first.

    Each candidate's time is the start of the new scene, the first frame after the cut.
    """

    name = SCENEDETECT_NAME

    def __init__(
        self,
        adaptive_threshold: float = DEFAULT_CUT_THRESHOLD,
        min_scene_len: int = MIN_SCENE_LEN,
        detect_fn: DetectFn | None = None,
    ) -> None:
        """Hold the detector's settings; `detect_fn` replaces PySceneDetect under test.

        `min_scene_len` is in frames.
        """
        self.adaptive_threshold = adaptive_threshold
        self.min_scene_len = min_scene_len
        self._detect_fn: DetectFn = detect_fn or _run_scenedetect

    def detect(self, video: Path) -> list[CutCandidate]:
        """Every scene start after the first in `video`, as a scenedetect CutCandidate.

        Raises InputError naming `video` when it cannot be opened or decoded.
        """
        try:
            with cs_opencv_open.opencv_whitelisted():
                scenes = self._detect_fn(
                    opencv_path(video),
                    adaptive_threshold=self.adaptive_threshold,
                    min_scene_len=self.min_scene_len,
                    show_progress=False,
                )
        except OSError as exc:
            text = cs_names.error_text(exc)
            raise InputError(f"cannot read video {video}: {text}") from exc
        # The first scene starts the tape, not at a cut. FrameTimecode.seconds, because
        # PySceneDetect 0.7.2 deprecates get_seconds().
        return [
            CutCandidate(float(start.seconds), self.name) for start, _ in scenes[1:]
        ]

    def detect_scored(self, video: Path) -> DetectedCuts:
        """The cuts detect finds, and no frame scores.

        AdaptiveDetector scores each frame inside the library, but not the skip scores
        the pair rule needs, so there are none to hand on: the pairs detector has them.
        """
        return DetectedCuts(tuple(self.detect(video)), None)


def downscaled(
    frame: Any,
    factor_fn: Callable[[int], float],
    resize_fn: Callable[[Any, tuple[int, int]], Any],
) -> Any:
    """`frame` as SceneManager's auto downscale would hand it to a detector.

    `factor_fn` is PySceneDetect's compute_downscale_factor, asked for the larger side;
    `resize_fn(frame, (width, height))` resizes the way SceneManager does. A factor of at
    most 1 leaves the frame as it is.
    """
    height, width = frame.shape[:2]
    factor = factor_fn(max(width, height))
    if factor <= 1.0:
        return frame
    size = (max(1, round(width / factor)), max(1, round(height / factor)))
    return resize_fn(frame, size)


def _monotonic_second(seconds: Sequence[float], raw: float) -> float:
    """Clamp a backward decoded PTS to the previous frame's second so signals stay ordered."""
    return seconds[-1] if seconds and raw < seconds[-1] else raw


class FrameRecorder:
    """Records each frame's score, skip score, hold, motion, and time; proposes no cut.

    It reuses a ContentDetector's own scoring through `score(timecode, frame)`, which
    compares `frame` with the detector's record of the frame before and then leaves that
    record at `frame`. `get_last` and `set_last` read and swap that record, so each frame
    is scored once against the frame before, as the library scores it, and once more with
    the frame two back put in that frame's place, which is the skip score of the frame
    between. `shrink` is the downscale the scores and the hold see.
    """

    def __init__(
        self,
        rule: cs_pair_rule.PairRule,
        *,
        score: Callable[[Any, Any], float],
        get_last: Callable[[], Any],
        set_last: Callable[[Any], None],
        shrink: Callable[[Any], Any],
    ) -> None:
        """Start with no frame seen; candidates are measured for motion at `rule`'s."""
        # Imported here, not at the top: both load OpenCV, which `--help` and the pure
        # suites of other modules never need.
        import cs_hold
        import cs_motion_flow

        self._score = score
        self._get_last = get_last
        self._set_last = set_last
        self._shrink = shrink
        self._thumb = cs_hold.gray_thumb
        self._half = cs_motion_flow.half_gray
        self.scores: list[float] = []
        # Frame 0's skip score is unknown from the start; each later one is known once
        # the frame after it is decoded, so it lags the scores by one frame.
        self.skips: list[float] = [math.nan]
        self.seconds: list[float] = []
        self._two_back: Any = None
        self.hold = cs_hold.HoldRing()
        self.motion = cs_motion_flow.MotionRing(rule)

    def process(self, timecode: Any, frame: Any) -> None:
        """Record one decoded frame, at `timecode`, in decode order."""
        small = self._shrink(frame)
        one_back: Any = self._get_last()
        self.hold.push(self._thumb(small))
        self.scores.append(self._score(timecode, small))
        self.seconds.append(_monotonic_second(self.seconds, float(timecode.seconds)))
        if self._two_back is not None:
            # This frame against the one two back: the skip score of the one between.
            # The call leaves the last frame at this frame again, as the next frame needs.
            self._set_last(self._two_back)
            self.skips.append(self._score(timecode, small))
        self._two_back = one_back
        picture = self._half(frame)
        self.motion.push(picture, self.scores, self.skips)

    def result(self) -> FrameScores:
        """The recorded pass, every series one entry a frame; the last skip is unknown."""
        skips = [*self.skips, math.nan][: len(self.scores)]
        self.motion.finish(self.scores, skips)
        return FrameScores(
            tuple(self.scores),
            tuple(skips),
            tuple(self.seconds),
            self.hold.series(),
            self.motion.series(),
        )


# A real-library seam: tests replace it via score_fn, and the live tests run it where
# ffmpeg and scenedetect exist.
def _run_frame_scores(  # pragma: no cover - the real-library seam above
    video_path: str, *, rule: cs_pair_rule.PairRule, show_progress: bool
) -> FrameScores:
    """Score every frame of `video_path` in one PySceneDetect pass; see FrameScores.

    Lazy import, FFmpeg-only open and OSError translation as in `_run_scenedetect`. The
    detector below hands each frame to a FrameRecorder, giving it ContentDetector's own
    scorer and its record of the frame before, so each score is the library's content_val
    exactly.

    The library's own downscale is turned off and done here instead, the way SceneManager
    does it, so the scores and the hold see the frame they always saw while the motion
    residual is measured on the full decoded frame, at the half size it was calibrated at.
    """
    import cv2
    import scenedetect
    from scenedetect.scene_manager import Interpolation, compute_downscale_factor

    def _resize(frame_img: Any, size: tuple[int, int]) -> Any:
        return cv2.resize(frame_img, size, interpolation=Interpolation.LINEAR.value)

    class _Detector(scenedetect.ContentDetector):
        """ContentDetector feeding a FrameRecorder; proposes no cut."""

        # ContentDetector's own record of the frame before, which the recorder swaps out.
        _last_frame: Any

        def __init__(self) -> None:
            super().__init__()
            self.recorder = FrameRecorder(
                rule,
                score=self._calculate_frame_score,
                get_last=lambda: self._last_frame,
                set_last=self._put_last,
                shrink=lambda img: downscaled(img, compute_downscale_factor, _resize),
            )

        def _put_last(self, frame_img: Any) -> None:
            self._last_frame = frame_img

        def process_frame(self, timecode: Any, frame_img: Any) -> list[Any]:
            self.recorder.process(timecode, frame_img)
            return []

    detector = _Detector()
    # Bounded by the tape's length, as in _run_scenedetect.
    video = cs_opencv_open.open_video(video_path)
    try:
        manager = scenedetect.SceneManager()
        manager.auto_downscale = False
        manager.add_detector(detector)
        manager.detect_scenes(video=video, show_progress=show_progress)
    except scenedetect.VideoOpenFailure as exc:
        raise OSError(str(exc)) from exc
    return detector.recorder.result()


class PairCuts:
    """The `pairs` rule: AdaptiveDetector's single-frame rule, or the flash-guarded pair rule.

    Each candidate's time is its frame's: the frame the single-frame rule flags, or a
    pair's larger half, so the first frame of the new picture when the change lands there.
    """

    name = PAIRS_NAME

    def __init__(
        self,
        adaptive_threshold: float = DEFAULT_CUT_THRESHOLD,
        pair_threshold: float = DEFAULT_PAIR_THRESHOLD,
        min_scene_len: int = MIN_SCENE_LEN,
        score_fn: ScoreFn | None = None,
    ) -> None:
        """Hold the rule's settings; `score_fn` replaces the PySceneDetect pass under test.

        `min_scene_len` is in frames.
        """
        self.adaptive_threshold = adaptive_threshold
        self.pair_threshold = pair_threshold
        self.min_scene_len = min_scene_len
        self._score_fn: ScoreFn = score_fn or _run_frame_scores

    def detect(self, video: Path) -> list[CutCandidate]:
        """Every cut the rule finds in `video`, as a pairs CutCandidate.

        Raises InputError naming `video` when it cannot be opened or decoded.
        """
        return list(self.detect_scored(video).cuts)

    def detect_scored(self, video: Path) -> DetectedCuts:
        """The cuts detect finds, with the frame scores of the one pass that found them."""
        rule = cs_pair_rule.PairRule(
            single_threshold=self.adaptive_threshold,
            pair_threshold=self.pair_threshold,
            min_scene_len=self.min_scene_len,
        )
        try:
            with cs_opencv_open.opencv_whitelisted():
                frames = self._score_fn(
                    opencv_path(video), rule=rule, show_progress=False
                )
        except OSError as exc:
            text = cs_names.error_text(exc)
            raise InputError(f"cannot read video {video}: {text}") from exc
        found = cs_pair_rule.cut_frames(frames.scores, frames.skips, rule)
        cuts = tuple(CutCandidate(frames.seconds[t], self.name) for t in found)
        return DetectedCuts(cuts, frames)


def _make_pairs(threshold: float, pair_threshold: float) -> CutDetector:
    """The pairs detector at both thresholds."""
    return PairCuts(threshold, pair_threshold)


def _make_scenedetect(threshold: float, _pair_threshold: float) -> CutDetector:
    """The shipped AdaptiveDetector at `threshold`; it has no pair rule to set."""
    return SceneDetectCuts(threshold)


#: Each detector's factory, called with the single-frame and the pair threshold.
DETECTORS: Mapping[str, Callable[[float, float], CutDetector]] = MappingProxyType(
    {PAIRS_NAME: _make_pairs, SCENEDETECT_NAME: _make_scenedetect}
)


def make_detector(
    name: str,
    *,
    threshold: float = DEFAULT_CUT_THRESHOLD,
    pair_threshold: float = DEFAULT_PAIR_THRESHOLD,
) -> CutDetector:
    """Build the detector registered as `name` at its thresholds; UsageError when none is."""
    try:
        factory = DETECTORS[name]
    except KeyError:
        known = ", ".join(sorted(DETECTORS))
        raise UsageError(f"unknown cut detector {name!r}; known: {known}") from None
    return factory(threshold, pair_threshold)


def positive(text: str) -> float:
    """An argparse type for the cut thresholds: a finite number above 0; ValueError otherwise."""
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"must be a finite number above 0, not {text}")
    return value
