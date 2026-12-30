"""Tests for cs_clean: the checked settings, the deinterlace choice, the chain, and argv."""

from __future__ import annotations

import argparse
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic Hypothesis profile
import cs_clean  # noqa: E402 - import follows the sys.path bootstrap above
from cs_clean import CleanSettings, Deinterlace  # noqa: E402 - same bootstrap
import cs_compare_variants  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
from cs_compare import IdetCounts  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap
from hypothesis import given  # noqa: E402 - same bootstrap
from hypothesis import strategies as st  # noqa: E402 - same bootstrap

SOURCE = ProbeFacts(duration=10.0, fps=30.0, width=720, height=480, has_audio=True)
BFF = IdetCounts(tff=2, bff=300, progressive=10, undetermined=7)
TFF = IdetCounts(tff=300, bff=2, progressive=10, undetermined=7)
FLAT = IdetCounts(tff=1, bff=2, progressive=300, undetermined=7)
GRAINY = IdetCounts(tff=1, bff=2, progressive=3, undetermined=300)
OFF = Deinterlace(False, None, "--deinterlace off")


class SettingsTests(unittest.TestCase):
    def test_the_defaults_are_the_chosen_chain_and_cuts_encode(self) -> None:
        s = CleanSettings()
        self.assertEqual(
            (
                s.deinterlace,
                s.band_lines,
                s.chroma_shift,
                s.denoise,
                s.crf,
                s.preset,
                s.audio,
            ),
            ("auto", 12, 4, "light", 18, "medium", True),
        )

    def test_every_value_out_of_range_or_unlisted_is_refused(self) -> None:
        bad: list[dict[str, object]] = [
            {"deinterlace": "maybe"}, {"denoise": "strong"}, {"preset": "-y"},
            {"band_lines": -1}, {"band_lines": 65}, {"band_lines": True},
            {"band_lines": 8.0}, {"chroma_shift": 17}, {"chroma_shift": -1},
            {"crf": 52}, {"crf": -1},
        ]  # fmt: skip
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(UsageError):
                CleanSettings(**fields)  # type: ignore[arg-type]

    def test_the_edges_of_each_range_are_allowed(self) -> None:
        CleanSettings(band_lines=0, chroma_shift=0, crf=0)
        CleanSettings(band_lines=64, chroma_shift=16, crf=51, preset="placebo")


class WholeNumberOptionTests(unittest.TestCase):
    def test_a_whole_number_in_range_is_its_value(self) -> None:
        parse = cs_clean.whole_number_option(0, 64)
        self.assertEqual([parse("0"), parse("8"), parse("64")], [0, 8, 64])

    def test_anything_else_is_refused_naming_the_range(self) -> None:
        parse = cs_clean.whole_number_option(0, 64)
        for text in ("-1", "65", "8.5", "eight", "", "8:y=0"):
            with (
                self.subTest(text=text),
                self.assertRaises(argparse.ArgumentTypeError) as e,
            ):
                parse(text)
            self.assertIn("from 0 to 64", str(e.exception))

    @given(st.text(max_size=12))
    def test_fuzz_whole_number_option(self, text: str) -> None:
        # Whatever the text, the answer is an int in range or a refusal: never free text.
        parse = cs_clean.whole_number_option(0, 16)
        try:
            value = parse(text)
        except argparse.ArgumentTypeError:
            return
        self.assertIs(type(value), int)
        self.assertTrue(0 <= value <= 16)


class DeinterlaceTests(unittest.TestCase):
    def test_auto_deinterlaces_an_interlaced_reading_in_its_field_order(self) -> None:
        self.assertEqual(
            cs_clean.choose_deinterlace("auto", BFF),
            Deinterlace(True, "bff", "idet read it interlaced"),
        )
        self.assertEqual(cs_clean.choose_deinterlace("auto", TFF).parity, "tff")

    def test_auto_leaves_any_other_reading_alone_and_says_which(self) -> None:
        for counts, verdict in ((FLAT, "progressive"), (GRAINY, "undetermined"),
                                (None, "unknown")):  # fmt: skip
            with self.subTest(verdict=verdict):
                self.assertEqual(
                    cs_clean.choose_deinterlace("auto", counts),
                    Deinterlace(False, None, f"idet read it {verdict}"),
                )

    def test_on_and_off_override_the_reading(self) -> None:
        self.assertEqual(
            cs_clean.choose_deinterlace("on", FLAT),
            Deinterlace(True, "bff", "--deinterlace on"),
        )
        self.assertEqual(cs_clean.choose_deinterlace("off", BFF), OFF)


class FieldOrderTests(unittest.TestCase):
    """bwdif's parity is the majority of idet's raw counts, whatever its verdict."""

    def test_on_over_a_reading_not_interlaced_leaning_bottom_first_is_bff(
        self,
    ) -> None:
        for counts in (FLAT, GRAINY):  # progressive and undetermined, bff > tff
            with self.subTest(counts=counts):
                choice = cs_clean.choose_deinterlace("on", counts)
                self.assertEqual((choice.applied, choice.parity), (True, "bff"))

    def test_on_over_a_reading_not_interlaced_leaning_top_first_is_tff(
        self,
    ) -> None:
        leaning_top = (
            IdetCounts(tff=2, bff=1, progressive=300, undetermined=7),
            IdetCounts(tff=2, bff=1, progressive=3, undetermined=300),
        )
        for counts in leaning_top:
            with self.subTest(counts=counts):
                choice = cs_clean.choose_deinterlace("on", counts)
                self.assertEqual((choice.applied, choice.parity), (True, "tff"))

    def test_on_with_tied_zero_or_no_counts_is_top_first(self) -> None:
        tie = IdetCounts(tff=5, bff=5, progressive=300, undetermined=7)
        zero = IdetCounts(tff=0, bff=0, progressive=0, undetermined=0)
        for counts in (tie, zero, None):
            with self.subTest(counts=counts):
                self.assertEqual(cs_clean.field_order(counts), "tff")
                choice = cs_clean.choose_deinterlace("on", counts)
                self.assertEqual((choice.applied, choice.parity), (True, "tff"))


class ClipNoteTests(unittest.TestCase):
    """The words in a cleaned clip's line: what was done to it, and why."""

    def test_a_deinterlaced_clip_names_its_field_order_and_where_it_came_from(
        self,
    ) -> None:
        cases = (
            (BFF, "bwdif bff, from idet's counts"),
            (TFF, "bwdif tff, from idet's counts"),
            (IdetCounts(5, 5, 300, 7), "bwdif tff, by default: idet's counts tie"),
            (None, "bwdif tff, by default: no idet reading"),
        )
        for counts, note in cases:
            with self.subTest(note=note):
                choice = cs_clean.choose_deinterlace("on", counts)
                self.assertEqual(cs_clean.clip_note(choice, counts), note)

    def test_a_clip_left_alone_says_why(self) -> None:
        cases = (
            ("auto", GRAINY, "not deinterlaced: idet read it undetermined"),
            ("auto", FLAT, "not deinterlaced: idet read it progressive"),
            ("auto", None, "not deinterlaced: idet read it unknown"),
            ("off", BFF, "not deinterlaced: --deinterlace off"),
        )
        for mode, counts, note in cases:
            with self.subTest(note=note):
                choice = cs_clean.choose_deinterlace(mode, counts)
                self.assertEqual(cs_clean.clip_note(choice, counts), note)


class ChainTests(unittest.TestCase):
    def test_the_default_chain_runs_every_step_in_order(self) -> None:
        chain = cs_clean.filter_chain(
            CleanSettings(), cs_clean.choose_deinterlace("auto", BFF)
        )
        self.assertEqual(
            chain,
            "bwdif=mode=send_frame:parity=bff:deint=all,"
            "drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,"
            "chromashift=cbh=-4:crh=-4,hqdn3d=2:1.5:3:2.25",
        )

    def test_each_value_reaches_its_step(self) -> None:
        settings = CleanSettings(band_lines=12, chroma_shift=2)
        self.assertEqual(
            cs_clean.filter_chain(settings, OFF),
            "drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,"
            "chromashift=cbh=-2:crh=-2,hqdn3d=2:1.5:3:2.25",
        )

    def test_zero_and_none_turn_their_steps_off(self) -> None:
        settings = CleanSettings(band_lines=0, chroma_shift=0, denoise="none")
        self.assertEqual(cs_clean.filter_chain(settings, OFF), "null")
        on = cs_clean.choose_deinterlace("on", TFF)
        self.assertEqual(
            cs_clean.filter_chain(settings, on),
            "bwdif=mode=send_frame:parity=tff:deint=all",
        )

    def test_fps_normalizes_cfr_right_after_bwdif_when_deinterlaced(self) -> None:
        bff = cs_clean.choose_deinterlace("auto", BFF)
        self.assertEqual(
            cs_clean.filter_chain(CleanSettings(), bff, fps=30000 / 1001),
            "bwdif=mode=send_frame:parity=bff:deint=all,fps=30000/1001,"
            "drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,"
            "chromashift=cbh=-4:crh=-4,hqdn3d=2:1.5:3:2.25",
        )
        minimal = CleanSettings(band_lines=0, chroma_shift=0, denoise="none")
        tff = cs_clean.choose_deinterlace("on", TFF)
        self.assertEqual(
            cs_clean.filter_chain(minimal, tff, fps=25.0),
            "bwdif=mode=send_frame:parity=tff:deint=all,fps=25",
        )
        for bad_fps in (0.0, -29.97, float("inf"), float("nan")):
            with self.subTest(fps=bad_fps):
                self.assertEqual(
                    cs_clean.filter_chain(minimal, tff, fps=bad_fps),
                    "bwdif=mode=send_frame:parity=tff:deint=all",
                )

    def test_fps_is_ignored_when_not_deinterlaced(self) -> None:
        chain = cs_clean.filter_chain(CleanSettings(), OFF, fps=30000 / 1001)
        self.assertNotIn("fps=", chain)
        self.assertEqual(
            chain,
            "drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,"
            "chromashift=cbh=-4:crh=-4,hqdn3d=2:1.5:3:2.25",
        )


class ArgvTests(unittest.TestCase):
    def test_every_pass_reads_the_clip_as_mp4_whatever_it_holds(self) -> None:
        # Unforced, ffmpeg sniffs the content: an ffconcat script named `.mp4` would
        # be read as one, pulling in a file clean never listed.
        idet = cs_clean.idet_argv("ffmpeg", Path("c.mp4"))
        encode = cs_clean.encode_argv(
            "ffmpeg", Path("c.mp4"), "null", CleanSettings(), Path("o.part.mp4")
        )
        for argv in (idet, encode):
            at = argv.index("-i")
            self.assertEqual(argv[at - 2 : at + 2], ["-f", "mp4", "-i", "file:c.mp4"])

    def test_idet_reads_the_whole_clip_as_a_file(self) -> None:
        argv = cs_clean.idet_argv("ffmpeg", Path("-x.mp4"))
        self.assertEqual(argv[argv.index("-i") + 1], "file:-x.mp4")
        self.assertIn("-map", argv)
        self.assertEqual(argv[argv.index("-map") + 1], "0:v:0")
        self.assertEqual(argv[-6:], ["-an", "-vf", "idet", "-f", "null", "-"])
        self.assertNotIn("-ss", argv)

    def test_the_encode_copies_the_audio_when_disabled_and_encodes_as_cut_does(
        self,
    ) -> None:
        settings = CleanSettings(crf=20, preset="slow", audio=False)
        argv = cs_clean.encode_argv(
            "ffmpeg", Path("c.mp4"), "null", settings, Path("o.part.mp4")
        )
        self.assertEqual(argv[-1], "file:o.part.mp4")
        joined = " ".join(argv)
        for piece in ("-map 0:v:0 -map 0:a?", "-vf null", "-c:v libx264 -crf 20",
                      "-preset slow", "-pix_fmt yuv420p", "-c:a copy", "-y"):  # fmt: skip
            self.assertIn(piece, joined)
        self.assertNotIn("aac", argv)

    def _argv(self, settings: CleanSettings) -> list[str]:
        return cs_clean.encode_argv(
            "ffmpeg", Path("c.mp4"), "null", settings, Path("o.part.mp4")
        )

    def test_audio_chain_is_the_owners_chain(self) -> None:
        self.assertTrue(
            cs_clean.AUDIO_CHAIN.startswith("aresample=async=1:first_pts=0,")
        )
        self.assertEqual(
            cs_clean.AUDIO_CHAIN,
            "aresample=async=1:first_pts=0,"
            "highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,"
            "dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled",
        )

    def test_audio_bitrate_matches_cut(self) -> None:
        self.assertEqual(cs_clean.AUDIO_BITRATE, cs_cut.EncodeSettings().audio_bitrate)

    def test_audio_chain_passes_compare_audio_rules(self) -> None:
        # A later edit must not slip in a filter compare --audio would refuse.
        cs_compare_variants.parse_baseline(
            cs_clean.AUDIO_CHAIN, cs_compare_variants.AUDIO_RULES
        )

    def test_encode_filters_audio_by_default(self) -> None:
        argv = self._argv(cs_clean.CleanSettings())
        joined = " ".join(argv)
        self.assertIn("-af " + cs_clean.AUDIO_CHAIN, joined)
        self.assertIn("-c:a aac -b:a 192k", joined)
        self.assertNotIn("-c:a copy", joined)
        self.assertIn("-map 0:a?", joined)  # every audio stream, not only the first

    def test_audio_bitrate_is_validated_and_forwarded_to_ffmpeg(self) -> None:
        argv = self._argv(cs_clean.CleanSettings(audio_bitrate="128k"))
        self.assertIn("-c:a aac -b:a 128k", " ".join(argv))
        with self.assertRaises(UsageError):
            cs_clean.CleanSettings(audio_bitrate="bad")

    def test_encode_copies_audio_when_disabled(self) -> None:
        argv = self._argv(cs_clean.CleanSettings(audio=False))
        self.assertIn("-c:a copy", " ".join(argv))
        self.assertNotIn("-af", argv)

    def test_the_timeout_grows_with_the_clip(self) -> None:
        self.assertEqual(cs_clean.run_timeout(0.0), cs_clean.TIMEOUT_BASE_S)
        self.assertGreater(cs_clean.run_timeout(600.0), cs_clean.run_timeout(10.0))

    def test_the_timeout_is_capped_for_a_huge_claimed_duration(self) -> None:
        self.assertEqual(cs_clean.run_timeout(1e9), cs_clean.TIMEOUT_MAX_S)
        self.assertEqual(cs_clean.run_timeout(float("inf")), cs_clean.TIMEOUT_MAX_S)
        self.assertEqual(cs_clean.run_timeout(-5.0), cs_clean.TIMEOUT_BASE_S)
        self.assertEqual(cs_clean.run_timeout(float("nan")), cs_clean.TIMEOUT_BASE_S)


class CheckTests(unittest.TestCase):
    def test_a_cleaned_clip_like_its_source_passes(self) -> None:
        cs_clean.check_cleaned(SOURCE, SOURCE)
        within = ProbeFacts(10.03, 30.0, 720, 480, has_audio=True)
        cs_clean.check_cleaned(SOURCE, within)

    def test_a_cleaned_clip_off_its_source_fails_saying_how(self) -> None:
        cases = (
            (
                ProbeFacts(10.0, 30.0, 360, 480, has_audio=True),
                "is 360x480, not 720x480",
            ),
            (ProbeFacts(10.0, 30.0, 720, 480, has_audio=False), "has no audio"),
            (ProbeFacts(9.9, 30.0, 720, 480, has_audio=True), "lasts 9.900 s"),
        )
        for cleaned, words in cases:
            with self.subTest(words=words), self.assertRaises(ProcessError) as e:
                cs_clean.check_cleaned(SOURCE, cleaned)
            self.assertIn(words, str(e.exception))

    def test_a_silent_source_may_clean_silent(self) -> None:
        silent = ProbeFacts(10.0, 30.0, 720, 480, has_audio=False)
        cs_clean.check_cleaned(silent, silent)
        cs_clean.check_cleaned(silent, silent, audio=True)

    def test_under_audio_each_audio_stream_must_keep_its_length(self) -> None:
        two = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.0, 9.5)
        )
        within = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.08, 9.42)
        )
        cs_clean.check_cleaned(two, within, audio=True)
        bad_cases = (
            (
                ProbeFacts(
                    10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.0, 4.5)
                ),
                "audio stream 1 lasts 4.500 s, not the source's 9.500 s",
            ),
            (
                ProbeFacts(
                    10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.0,)
                ),
                "1 audio stream(s), not the source's 2",
            ),
        )
        for cleaned, words in bad_cases:
            with self.subTest(words=words), self.assertRaises(ProcessError) as e:
                cs_clean.check_cleaned(two, cleaned, audio=True)
            self.assertIn(words, str(e.exception))
        # Missing per-stream duration falls back to container duration
        unknown_source = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(None,)
        )
        known_cleaned = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.0,)
        )
        cs_clean.check_cleaned(unknown_source, known_cleaned, audio=True)
        unknown_cleaned = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(None,)
        )
        cs_clean.check_cleaned(known_cleaned, unknown_cleaned, audio=True)

    def test_without_audio_flag_stream_durations_are_not_checked(self) -> None:
        source = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(10.0,)
        )
        short_audio = ProbeFacts(
            10.0, 30.0, 720, 480, has_audio=True, audio_durations=(4.0,)
        )
        cs_clean.check_cleaned(source, short_audio)

    def test_a_band_as_tall_as_the_picture_is_refused(self) -> None:
        cs_clean.check_band_fits(CleanSettings(band_lines=64), SOURCE)
        short = ProbeFacts(10.0, 30.0, 64, 64, has_audio=True)
        with self.assertRaisesRegex(UsageError, "--band-lines 64 is not below"):
            cs_clean.check_band_fits(CleanSettings(band_lines=64), short)


class NameTests(unittest.TestCase):
    def test_a_part_keeps_the_clips_name_before_its_suffix(self) -> None:
        self.assertEqual(cs_clean.part_name("t_clip01.mp4"), "t_clip01.part.mp4")

    def test_tiny_fps_omits_fps_filter_from_chain(self) -> None:
        chain = cs_clean.filter_chain(
            CleanSettings(band_lines=0, chroma_shift=0, denoise="none"),
            Deinterlace(True, "tff", "interlaced"),
            fps=1e-6,
        )
        self.assertNotIn("fps=", chain)

    def test_only_a_finished_clip_is_cleaned_and_the_rest_say_why(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("a.mp4", "._a.mp4", "a.part.mp4", "notes.txt", "B.MP4"):
                (folder / name).write_bytes(b"x")
            (folder / "sub.mp4").mkdir()
            reasons = {p.name: cs_clean.skip_reason(p) for p in folder.iterdir()}
        self.assertEqual(
            reasons,
            {"a.mp4": None, "._a.mp4": "a hidden file",
             "a.part.mp4": "a part file left by an unfinished encode",
             "notes.txt": "not a .mp4 clip", "B.MP4": None,
             "sub.mp4": "not a file"},
        )  # fmt: skip


if __name__ == "__main__":
    unittest.main()
