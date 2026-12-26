"""Decision and junk threshold options shared by `analyze`, `replan`, `reclock`, and `split`.

Each threshold option is written out, not generated from the dataclass's fields, so a
reader (or a tool reading the syntax tree) sees every option. The name is the field's
without its `_s` suffix; `cs_commands.settings_from` reads them back by field name, so a
field with no option here fails the commands suite.
"""

from __future__ import annotations

import argparse

from cs_commands import SECONDS, SHARE, VALUE
from cs_decide import DecideConfig
from cs_junk import JunkConfig


def add_decide_options(parser: argparse.ArgumentParser) -> None:
    """One option per DecideConfig field, defaulting to its default; its metavar is its unit."""
    d = DecideConfig()
    group = parser.add_argument_group("decision thresholds")
    group.add_argument(
        "--min-gap",
        dest="decide_min_gap_s",
        **SECONDS,
        default=d.min_gap_s,
        help="the shortest junk run between recordings that is a gap",
    )
    group.add_argument(
        "--jump-forward",
        dest="decide_jump_forward_s",
        **SECONDS,
        default=d.jump_forward_s,
        help="a forward clock jump past this marks a new recording",
    )
    group.add_argument(
        "--jump-backward",
        dest="decide_jump_backward_s",
        **SECONDS,
        default=d.jump_backward_s,
        help="a backward clock jump past this marks a new recording",
    )
    group.add_argument(
        "--clock-window",
        dest="decide_clock_window_s",
        **SECONDS,
        default=d.clock_window_s,
        help="how far either side of a cut its clock jump is looked for",
    )
    group.add_argument(
        "--stable-tolerance",
        dest="decide_stable_tolerance_s",
        **SECONDS,
        default=d.stable_tolerance_s,
        help="how far two readings may drift and still tick on together",
    )
    group.add_argument(
        "--edge-cap",
        dest="decide_edge_cap_s",
        **SECONDS,
        default=d.edge_cap_s,
        help="the most unstable picture trimmed off a clip's end",
    )
    group.add_argument(
        "--short-clip",
        dest="decide_short_clip_s",
        **SECONDS,
        default=d.short_clip_s,
        help="a clip shorter than this is flagged short",
    )
    group.add_argument(
        "--min-clip",
        dest="decide_min_clip_s",
        **SECONDS,
        default=d.min_clip_s,
        help="a clip shorter than this is dropped and listed in the report; 0 drops none",
    )
    group.add_argument(
        "--junk-edge",
        dest="decide_junk_edge_s",
        **SECONDS,
        default=d.junk_edge_s,
        help="a cut this close to a junk run is that run's own edge",
    )
    group.add_argument(
        "--min-stable-span",
        dest="decide_min_stable_span_s",
        **SECONDS,
        default=d.min_stable_span_s,
        help="a stable clock run shorter than this may be a misread",
    )
    group.add_argument(
        "--cut-merge",
        dest="decide_cut_merge_s",
        **SECONDS,
        default=d.cut_merge_s,
        help="cut candidates at most this far apart are one cut",
    )
    group.add_argument(
        "--day-vote",
        dest="decide_day_vote_s",
        **SECONDS,
        default=d.day_vote_s,
        help="the dates read this far either side of a reading vote on its date",
    )
    group.add_argument(
        "--fade-gap",
        dest="decide_fade_gap_s",
        **SECONDS,
        default=d.fade_gap_s,
        help="a black gap shorter than this that the clock ticks on through is a fade, "
        "not a gap; 0 turns it off",
    )
    group.add_argument(
        "--date-snap-floor",
        dest="decide_date_snap_floor",
        **SHARE,
        default=d.date_snap_floor,
        help="a share of the cut thresholds: a date boundary moves to the "
        "strongest change between its readings that reaches it; 0 keeps it midway",
    )
    group.add_argument(
        "--revert-window",
        dest="decide_revert_window_s",
        **SECONDS,
        default=d.revert_window_s,
        help="a date or clock stamp that changes back within this, with no cut or gap "
        "(nor, for a date, kept clock change) between, is a misread and both its "
        "boundaries are rejected; 0 turns it off",
    )
    group.add_argument(
        "--snow-stamp-readings",
        dest="decide_snow_stamp_readings",
        metavar="COUNT",
        type=int,
        default=d.snow_stamp_readings,
        help="a snow gap with at least this many dates read in it "
        "is picture, not a gap, unless the stamp changes across it; 0 turns it off",
    )
    group.add_argument(
        "--glitch-support",
        dest="decide_glitch_support_s",
        **SECONDS,
        default=d.glitch_support_s,
        help="a cut made only of junk runs under --min-gap is kept only with a "
        "detector's cut this near one of them; 0 keeps every one",
    )
    group.add_argument(
        "--flash-skip-share-max",
        dest="decide_flash_skip_share_max",
        **SHARE,
        default=d.flash_skip_share_max,
        help="a pairs cut only the single-frame rule gives, whose "
        "pair's skip score is under this share of its larger half, is a flash when the "
        "picture holds (--flash-hold-min); 0 turns the rule off",
    )
    group.add_argument(
        "--flash-hold-min",
        dest="decide_flash_hold_min",
        **VALUE,
        default=d.flash_hold_min,
        help="a correlation: such a cut is a flash, and dropped, when the "
        "frame 3 before it correlates over this with each of the 5 frames after that",
    )
    group.add_argument(
        "--motion-residual-max",
        dest="decide_motion_residual_max",
        **VALUE,
        default=d.motion_residual_max,
        help="a pairs cut whose flow-compensated step residual is at or below this is "
        "motion, not a camera stop, and is dropped; 0 or less turns the rule off",
    )
    group.add_argument(
        "--misread-digits",
        dest="decide_misread_digits",
        metavar="COUNT",
        type=int,
        default=d.misread_digits,
        help="a clock jump no cut claims whose reading after differs from the one "
        "before, carried on by the tape time within 1 s, in at least 1 and at most this "
        "many date, hour, and minute digits, at a minute rollover or a whole number of "
        "days off, is a misread and is rejected; 0 or less turns it off",
    )
    group.add_argument(
        "--gap-hold-max",
        dest="decide_gap_hold_max",
        **VALUE,
        default=d.gap_hold_max,
        help="a gap whose peak-score frame's picture hold is over this and peak score "
        "is under --gap-score-max is picture, not a gap, and is rejected; 0 or less, "
        "or 1 or more, turns the rule off",
    )
    group.add_argument(
        "--gap-score-max",
        dest="decide_gap_score_max",
        **VALUE,
        default=d.gap_score_max,
        help="the peak content score a gap must stay under for --gap-hold-max to "
        "reject it; 0 or less turns the rule off",
    )
    group.add_argument(
        "--cut-hold-max",
        dest="decide_cut_hold_max",
        **VALUE,
        default=d.cut_hold_max,
        help="an unconfirmed cut whose peak-score frame's picture hold is over this is "
        "rejected when a high-score frame lies within 5 s or its audio spectral step "
        "is under --cut-audio-step-min; 0 or less, or 1 or more, turns the rule off",
    )
    group.add_argument(
        "--cut-audio-step-min",
        dest="decide_cut_audio_step_min",
        **VALUE,
        default=d.cut_audio_step_min,
        help="the audio spectral step (cosine distance) an unconfirmed cut with "
        "picture hold over --cut-hold-max must reach to survive on audio alone; "
        "0 or less turns the audio check off",
    )
    group.add_argument(
        "--min-year",
        dest="decide_min_year",
        type=int,
        metavar="YEAR",
        default=d.min_year,
        help="earliest plausible stamp year; 0 or less turns the lower bound off",
    )
    group.add_argument(
        "--max-year",
        dest="decide_max_year",
        type=int,
        metavar="YEAR",
        default=d.max_year,
        help="latest plausible stamp year; 0 uses the current year, negative turns "
        "the upper bound off",
    )
    group.add_argument(
        "--date-hold-max",
        dest="decide_date_hold_max",
        **VALUE,
        default=d.date_hold_max,
        help="a date-only boundary whose picture hold at the boundary is over "
        "this is rejected as an OCR flicker; 0 or less, or 1 or more, turns the "
        "rule off",
    )


def add_junk_options(parser: argparse.ArgumentParser) -> None:
    """One option per JunkConfig field: luma and chroma on 0-255, loudness in dB."""
    j = JunkConfig()
    group = parser.add_argument_group("junk thresholds")
    group.add_argument(
        "--black-y-max",
        dest="junk_black_y_max",
        **VALUE,
        default=j.black_y_max,
        help="the highest mean luma a black field has",
    )
    group.add_argument(
        "--flat-std-max",
        dest="junk_flat_std_max",
        **VALUE,
        default=j.flat_std_max,
        help="the most luma spread a flat (generated) field has",
    )
    group.add_argument(
        "--blue-u-min",
        dest="junk_blue_u_min",
        **VALUE,
        default=j.blue_u_min,
        help="the least mean U chroma a blue field has",
    )
    group.add_argument(
        "--gray-chroma-max",
        dest="junk_gray_chroma_max",
        **VALUE,
        default=j.gray_chroma_max,
        help="how far U and V chroma may sit from neutral 128 for a flat field to "
        "count as gray; 0 or less turns the rule off",
    )
    group.add_argument(
        "--snow-noise-strong",
        dest="junk_snow_noise_strong",
        **VALUE,
        default=j.snow_noise_strong,
        help="noise at or past this is snow whatever the audio",
    )
    group.add_argument(
        "--snow-noise-weak",
        dest="junk_snow_noise_weak",
        **VALUE,
        default=j.snow_noise_weak,
        help="noise at or past this is snow when the audio is hiss",
    )
    group.add_argument(
        "--hiss-flatness-min",
        dest="junk_hiss_flatness_min",
        **VALUE,
        default=j.hiss_flatness_min,
        help="the least spectral flatness of tape hiss",
    )
    group.add_argument(
        "--hiss-rms-db-min",
        dest="junk_hiss_rms_db_min",
        **VALUE,
        default=j.hiss_rms_db_min,
        help="the least loudness of tape hiss, in dB",
    )
    group.add_argument(
        "--unstable-motion-min",
        dest="junk_unstable_motion_min",
        **VALUE,
        default=j.unstable_motion_min,
        help="frame-to-frame change at or past this is unstable picture",
    )
