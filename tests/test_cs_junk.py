"""Tests for cs_junk: each rule labels its kind of sample, in order, and audio pairs by time."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_junk  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import AudioSample, FrameFeatures  # noqa: E402 - import follows the bootstrap

CFG = cs_junk.JunkConfig()

CONTENT = FrameFeatures(
    t=1.0, y_mean=120.0, y_std=40.0, u_mean=128.0, v_mean=128.0, noise=5.0, motion=3.0
)

HISS = AudioSample(t=1.0, rms_db=-20.0, flatness=0.8)
TONE = AudioSample(t=1.0, rms_db=-20.0, flatness=0.05)


def feat(**changes: float) -> FrameFeatures:
    """A normal content sample with the named fields changed."""
    return dataclasses.replace(CONTENT, **changes)


def kind_of(feature: FrameFeatures, audio: AudioSample | None = None) -> str | None:
    """The kind classify gives one sample under the default config."""
    return cs_junk.classify(feature, audio, CFG).kind


class ClassifyRuleTests(unittest.TestCase):
    def test_black_field_is_black(self) -> None:
        self.assertEqual(kind_of(feat(y_mean=16.0, y_std=2.0)), "black")

    def test_blue_field_is_blue(self) -> None:
        self.assertEqual(kind_of(feat(u_mean=240.0, y_std=3.0)), "blue")

    def test_flat_mid_gray_is_gray(self) -> None:
        self.assertEqual(kind_of(feat(y_mean=120.0, y_std=2.0)), "gray")

    def test_flat_colored_field_is_content(self) -> None:
        # Flat non-blue, non-black, non-neutral-chroma field is not gray.
        self.assertIsNone(
            kind_of(feat(y_mean=120.0, y_std=2.0, u_mean=150.0, v_mean=100.0))
        )

    def test_gray_rule_disabled_when_chroma_max_is_nonpositive(self) -> None:
        cfg = dataclasses.replace(CFG, gray_chroma_max=0.0)
        self.assertIsNone(
            cs_junk.classify(feat(y_mean=120.0, y_std=2.0), None, cfg).kind
        )

    def test_textured_neutral_gray_is_not_gray(self) -> None:
        self.assertIsNone(kind_of(feat(y_mean=120.0, y_std=38.0)))

    def test_strong_noise_is_snow_without_audio(self) -> None:
        self.assertEqual(kind_of(feat(noise=60.0)), "snow")

    def test_weak_noise_with_hiss_is_snow(self) -> None:
        self.assertEqual(kind_of(feat(noise=22.0), HISS), "snow")

    def test_picture_noise_of_19_with_loud_flat_audio_is_content(self) -> None:
        # The calibration on real tapes: wind on a mic is loud and flat, like hiss.
        self.assertIsNone(kind_of(feat(noise=19.0), HISS))

    def test_weak_noise_with_tone_is_content(self) -> None:
        self.assertIsNone(kind_of(feat(noise=22.0), TONE))

    def test_weak_noise_without_audio_is_content(self) -> None:
        self.assertIsNone(kind_of(feat(noise=22.0)))

    def test_weak_noise_with_quiet_hiss_is_content(self) -> None:
        self.assertIsNone(
            kind_of(feat(noise=22.0), dataclasses.replace(HISS, rms_db=-60.0))
        )

    def test_high_motion_is_unstable(self) -> None:
        self.assertEqual(kind_of(feat(motion=90.0, noise=8.0)), "unstable")

    def test_normal_content_is_none(self) -> None:
        self.assertIsNone(kind_of(CONTENT))

    def test_sample_keeps_its_time(self) -> None:
        self.assertEqual(cs_junk.classify(feat(t=4.2), None, CFG).t, 4.2)

    def test_textured_dark_frame_is_not_black(self) -> None:
        # A dark scene with detail is picture, not a black field.
        self.assertIsNone(kind_of(feat(y_mean=16.0, y_std=38.0)))

    def test_textured_blue_palette_is_not_blue(self) -> None:
        # A rec palette with a high u_mean but real detail is not a blue field.
        self.assertIsNone(kind_of(feat(u_mean=174.0, y_std=38.0)))

    def test_bright_vertical_stripes_classified_as_snow(self) -> None:
        # Bright achromatic high-horizontal-noise loss-of-sync stripe screen.
        self.assertEqual(
            kind_of(feat(y_mean=225.0, y_std=35.0, noise=18.0, motion=5.0)),
            "snow",
        )

    def test_bright_colored_textured_scene_is_content(self) -> None:
        # Bright scene with non-neutral chroma is real footage, not loss-of-sync stripes.
        self.assertIsNone(
            kind_of(
                feat(
                    y_mean=225.0,
                    y_std=35.0,
                    u_mean=150.0,
                    v_mean=110.0,
                    noise=18.0,
                )
            )
        )

    def test_normal_brightness_textured_scene_is_content(self) -> None:
        # Textured scene below bright-stripe luma threshold stays content.
        self.assertIsNone(kind_of(feat(y_mean=180.0, y_std=40.0, noise=18.0)))

    def test_bright_low_noise_scene_is_content(self) -> None:
        # Bright achromatic scene with low horizontal noise is picture, not stripes.
        self.assertIsNone(kind_of(feat(y_mean=225.0, y_std=35.0, noise=8.0)))

    def test_mid_luma_vertical_sync_stripes_with_low_v_noise_is_snow(self) -> None:
        # Neutral-chroma vertical loss-of-sync stripes below y=215 (e.g. y=208 or 195).
        self.assertEqual(
            kind_of(feat(y_mean=208.0, y_std=40.0, noise=22.1, v_noise=0.6)),
            "snow",
        )
        self.assertEqual(
            kind_of(feat(y_mean=195.0, y_std=40.0, noise=23.6, v_noise=0.2)),
            "snow",
        )

    def test_mid_luma_neutral_scene_with_vertical_detail_is_content(self) -> None:
        self.assertIsNone(
            kind_of(feat(y_mean=195.0, y_std=40.0, noise=22.0, v_noise=10.0))
        )

    def test_colored_vertical_stripes_with_low_v_noise_is_content(self) -> None:
        self.assertIsNone(
            kind_of(
                feat(
                    y_mean=195.0,
                    y_std=40.0,
                    u_mean=150.0,
                    v_mean=110.0,
                    noise=22.0,
                    v_noise=0.5,
                )
            )
        )

    def test_vhs_tracking_static_high_v_noise_is_snow(self) -> None:
        # Horizontal-streak tracking static and heavy snow tails with high vertical noise.
        self.assertEqual(
            kind_of(
                feat(
                    y_mean=96.9,
                    y_std=67.4,
                    noise=11.9,
                    v_noise=28.6,
                    row_jump=11.4,
                )
            ),
            "snow",
        )
        self.assertEqual(
            kind_of(feat(y_mean=110.0, y_std=55.0, noise=22.0, v_noise=36.0)),
            "snow",
        )

    def test_vhs_tracking_static_ratio_and_row_jump_is_snow(self) -> None:
        self.assertEqual(
            kind_of(feat(noise=11.0, v_noise=22.0, row_jump=7.0)),
            "snow",
        )

    def test_clean_horizontal_stripes_scene_is_content(self) -> None:
        # Low horizontal noise distinguishes clean horizontal stripes from VHS static.
        self.assertIsNone(kind_of(feat(noise=3.0, v_noise=35.0, row_jump=35.0)))

    def test_textured_scene_with_low_row_jump_is_content(self) -> None:
        self.assertIsNone(kind_of(feat(noise=11.0, v_noise=22.0, row_jump=2.0)))


class FirstSampleMotionTests(unittest.TestCase):
    def test_zero_motion_never_counts_as_unstable(self) -> None:
        # motion 0.0 means "no previous sample", so even a threshold of zero ignores it.
        cfg = dataclasses.replace(CFG, unstable_motion_min=0.0)
        self.assertIsNone(cs_junk.classify(feat(motion=0.0), None, cfg).kind)

    def test_positive_motion_counts_at_zero_threshold(self) -> None:
        cfg = dataclasses.replace(CFG, unstable_motion_min=0.0)
        self.assertEqual(cs_junk.classify(feat(motion=0.5), None, cfg).kind, "unstable")


class MeasuredSynthTests(unittest.TestCase):
    """Values a live 160x120 synth tape measured, one per row, under the default config."""

    def test_measured_snow_is_snow(self) -> None:
        sample = feat(noise=72.0, y_std=63.0, motion=73.0, u_mean=128.0, v_mean=128.0)
        self.assertEqual(kind_of(sample), "snow")

    def test_measured_quiet_rec_is_content(self) -> None:
        sample = feat(noise=3.4, y_std=35.0, u_mean=175.0, motion=7.0, y_mean=113.0)
        self.assertIsNone(kind_of(sample))

    def test_measured_rec_1_is_content(self) -> None:
        sample = feat(
            u_mean=79.0, v_mean=177.0, y_mean=142.0, y_std=38.0, noise=3.2, motion=4.0
        )
        self.assertIsNone(kind_of(sample))

    def test_measured_rec_2_is_content(self) -> None:
        # A u_mean past blue_u_min, but real detail, so not a blue field.
        sample = feat(
            u_mean=174.0, v_mean=83.0, y_mean=115.0, y_std=38.0, noise=2.6, motion=5.0
        )
        self.assertIsNone(kind_of(sample))

    def test_measured_blue_is_blue(self) -> None:
        sample = feat(
            u_mean=240.0, v_mean=110.0, y_mean=41.0, y_std=0.0, noise=0.0, motion=0.0
        )
        self.assertEqual(kind_of(sample), "blue")

    def test_measured_black_is_black(self) -> None:
        sample = feat(
            y_mean=30.0, y_std=0.0, u_mean=128.0, v_mean=128.0, noise=0.0, motion=0.0
        )
        self.assertEqual(kind_of(sample), "black")


class ClassifyAllTests(unittest.TestCase):
    def test_empty_audio_passes_none(self) -> None:
        out = cs_junk.classify_all([feat(t=0.0, noise=22.0)], [], CFG)
        self.assertEqual([s.kind for s in out], [None])

    def test_pairs_each_feature_with_nearest_audio(self) -> None:
        features = [
            feat(t=0.0, noise=22.0),
            feat(t=0.1, noise=22.0),
            feat(t=0.2, noise=22.0),
        ]
        audio = [
            dataclasses.replace(TONE, t=0.0),
            dataclasses.replace(HISS, t=0.11),
            dataclasses.replace(TONE, t=0.19),
        ]
        out = cs_junk.classify_all(features, audio, CFG)
        self.assertEqual([s.kind for s in out], [None, "snow", None])
        self.assertEqual([s.t for s in out], [0.0, 0.1, 0.2])

    def test_audio_past_half_a_step_is_not_paired(self) -> None:
        features = [feat(t=0.0, noise=22.0)]
        audio = [dataclasses.replace(HISS, t=0.07)]
        out = cs_junk.classify_all(features, audio, CFG)
        self.assertEqual([s.kind for s in out], [None])

    def test_audio_exactly_half_a_step_away_is_paired(self) -> None:
        features = [feat(t=0.3, noise=22.0)]
        audio = [dataclasses.replace(HISS, t=0.35)]
        out = cs_junk.classify_all(features, audio, CFG)
        self.assertEqual([s.kind for s in out], ["snow"])

    def test_feature_before_and_after_all_audio(self) -> None:
        features = [feat(t=0.0, noise=22.0), feat(t=0.5, noise=22.0)]
        audio = [dataclasses.replace(HISS, t=0.02), dataclasses.replace(HISS, t=0.48)]
        out = cs_junk.classify_all(features, audio, CFG)
        self.assertEqual([s.kind for s in out], ["snow", "snow"])

    def test_tie_prefers_the_earlier_audio(self) -> None:
        # Binary-exact times, so the two distances are truly equal.
        features = [feat(t=0.5, noise=22.0)]
        audio = [dataclasses.replace(HISS, t=0.25), dataclasses.replace(TONE, t=0.75)]
        out = cs_junk.classify_all(features, audio, CFG, step=1.0)
        self.assertEqual([s.kind for s in out], ["snow"])

    def test_out_of_order_audio_is_refused(self) -> None:
        # bisect would mispair silently, so an unsorted list must fail loudly.
        audio = [dataclasses.replace(HISS, t=0.2), dataclasses.replace(TONE, t=0.1)]
        with self.assertRaisesRegex(ValueError, "time order"):
            cs_junk.classify_all([feat(t=0.1)], audio, CFG)

    def test_equal_audio_times_are_accepted(self) -> None:
        audio = [dataclasses.replace(HISS, t=0.1), dataclasses.replace(TONE, t=0.1)]
        out = cs_junk.classify_all([feat(t=0.1, noise=22.0)], audio, CFG)
        self.assertEqual([s.kind for s in out], ["snow"])

    def test_accepts_a_generator_of_features(self) -> None:
        out = cs_junk.classify_all((feat(t=float(i)) for i in range(3)), [], CFG)
        self.assertEqual(len(out), 3)


if __name__ == "__main__":
    unittest.main()
