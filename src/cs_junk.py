"""Label each sampled moment as snow, blue, black, gray, unstable, or content (None).

`classify` applies an ordered rule list to one `FrameFeatures` and its paired audio window;
the first rule that matches names the kind. `classify_all` pairs a whole tape's features with
the audio sample nearest in time. Both are pure: the caller measures, `cs_decide` turns runs
of these labels into gaps, edge trims, and glitches.

The defaults were measured against real tapes, which put `snow_noise_weak` at 22, above
the picture noise loud flat wind audio comes with. For orientation, a live 160x120
synth tape measured: snow at noise about 72, y_std 63, motion 73, neutral chroma; recorded
picture at noise at most 3.4, y_std at least 35, u_mean up to 175, motion at most 7; a blue
field at u 240, v 110, y 41, y_std 0; a black field at y 30, y_std 0, neutral chroma.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from cs_types import AudioSample, FrameFeatures, JunkKind, JunkSample

SAMPLE_STEP_S = 0.1
"""The frame sampling interval in seconds: about ten frames a second."""

PAIR_SLOP_S = 1e-9
"""Float slack on the half-step pairing window, so 0.35 - 0.3 still counts as half of 0.1."""

NO_PREVIOUS_MOTION = 0.0
"""The motion value the first sample carries: there is no previous frame to compare with."""


NEUTRAL_CHROMA = 128.0
"""Neutral U and V value in 8-bit YUV, used to identify achromatic gray fields."""

STRIPE_Y_MIN = 215.0
"""Minimum luma for bright vertical-stripe digitizer loss-of-sync frames."""

STRIPE_NOISE_MIN = 15.0
"""Minimum horizontal neighbor noise for bright vertical-stripe loss-of-sync frames."""

STRIPE_CHROMA_MAX = 12.0
"""Maximum chroma deviation from neutral for bright vertical-stripe loss-of-sync frames."""

STRIPE_V_NOISE_MAX = 3.0
"""Maximum vertical neighbor noise for neutral-chroma vertical sync-stripe frames."""

TRACKING_V_NOISE_STRONG = 28.0
"""Vertical neighbor noise above which a frame is VHS tracking/snow static."""

TRACKING_V_NOISE_MIN = 20.0
"""Minimum vertical neighbor noise for horizontal-streak tracking static."""

TRACKING_RATIO_MIN = 1.8
"""Minimum vertical-to-horizontal noise ratio for horizontal-streak static."""

TRACKING_ROW_JUMP_MIN = 6.0
"""Minimum mean adjacent row-luma jump for horizontal-streak static."""

TRACKING_H_NOISE_MIN = 8.0
"""Minimum horizontal noise for tracking static, excluding clean horizontal stripes."""


@dataclass(frozen=True)
class JunkConfig:
    """Thresholds for each junk rule; luma and chroma are 0-255, audio levels in dB."""

    black_y_max: float = 36.0
    flat_std_max: float = 10.0
    blue_u_min: float = 160.0
    gray_chroma_max: float = 12.0
    snow_noise_strong: float = 30.0
    # Calibrated on real tapes: picture noise of 18 to 19 under loud flat wind audio read as
    # snow at a bound of 18.
    snow_noise_weak: float = 22.0
    hiss_flatness_min: float = 0.35
    hiss_rms_db_min: float = -40.0
    unstable_motion_min: float = 60.0


def is_flat_field(feature: FrameFeatures, cfg: JunkConfig) -> bool:
    """True when the frame has almost no luma detail, as a generated field does."""
    return feature.y_std <= cfg.flat_std_max


def is_black(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """A dark, flat field: a dark scene with detail is picture, not black."""
    return feature.y_mean <= cfg.black_y_max and is_flat_field(feature, cfg)


def is_blue(feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig) -> bool:
    """A strongly blue, flat field: a bluish palette with detail is picture, not blue."""
    return feature.u_mean >= cfg.blue_u_min and is_flat_field(feature, cfg)


def is_gray(feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig) -> bool:
    """A neutral-chroma, flat field (e.g., a digitizer no-signal gray screen)."""
    if cfg.gray_chroma_max <= 0.0:
        return False
    return (
        abs(feature.u_mean - NEUTRAL_CHROMA) <= cfg.gray_chroma_max
        and abs(feature.v_mean - NEUTRAL_CHROMA) <= cfg.gray_chroma_max
        and is_flat_field(feature, cfg)
    )


def is_strong_snow(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """Noise so high that no recorded picture reaches it, whatever the audio says."""
    return feature.noise >= cfg.snow_noise_strong


def is_hiss(audio: AudioSample | None, cfg: JunkConfig) -> bool:
    """A loud, spectrally flat window: the white noise an unrecorded tape plays."""
    if audio is None:
        return False
    return (
        audio.flatness >= cfg.hiss_flatness_min and audio.rms_db >= cfg.hiss_rms_db_min
    )


def is_weak_snow(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """Moderate noise that counts as snow only when the paired audio is hiss."""
    return feature.noise >= cfg.snow_noise_weak and is_hiss(audio, cfg)


def is_bright_stripes(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """A neutral-chroma vertical-stripe digitizer loss-of-sync frame.

    When `v_noise` is populated (> 0) and very low (`<= STRIPE_V_NOISE_MAX`), vertical
    stripes are caught at any luma; otherwise falls back to `y_mean > STRIPE_Y_MIN`.
    """
    if feature.noise < STRIPE_NOISE_MIN:
        return False
    if (
        abs(feature.u_mean - NEUTRAL_CHROMA) > STRIPE_CHROMA_MAX
        or abs(feature.v_mean - NEUTRAL_CHROMA) > STRIPE_CHROMA_MAX
    ):
        return False
    if 0.0 < feature.v_noise <= STRIPE_V_NOISE_MAX:
        return True
    return feature.y_mean > STRIPE_Y_MIN


def is_tracking_static(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """VHS horizontal-streak / tracking static with strong vertical noise."""
    if feature.noise < TRACKING_H_NOISE_MIN:
        return False
    if feature.v_noise >= TRACKING_V_NOISE_STRONG:
        return True
    return (
        feature.v_noise >= TRACKING_V_NOISE_MIN
        and feature.v_noise >= TRACKING_RATIO_MIN * feature.noise
        and feature.row_jump >= TRACKING_ROW_JUMP_MIN
    )


def is_unstable(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> bool:
    """A violent frame-to-frame change, such as head-switch tearing at a recording's edge.

    The first sample's motion of 0.0 means "no previous sample", so it never counts, even
    under a calibrated threshold of zero.
    """
    if feature.motion == NO_PREVIOUS_MOTION:
        return False
    return feature.motion >= cfg.unstable_motion_min


Rule = Callable[[FrameFeatures, AudioSample | None, JunkConfig], bool]

RULES: tuple[tuple[Rule, JunkKind], ...] = (
    (is_black, "black"),
    (is_blue, "blue"),
    (is_gray, "gray"),
    (is_strong_snow, "snow"),
    (is_weak_snow, "snow"),
    (is_bright_stripes, "snow"),
    (is_tracking_static, "snow"),
    (is_unstable, "unstable"),
)
"""The rules in priority order; a sample no rule matches is content."""


def classify(
    feature: FrameFeatures, audio: AudioSample | None, cfg: JunkConfig
) -> JunkSample:
    """Label one sample with the first matching rule's kind, or None for content."""
    for rule, kind in RULES:
        if rule(feature, audio, cfg):
            return JunkSample(feature.t, kind)
    return JunkSample(feature.t, None)


def assert_ascending(times: Sequence[float]) -> None:
    """Raise ValueError unless the audio times are in nondecreasing order."""
    for i, (earlier, later) in enumerate(zip(times, times[1:], strict=False)):
        if later < earlier:
            raise ValueError(
                f"audio samples are not in time order: sample {i + 1} at {later} s "
                f"follows {earlier} s"
            )


def nearest_audio(
    t: float, audio: Sequence[AudioSample], times: Sequence[float], step: float
) -> AudioSample | None:
    """The audio sample nearest t within half a step, the earlier on a tie, else None.

    `times` is the audio samples' times, in the same ascending order as `audio`.
    """
    i = bisect.bisect_left(times, t)
    candidates = [j for j in (i - 1, i) if 0 <= j < len(times)]
    if not candidates:
        return None
    # min keeps the first of equal distances, and i - 1 comes first: the earlier wins.
    best = min(candidates, key=lambda j: abs(times[j] - t))
    if abs(times[best] - t) > step / 2 + PAIR_SLOP_S:
        return None
    return audio[best]


def classify_all(
    features: Iterable[FrameFeatures],
    audio: Sequence[AudioSample],
    cfg: JunkConfig,
    *,
    step: float = SAMPLE_STEP_S,
) -> tuple[JunkSample, ...]:
    """Classify every feature, each paired with the audio sample nearest in time.

    `audio` must be in ascending time order, as the audio stage produces it; an empty list
    (a tape without sound) pairs every feature with None. Raises ValueError when it is not,
    because the bisect search would otherwise mispair samples silently.
    """
    times = [sample.t for sample in audio]
    assert_ascending(times)
    return tuple(
        classify(feature, nearest_audio(feature.t, audio, times, step), cfg)
        for feature in features
    )
