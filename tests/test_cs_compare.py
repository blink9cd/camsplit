"""Tests for cs_compare: the excerpt, the still picks, idet, failure reasons, and every argv."""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_compare  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_compare import Excerpt, IdetCounts  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
FACTS = ProbeFacts(duration=20.0, fps=FPS, width=720, height=480, has_audio=True)
EXCERPT = Excerpt(start=1.0, seconds=2.0, fps=FPS, width=720, height=480, frames=59)
CLIP = Path("c.mp4")
#: The demuxer whitelist every read of the clip carries (cs_probe.input_args).
WL = "-format_whitelist", cs_probe.FORMAT_WHITELIST


class OptionTypeTests(unittest.TestCase):
    def test_seconds_takes_a_positive_finite_number_up_to_the_cap(self) -> None:
        self.assertEqual(cs_compare.seconds_option("2.5"), 2.5)
        self.assertEqual(cs_compare.seconds_option("120"), cs_compare.MAX_SECONDS)
        for text in ["0", "-1", "120.001", "nan", "inf", "x"]:
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                cs_compare.seconds_option(text)

    def test_start_takes_a_finite_number_of_at_least_zero(self) -> None:
        self.assertEqual(cs_compare.start_option("0"), 0.0)
        self.assertEqual(cs_compare.start_option("3.25"), 3.25)
        for text in ["-0.5", "nan", "inf", "x"]:
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                cs_compare.start_option(text)

    def test_stills_takes_a_whole_number_from_one_to_eight(self) -> None:
        self.assertEqual(cs_compare.stills_option("1"), 1)
        self.assertEqual(cs_compare.stills_option("8"), 8)
        for text in ["0", "9", "2.5", "x"]:
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                cs_compare.stills_option(text)


class ExcerptTests(unittest.TestCase):
    def test_an_excerpt_inside_the_clip_keeps_its_length(self) -> None:
        self.assertEqual(
            cs_compare.excerpt_of(FACTS, 1.0, 2.0),
            Excerpt(start=1.0, seconds=2.0, fps=FPS, width=720, height=480, frames=59),
        )

    def test_an_excerpt_past_the_end_is_clamped_to_it(self) -> None:
        ex = cs_compare.excerpt_of(FACTS, 15.0, 10.0)
        self.assertEqual((ex.seconds, ex.frames), (5.0, 149))

    def test_a_start_at_or_past_the_end_is_refused(self) -> None:
        for start in (20.0, 25.0):
            with (
                self.subTest(start=start),
                self.assertRaisesRegex(UsageError, "--start"),
            ):
                cs_compare.excerpt_of(FACTS, start, 2.0)

    def test_an_excerpt_shorter_than_a_frame_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "frame"):
            cs_compare.excerpt_of(FACTS, 19.99, 2.0)


class StillPickTests(unittest.TestCase):
    def test_picks_are_spread_evenly_inside_the_excerpt(self) -> None:
        self.assertEqual(cs_compare.still_picks(3, 300), (50, 150, 250))
        self.assertEqual(cs_compare.still_picks(1, 59), (30,))
        self.assertEqual(cs_compare.still_picks(2, 10), (2, 8))

    def test_picks_are_clamped_to_the_last_frame_and_unique(self) -> None:
        self.assertEqual(cs_compare.still_picks(2, 1), (0,))
        self.assertEqual(cs_compare.still_picks(8, 3), (0, 1, 2))

    @given(st.integers(1, 8), st.integers(1, 100_000))
    def test_picks_are_sorted_unique_frames_of_the_excerpt(
        self, count: int, frames: int
    ) -> None:
        picks = cs_compare.still_picks(count, frames)
        self.assertEqual(list(picks), sorted(set(picks)))
        self.assertTrue(1 <= len(picks) <= count)
        self.assertTrue(all(0 <= k < frames for k in picks))
        if frames >= 2 * count:
            self.assertEqual(len(picks), count)


IDET_STDERR = """\
[Parsed_idet_0 @ 0x1] Repeated Fields: Neither: 50 Top: 0 Bottom: 0
[Parsed_idet_0 @ 0x1] Single frame detection: TFF: 1 BFF: 2 Progressive: 3 Undetermined: 4
[Parsed_idet_0 @ 0x1] Multi frame detection: TFF:     0 BFF:     0 Progressive:     0 Undetermined:     0
[Parsed_idet_0 @ 0x2] Single frame detection: TFF: 30 BFF: 2 Progressive: 9 Undetermined: 9
[Parsed_idet_0 @ 0x2] Multi frame detection: TFF:    35 BFF:    16 Progressive:     9 Undetermined:     0
"""  # noqa: E501 - ffmpeg's own lines, verbatim


class IdetTests(unittest.TestCase):
    def test_the_last_multi_frame_line_gives_the_counts(self) -> None:
        # ffmpeg can configure a graph twice; the first instance reports all zeros.
        self.assertEqual(cs_compare.parse_idet(IDET_STDERR), IdetCounts(35, 16, 9, 0))

    def test_a_missing_line_gives_none(self) -> None:
        self.assertIsNone(cs_compare.parse_idet("no idet here\n"))

    def test_the_verdict(self) -> None:
        self.assertEqual(
            cs_compare.idet_verdict(IdetCounts(35, 16, 9, 0)), "interlaced"
        )
        self.assertEqual(cs_compare.idet_verdict(IdetCounts(5, 4, 9, 0)), "progressive")
        # Undetermined frames decide only when they outnumber every frame idet called.
        self.assertEqual(
            cs_compare.idet_verdict(IdetCounts(0, 0, 0, 9)), "undetermined"
        )
        self.assertEqual(
            cs_compare.idet_verdict(IdetCounts(3, 3, 3, 10)), "undetermined"
        )
        self.assertEqual(
            cs_compare.idet_verdict(IdetCounts(3, 3, 6, 10)), "progressive"
        )
        self.assertEqual(cs_compare.idet_verdict(IdetCounts(4, 3, 3, 10)), "interlaced")
        self.assertEqual(cs_compare.idet_verdict(None), "unknown")

    @given(st.text(), st.tuples(*[st.integers(0, 10**9)] * 4), st.text())
    def test_fuzz_parse_idet(
        self, before: str, counts: tuple[int, int, int, int], after: str
    ) -> None:
        # Any text parses or gives None; a line written into it is read back.
        cs_compare.parse_idet(before + after)
        tff, bff, prog, und = counts
        line = (
            f"\nMulti frame detection: TFF: {tff} BFF: {bff} "
            f"Progressive: {prog} Undetermined: {und}\n"
        )
        clean_after = after
        while "Multi frame detection" in clean_after:
            clean_after = clean_after.replace("Multi frame detection", "")
        self.assertEqual(
            cs_compare.parse_idet(before + line + clean_after), IdetCounts(*counts)
        )


class ArgvTests(unittest.TestCase):
    def test_every_pass_seeks_on_the_input_side_to_the_millisecond(self) -> None:
        ex = Excerpt(start=1.23456, seconds=2.0, fps=FPS, width=8, height=6, frames=59)
        self.assertEqual(
            cs_compare.input_args(CLIP, ex),
            ["-ss", "1.235", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4"],
        )

    def test_a_clip_named_mp4_is_read_as_mp4_and_any_other_within_the_whitelist(
        self,
    ) -> None:
        # Unforced, ffmpeg sniffs the content: an ffconcat script would be read as one.
        # compare also takes a whole tape, in any accepted container, so a name that is
        # not `.mp4` keeps ffmpeg's own reading, but only as a whitelisted demuxer.
        self.assertEqual(
            cs_compare.input_args(Path("C.MP4"), EXCERPT)[-6:],
            [*WL, "-f", "mp4", "-i", "file:C.MP4"],
        )
        self.assertEqual(
            cs_compare.input_args(Path("tape.mkv"), EXCERPT),
            ["-ss", "1.000", "-t", "2.000", *WL, "-i", "file:tape.mkv"],
        )

    def test_the_idet_pass_logs_at_info_level_into_null(self) -> None:
        self.assertEqual(
            cs_compare.idet_argv("ffmpeg", CLIP, EXCERPT),
            ["ffmpeg", "-hide_banner", "-nostats", "-nostdin",
             "-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4",
             "-an", "-vf", "idet", "-f", "null", "-"],
        )  # fmt: skip

    def test_the_timing_pass_is_the_filter_alone_into_null(self) -> None:
        self.assertEqual(
            cs_compare.timing_argv("ffmpeg", CLIP, EXCERPT, Variant("a", "hqdn3d=4")),
            ["ffmpeg", "-v", "error", "-nostdin",
             "-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4",
             "-an", "-vf", "hqdn3d=4", "-f", "null", "-"],
        )  # fmt: skip

    def test_the_original_stills_graph_selects_each_pick_unfiltered(self) -> None:
        self.assertEqual(
            cs_compare.original_stills_graph((10, 30)),
            "[0:v]split=2[s0][s1];[s0]select=eq(n\\,10)[p0];[s1]select=eq(n\\,30)[p1]",
        )

    def test_the_original_stills_argv_writes_one_png_per_pick(self) -> None:
        parts = [Path("s") / "original_01.part.png", Path("s") / "original_02.part.png"]
        argv = cs_compare.original_stills_argv("ffmpeg", CLIP, EXCERPT, (10, 30), parts)
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-nostdin", "-y",
             "-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4",
             "-filter_complex", cs_compare.original_stills_graph((10, 30)),
             "-map", "[p0]", "-frames:v", "1", "-update", "1", "file:" + str(parts[0]),
             "-map", "[p1]", "-frames:v", "1", "-update", "1", "file:" + str(parts[1])],
        )  # fmt: skip

    def test_the_render_graph_stacks_and_takes_stills_before_the_encode(self) -> None:
        self.assertEqual(
            cs_compare.render_graph("hqdn3d=4", (10, 30)),
            "[0:v]split=2[o][f];[o]format=yuv420p[ov];"
            "[f]hqdn3d=4,split=3[fv][s0][s1];[fv]format=yuv420p[fy];"
            "[ov][fy]hstack[out];"
            "[s0]select=eq(n\\,10)[p0];[s1]select=eq(n\\,30)[p1]",
        )

    def test_the_render_argv_encodes_the_stack_and_writes_each_still(self) -> None:
        video = Path("v") / "a.part.mp4"
        stills = [Path("s") / "a_01.part.png"]
        argv = cs_compare.render_argv(
            "ffmpeg", CLIP, EXCERPT, Variant("a", "deshake"), (10,), video, stills
        )
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-nostdin", "-y",
             "-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4",
             "-filter_complex", cs_compare.render_graph("deshake", (10,)),
             "-map", "[out]", "-an", "-c:v", "libx264", "-crf", "16",
             "-preset", "medium", "-pix_fmt", "yuv420p", "file:" + str(video),
             "-map", "[p0]", "-frames:v", "1", "-update", "1", "file:" + str(stills[0])],
        )  # fmt: skip

    def test_the_timeout_grows_with_the_excerpt(self) -> None:
        self.assertEqual(cs_compare.run_timeout(0.0), 120.0)
        self.assertEqual(cs_compare.run_timeout(10.0), 720.0)


class DecodedFramesTests(unittest.TestCase):
    def test_idet_counts_give_the_frames_the_excerpt_decodes_to(self) -> None:
        # The probed duration is the container's, which longer audio can stretch.
        ex = cs_compare.with_decoded_frames(EXCERPT, IdetCounts(1, 2, 3, 4))
        self.assertEqual(ex.frames, 10)
        self.assertEqual(ex.seconds, EXCERPT.seconds)

    def test_no_idet_summary_keeps_the_estimate(self) -> None:
        self.assertEqual(cs_compare.with_decoded_frames(EXCERPT, None), EXCERPT)

    def test_an_excerpt_decoding_to_no_frame_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "--start 1 .*no video frame"):
            cs_compare.with_decoded_frames(EXCERPT, IdetCounts(0, 0, 0, 0))


HSTACK_TAIL = (
    "[Parsed_hstack_4 @ 0x1] Input 1 height 120 does not match input 0 height 240.\n"
    "[Parsed_hstack_4 @ 0x1] Failed to configure output pad on Parsed_hstack_4\n"
    "Error reinitializing filters!\n"
    "Conversion failed!\n"
)


class FailureReasonTests(unittest.TestCase):
    def test_the_reason_is_the_first_line_naming_the_problem(self) -> None:
        message = f"/opt/bin/ffmpeg exited 234: {HSTACK_TAIL}"
        self.assertEqual(
            cs_compare.failure_reason(message, ["/opt/bin/ffmpeg"]),
            "ffmpeg exited 234: Input 1 height 120 does not match input 0 height 240.",
        )

    def test_a_tail_cut_mid_line_drops_its_partial_first_line(self) -> None:
        tail = ("x" * cs_proc.STDERR_TAIL_CHARS + "cut word\n" + HSTACK_TAIL)[
            -cs_proc.STDERR_TAIL_CHARS :
        ]
        self.assertTrue(tail.startswith("xxx"))
        self.assertEqual(
            cs_compare.failure_reason(f"ffmpeg exited 1: {tail}", ["ffmpeg"]),
            "ffmpeg exited 1: Input 1 height 120 does not match input 0 height 240.",
        )

    def test_a_cut_tail_of_one_line_keeps_it(self) -> None:
        tail = "word " * (cs_proc.STDERR_TAIL_CHARS // 5)
        reason = cs_compare.failure_reason(f"ffmpeg exited 1: {tail}", ["ffmpeg"])
        self.assertTrue(reason.startswith("ffmpeg exited 1: word word"), reason)

    def test_any_reason_is_one_line_of_whole_words_within_the_cap(self) -> None:
        words = " ".join(f"word{i}" for i in range(200))
        for message in [
            f"ffmpeg exited 1: {words}",
            f"the filter broke\nacross {words}",
            "ffmpeg exited 1: \n\n",
            "/x/ffprobe timed out after 180 s",
        ]:
            with self.subTest(message=message[:30]):
                reason = cs_compare.failure_reason(message, ["/x/ffprobe", "ffmpeg"])
                self.assertNotIn("\n", reason)
                self.assertLessEqual(len(reason), cs_compare.MAX_REASON_CHARS)
                body = reason.removesuffix(" ...")
                self.assertTrue(all(w in message for w in body.split()))
        self.assertEqual(
            cs_compare.failure_reason(
                "/x/ffprobe timed out after 180 s", ["/x/ffprobe"]
            ),
            "ffprobe timed out after 180 s",
        )
        self.assertEqual(
            cs_compare.failure_reason("ffmpeg exited 1: \n\n", ["ffmpeg"]),
            "ffmpeg exited 1",
        )

    def test_failure_reason_escapes_control_and_format_characters(self) -> None:
        reason = cs_compare.failure_reason(
            "ffmpeg exited 1: bad \x1b[31mred\u202e", ["ffmpeg"]
        )
        self.assertNotIn("\x1b", reason)
        self.assertNotIn("\u202e", reason)
        self.assertIn("\\x1b", reason)
        self.assertIn("\\u202e", reason)

    @given(st.text(max_size=900))
    def test_fuzz_failure_reason(self, message: str) -> None:
        # Any message gives one line within the cap, never an exception.
        reason = cs_compare.failure_reason(message, ["ffmpeg"])
        self.assertEqual(len(reason.splitlines()), min(1, len(reason)))
        self.assertLessEqual(len(reason), cs_compare.MAX_REASON_CHARS)


SIZE_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:c.mp4':
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 720x480 [SAR 8:9 DAR 4:3], 29.97 fps (default)
Stream mapping:
  Stream #0:0 -> #0:0 (h264 (native) -> wrapped_avframe (native))
Output #0, null, to 'pipe:':
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 720x240 [SAR 8:9 DAR 8:3], q=2-31, 200 kb/s, 29.97 fps (default)
"""  # noqa: E501 - ffmpeg's own lines, verbatim


class SizeProbeTests(unittest.TestCase):
    def test_the_probe_is_one_frame_of_the_filter_alone_at_info_level(self) -> None:
        self.assertEqual(
            cs_compare.size_probe_argv("ffmpeg", CLIP, EXCERPT, Variant("a", "crop")),
            ["ffmpeg", "-hide_banner", "-nostats", "-nostdin",
             "-ss", "1.000", "-t", "2.000", *WL, "-f", "mp4", "-i", "file:c.mp4",
             "-an", "-vf", "crop", "-frames:v", "1", "-f", "null", "-"],
        )  # fmt: skip

    def test_the_size_is_the_outputs_not_the_inputs(self) -> None:
        self.assertEqual(cs_compare.parse_output_size(SIZE_STDERR), (720, 240))

    def test_an_input_name_spoofing_an_output_stream_is_not_read(self) -> None:
        # ffmpeg echoes the input's name before its own output section, so a name
        # holding line breaks can carry an output stream line of its own.
        spoof = (
            "x\nOutput #0, null, to 'pipe:':\n"
            "  Stream #0:0: Video: wrapped_avframe, yuv420p, 9x9, q=2-31\n.mp4"
        )
        log = SIZE_STDERR.replace("file:c.mp4", f"file:{spoof}")
        self.assertEqual(cs_compare.parse_output_size(log), (720, 240))

    def test_no_output_stream_gives_none(self) -> None:
        self.assertIsNone(cs_compare.parse_output_size(SIZE_STDERR.split("Output")[0]))

    @given(st.text(max_size=300), st.integers(1, 99_999), st.integers(1, 99_999))
    def test_fuzz_parse_output_size(self, noise: str, width: int, height: int) -> None:
        # Any text parses or gives None; an output stream line written after it is read.
        cs_compare.parse_output_size(noise)
        line = f"\nOutput #0, null:\n  Stream #0:0: Video: raw, {width}x{height} ,"
        self.assertEqual(
            cs_compare.parse_output_size(noise.replace("Output", "") + line),
            (width, height),
        )

    def test_only_a_changed_size_is_a_reason(self) -> None:
        self.assertIsNone(cs_compare.size_change((720, 480), EXCERPT))
        self.assertIsNone(cs_compare.size_change(None, EXCERPT))
        self.assertEqual(
            cs_compare.size_change((720, 240), EXCERPT),
            "the filter changed the picture's size: the filtered picture is 720x240, "
            "not 720x480",
        )


class StackProbeTests(unittest.TestCase):
    def test_the_probe_counts_the_videos_packets(self) -> None:
        self.assertEqual(
            cs_compare.stack_probe_argv("ffprobe", Path("v.mp4")),
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
             "-show_entries", "stream=width,height,nb_read_packets",
             "-of", "default=noprint_wrappers=1", "file:v.mp4"],
        )  # fmt: skip

    def test_its_output_is_read_in_any_order(self) -> None:
        self.assertEqual(
            cs_compare.parse_stack_probe(
                "nb_read_packets=59\nwidth=1440\nheight=480\n"
            ),
            cs_compare.StackFacts(1440, 480, 59),
        )

    def test_unreadable_output_is_a_process_error(self) -> None:
        for out in [
            "",
            "width=1440\nheight=480\n",
            "width=x\nheight=1\nnb_read_packets=1",
        ]:
            with self.subTest(out=out), self.assertRaises(ProcessError):
                cs_compare.parse_stack_probe(out)

    def test_the_stack_must_be_the_excerpt_twice_over_frame_for_frame(self) -> None:
        cs_compare.check_stack(cs_compare.StackFacts(1440, 480, 59), EXCERPT)
        with self.assertRaisesRegex(ProcessError, "is 1080x480, not 1440x480"):
            cs_compare.check_stack(cs_compare.StackFacts(1080, 480, 59), EXCERPT)
        with self.assertRaisesRegex(
            ProcessError, "holds 20 frames where the excerpt has 59"
        ):
            cs_compare.check_stack(cs_compare.StackFacts(1440, 480, 20), EXCERPT)


class NameTests(unittest.TestCase):
    def test_the_output_names_and_their_part_names(self) -> None:
        self.assertEqual(cs_compare.still_name("bwdif", 2), "bwdif_02.png")
        self.assertEqual(cs_compare.video_name("bwdif"), "bwdif.mp4")
        self.assertEqual(
            cs_compare.part_path(Path("v") / "bwdif.mp4"), Path("v") / "bwdif.part.mp4"
        )


if __name__ == "__main__":
    unittest.main()
