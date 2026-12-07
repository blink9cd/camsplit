"""Tests for cs_compare_audio's stream probe: its argv, and parse_audio_probe.

Also how every read of the clip is forced to MP4 when the clip is named `.mp4`.

The rest of cs_compare_audio is tested in test_cs_compare_audio.py.
"""

from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_compare_audio  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_audio_cli  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
from cs_compare_audio import AudioExcerpt, AudioFacts  # noqa: E402 - same bootstrap
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

CLIP = Path("c.mp4")
#: The demuxer whitelist every read of the clip carries (cs_probe.input_args).
WL = ["-format_whitelist", cs_probe.FORMAT_WHITELIST]
# Captured from ffprobe over a one-second MPEG transport stream holding one mp2 audio
# stream (sine, 44.1 kHz mono) and one mpeg2video stream. The transport stream prints
# its one audio stream twice, once more under its program, which is why the index is
# probed. The old probe, `stream=sample_rate,channels`, printed "44100,1\n\n44100,1\n"
# over the same file, two lines the parser read as two streams.
TS_PROBE_STDOUT = "1,44100,1\n\n1,44100,1\n"


class AudioProbeTests(unittest.TestCase):
    def test_the_probe_lists_every_audio_streams_index_rate_and_channels(self) -> None:
        self.assertEqual(
            cs_compare_audio.audio_probe_argv("ffprobe", CLIP),
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index,sample_rate,channels",
             "-of", "csv=p=0", *WL, "-f", "mp4", "file:c.mp4"],
        )  # fmt: skip

    def test_a_transport_streams_program_repeat_is_one_stream(self) -> None:
        self.assertEqual(
            cs_compare_audio.parse_audio_probe(TS_PROBE_STDOUT),
            AudioFacts(44100, 1, 1),
        )

    def test_one_stream_gives_its_facts(self) -> None:
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("1,48000,2\n"), AudioFacts(48000, 2, 1)
        )

    def test_several_streams_are_counted_and_the_first_is_read(self) -> None:
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("1,44100,1\n2,48000,2\n3,48000,6\n"),
            AudioFacts(44100, 1, 3),
        )

    def test_a_repeated_index_is_counted_once(self) -> None:
        out = "1,44100,1\n2,48000,2\n1,44100,1\n2,48000,2\n"
        self.assertEqual(
            cs_compare_audio.parse_audio_probe(out), AudioFacts(44100, 1, 2)
        )

    def test_no_line_at_all_is_no_audio_stream(self) -> None:
        for out in ["", "\n", "  \n\n"]:
            with self.subTest(out=out):
                self.assertIsNone(cs_compare_audio.parse_audio_probe(out))

    def test_blank_lines_are_ignored(self) -> None:
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("\n\n0,48000,2\n\n  \n1,44100,1\n\n"),
            AudioFacts(48000, 2, 2),
        )

    def test_the_bounds_themselves_are_readable(self) -> None:
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("0,1,1\n"), AudioFacts(1, 1, 1)
        )
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("0,768000,64\n"),
            AudioFacts(768000, 64, 1),
        )

    def test_an_unreadable_first_line_is_a_process_error(self) -> None:
        for out in [
            "1,x,2\n",
            "1,48000,x\n",
            "1,48.0,2\n",
            "1,-48000,2\n",
            "1,0,2\n",
            "1,768001,2\n",
            "1,48000,0\n",
            "1,48000,65\n",
            "-1,48000,2\n",
            "x,48000,2\n",
            "1.5,48000,2\n",
            "48000,2\n",
            "1,48000,2,1\n",
            "1,48000,2,\n",
            "1\n",
            "garbage\n1,48000,2\n",
        ]:
            with (
                self.subTest(out=out),
                self.assertRaisesRegex(ProcessError, "sample rate and channel"),
            ):
                cs_compare_audio.parse_audio_probe(out)

    def test_a_malformed_later_line_is_a_process_error(self) -> None:
        for later in ["48000,2", "2,48000,2,1", "-2,48000,2", "x,48000,2", "garbage"]:
            with (
                self.subTest(later=later),
                self.assertRaisesRegex(
                    ProcessError,
                    f"^ffprobe gave an unreadable audio stream: {later!r}$",
                ),
            ):
                cs_compare_audio.parse_audio_probe(f"1,48000,2\n{later}\n")

    def test_a_later_streams_facts_are_not_bounded(self) -> None:
        # Only the first stream is mapped, so a later one's facts are never used.
        self.assertEqual(
            cs_compare_audio.parse_audio_probe("1,48000,2\n2,0,0\n"),
            AudioFacts(48000, 2, 2),
        )

    @given(st.text(max_size=300))
    def test_fuzz_parse_audio_probe(self, text: str) -> None:
        # Any text gives None, in-bounds facts, or the documented ProcessError.
        try:
            facts = cs_compare_audio.parse_audio_probe(text)
        except ProcessError:
            return
        if facts is not None:
            self.assertTrue(1 <= facts.sample_rate <= 768000)
            self.assertTrue(1 <= facts.channels <= 64)
            self.assertGreaterEqual(facts.streams, 1)

    @given(
        st.integers(0, 99),
        st.integers(1, 768000),
        st.integers(1, 64),
        st.lists(st.integers(0, 99), max_size=5),
    )
    def test_a_written_first_line_is_read_back(
        self, index: int, rate: int, channels: int, more: list[int]
    ) -> None:
        out = f"\n{index},{rate},{channels}\n" + "".join(f"{i},8000,1\n" for i in more)
        self.assertEqual(
            cs_compare_audio.parse_audio_probe(out),
            AudioFacts(rate, channels, len({index, *more})),
        )


class ForcedDemuxerTests(unittest.TestCase):
    """Every read of the user's clip, probe and pass alike, is whitelisted, and MP4 by name.

    Unforced, ffmpeg sniffs the content, so an ffconcat script would be read as one and
    pull in files never named. Any other name than `.mp4`, such as a whole tape in another
    container, keeps ffmpeg's own reading, but only as a whitelisted demuxer, as the
    picture run does.
    """

    EX = AudioExcerpt(start=1.0, seconds=2.0, sample_rate=48000, channels=2)

    def _reads(self, clip: Path) -> list[list[str]]:
        """Every argv of the audio run that reads `clip`, the stream probe first."""
        variant, part = Variant("a", "afftdn"), Path("a.part.wav")
        return [
            cs_compare_audio.audio_probe_argv("ffprobe", clip),
            cs_compare_audio.original_audio_argv("ffmpeg", clip, self.EX, part),
            cs_compare_audio.audio_render_argv("ffmpeg", clip, self.EX, variant, part),
            cs_compare_audio.audio_timing_argv("ffmpeg", clip, self.EX, variant),
        ]

    def test_every_pass_seeks_on_the_input_side_to_the_millisecond(self) -> None:
        ex = AudioExcerpt(start=1.23456, seconds=0.5, sample_rate=48000, channels=2)
        seek = ["-ss", "1.235", "-t", "0.500", *WL, "-f", "mp4", "-i", "file:c.mp4"]
        variant, part = Variant("a", "afftdn"), Path("a.part.wav")
        for argv in (
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, ex, part),
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, ex, variant, part),
            cs_compare_audio.audio_timing_argv("ffmpeg", CLIP, ex, variant),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(argv[argv.index("-ss") :][: len(seek)], seek)

    def test_a_clip_named_mp4_in_any_case_is_read_as_mp4(self) -> None:
        for name in ("c.mp4", "C.MP4", "concat.Mp4"):
            for argv in self._reads(Path(name)):
                with self.subTest(argv=argv):
                    at = argv.index(f"file:{name}")
                    # ffmpeg takes its input after -i; ffprobe takes it bare.
                    opener = ["-i"] if argv[0] == "ffmpeg" else []
                    start = at - 4 - len(opener)
                    self.assertEqual(argv[start:at], [*WL, "-f", "mp4", *opener])

    def test_any_other_name_is_read_by_its_content_within_the_whitelist(self) -> None:
        for argv in self._reads(Path("tape.mkv")):
            with self.subTest(argv=argv):
                head = argv[: argv.index("file:tape.mkv")]
                self.assertNotIn("-f", head)
                self.assertEqual(head[head.index("-format_whitelist") :][:2], WL)

    def test_the_run_probes_the_clip_as_compare_does_by_default(self) -> None:
        sig = inspect.signature(cs_compare_audio_cli.compare_audio_clip)
        self.assertIs(sig.parameters["prober"].default, cs_compare_parts.probe_clip)


if __name__ == "__main__":
    unittest.main()
