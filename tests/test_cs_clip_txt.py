"""Tests for cs_clip_txt: the six-line text record written beside each categorized clip."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from datetime import date
from pathlib import Path, PurePosixPath

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_clip_txt  # noqa: E402 - import follows the sys.path bootstrap above
from cs_categorize_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    ClipSource,
    DateVote,
    Flag,
    Placement,
    Scene,
    TitleRead,
    Transcript,
)

LABELS = ("Clip:", "Camera date:", "Flags:", "Title text:", "Scene:", "Transcript:")
DAY = date(1997, 6, 14)
SOURCE = ClipSource(
    path=Path("clips") / "rec_clip07.mp4",
    tape_slug="rec",
    tape_name="rec.mp4",
    index=7,
    start=2472.3,
    end=2822.1,
    stamp_box=None,
)
VOTE = DateVote(
    day=DAY, hhmm="15:41", share=41 / 44, voters=44, winners=41, text="JUN 14 1997"
)
DATED = Placement(relpath=PurePosixPath("by_year/1997/x.mp4"), flags=())
TITLE = TitleRead(lines=("HAPPY BIRTHDAY",), status="read")
SPEECH = Transcript(text="blow out the candles", status="made")
SCENE = Scene("A child blows out candles on a cake.", "made", model="qwen2.5vl:3b")


def _undated(*flags: Flag) -> Placement:
    """A placement in the undated folder carrying `flags`."""
    return Placement(relpath=PurePosixPath("undated/rec_clip07.mp4"), flags=flags)


def _vote(day: date | None, share: float = 1.0, voters: int = 5) -> DateVote:
    """A vote for `day` with no time read and the given share of `voters`."""
    return DateVote(
        day=day,
        hhmm=None,
        share=share,
        voters=voters,
        winners=round(share * voters),
        text="",
    )


def _line(text: str, label: str) -> str:
    """The value of `label`'s line in a rendered record."""
    for line in text.splitlines():
        if line.startswith(label):
            return line[13:]
    raise AssertionError(f"no {label} line in {text!r}")


class ClockTests(unittest.TestCase):
    """clock spells seconds from the tape's start as HH:MM:SS.mmm."""

    def test_spells_hours_minutes_seconds_and_millis(self) -> None:
        self.assertEqual(cs_clip_txt.clock(2472.3), "00:41:12.300")

    def test_zero(self) -> None:
        self.assertEqual(cs_clip_txt.clock(0.0), "00:00:00.000")

    def test_rounds_to_the_millisecond_carrying_into_the_second(self) -> None:
        self.assertEqual(cs_clip_txt.clock(59.9996), "00:01:00.000")

    def test_hours_past_ten(self) -> None:
        self.assertEqual(cs_clip_txt.clock(3600 * 12 + 1.5), "12:00:01.500")

    def test_negative_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "negative"):
            cs_clip_txt.clock(-0.5)

    def test_not_finite_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "finite"):
            cs_clip_txt.clock(float("nan"))


class RenderLayoutTests(unittest.TestCase):
    """The whole record for a dated clip, exactly as the spec lays it out."""

    def test_the_spec_example(self) -> None:
        self.assertEqual(
            cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, SCENE),
            "Clip:        rec_clip07.mp4  (from rec.mp4 at 00:41:12.300 to 00:47:02.100)\n"
            "Camera date: 1997-06-14 15:41 (camera clock, 41 of 44 readings agree, 0.93;"
            " may be wrong)\n"
            "Flags:       none\n"
            "Title text:  [machine-read] HAPPY BIRTHDAY\n"
            "Scene:       [machine-generated, local Ollama qwen2.5vl:3b]"
            " A child blows out candles on a cake.\n"
            "Transcript:  [machine-generated, local Whisper] blow out the candles\n",
        )


class CameraDateTests(unittest.TestCase):
    """The Camera date line: dated, dated without a time, and each undated reason."""

    def _date(self, vote: DateVote, placement: Placement) -> str:
        text = cs_clip_txt.render(SOURCE, vote, placement, TITLE, SPEECH, SCENE)
        return _line(text, "Camera date:")

    def test_no_time_read_gives_the_day_alone(self) -> None:
        self.assertEqual(
            self._date(_vote(DAY, 0.8, 5), DATED),
            "1997-06-14 (camera clock, 4 of 5 readings agree, 0.80; may be wrong)",
        )

    def test_verified_override_with_and_without_time(self) -> None:
        with_time = DateVote(DAY, "15:41", 1.0, 1, 1, "override", override=True)
        self.assertEqual(
            self._date(with_time, DATED), "1997-06-14 15:41 (verified override)"
        )
        day_only = DateVote(DAY, None, 1.0, 1, 1, "override", override=True)
        self.assertEqual(self._date(day_only, DATED), "1997-06-14 (verified override)")

    def test_no_stamp(self) -> None:
        vote = DateVote(day=None, hhmm=None, share=0.0, voters=0, winners=0, text="")
        self.assertEqual(
            self._date(vote, _undated(Flag.NO_STAMP, Flag.LOW_CONFIDENCE)),
            "undated: no stamp read",
        )

    def test_low_confidence_shows_the_share_and_the_day_seen(self) -> None:
        self.assertEqual(
            self._date(_vote(DAY, 8 / 13, 13), _undated(Flag.LOW_CONFIDENCE)),
            "undated: 0.62 of 13 readings (camera clock showed 1997-06-14)",
        )

    def test_implausible(self) -> None:
        self.assertEqual(
            self._date(_vote(date(2041, 3, 2)), _undated(Flag.IMPLAUSIBLE)),
            "undated: implausible year 2041 (camera clock showed 2041-03-02)",
        )

    def test_reset_clock(self) -> None:
        self.assertEqual(
            self._date(_vote(date(1998, 1, 1)), _undated(Flag.RESET_CLOCK)),
            "undated: reset clock: January 1, 1998 (camera clock showed 1998-01-01)",
        )

    def test_out_of_order(self) -> None:
        self.assertEqual(
            self._date(_vote(DAY), _undated(Flag.OUT_OF_ORDER)),
            "undated: earlier than the clips on both sides (camera clock showed 1997-06-14)",
        )

    def test_the_first_flag_decides_the_reason(self) -> None:
        self.assertEqual(
            self._date(
                _vote(date(1998, 1, 1)), _undated(Flag.IMPLAUSIBLE, Flag.RESET_CLOCK)
            ),
            "undated: implausible year 1998 (camera clock showed 1998-01-01)",
        )

    def test_no_flag_without_a_day_is_a_caller_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "voted day"):
            self._date(_vote(None), DATED)

    def test_a_day_flag_without_a_day_is_a_caller_error(self) -> None:
        for flag in (Flag.IMPLAUSIBLE, Flag.RESET_CLOCK):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, "no day"):
                self._date(_vote(None), _undated(flag))


class FlagsLineTests(unittest.TestCase):
    """The Flags line lists every flag, or none."""

    def test_every_flag_comma_separated(self) -> None:
        text = cs_clip_txt.render(
            SOURCE,
            _vote(DAY, 0.5),
            _undated(Flag.LOW_CONFIDENCE, Flag.OUT_OF_ORDER),
            TITLE,
            SPEECH,
            SCENE,
        )
        self.assertEqual(_line(text, "Flags:"), "low-confidence, out-of-order")


class TitleLineTests(unittest.TestCase):
    """The Title text line for each read status."""

    def _title(self, title: TitleRead) -> str:
        return _line(
            cs_clip_txt.render(SOURCE, VOTE, DATED, title, SPEECH, SCENE), "Title text:"
        )

    def test_several_lines_are_joined(self) -> None:
        title = TitleRead(lines=("HAPPY", "BIRTHDAY\nSAM"), status="read")
        self.assertEqual(self._title(title), "[machine-read] HAPPY / BIRTHDAY SAM")

    def test_none_read(self) -> None:
        self.assertEqual(self._title(TitleRead(lines=(), status="none")), "none read")

    def test_failed(self) -> None:
        title = TitleRead(lines=(), status="failed", detail="tesseract\ntimed out")
        self.assertEqual(self._title(title), "not read (tesseract timed out)")


class ControlCharacterTests(unittest.TestCase):
    """Control and format characters are shown as escapes, never written raw."""

    RAW = "a\x1b[2Jb\x7fc\x9bd\u202ee"
    SHOWN = "a\\x1b[2Jb\\x7fc\\x9bd\\u202ee"

    def test_one_line_escapes_them_after_folding_whitespace(self) -> None:
        self.assertEqual(cs_clip_txt.one_line(f" {self.RAW}\n\t z "), f"{self.SHOWN} z")

    def test_an_astral_format_character_gets_a_long_escape(self) -> None:
        self.assertEqual(cs_clip_txt.one_line("x\U000e0001y"), "x\\U000e0001y")

    def test_a_lone_surrogate_is_escaped_so_the_record_encodes(self) -> None:
        # A tape name from plan.json may hold one (a JSON "\\ud800" escape); written raw,
        # it made the UTF-8 write of the record raise.
        self.assertEqual(cs_clip_txt.one_line("a\ud800b\udfffc"), "a\\ud800b\\udfffc")
        source = dataclasses.replace(SOURCE, tape_name="rec\udc80.mp4")
        text = cs_clip_txt.render(source, VOTE, DATED, TITLE, SPEECH, SCENE)
        self.assertIn("(from rec\\udc80.mp4 at", text)
        text.encode("utf-8")

    def test_a_title_line_and_a_failed_reads_reason_are_escaped(self) -> None:
        read = TitleRead(lines=(self.RAW,), status="read")
        failed = TitleRead(lines=(), status="failed", detail=self.RAW)
        speech = Transcript(text="", status="failed", detail=self.RAW)
        for title, label, want in (
            (read, "Title text:", f"[machine-read] {self.SHOWN}"),
            (failed, "Title text:", f"not read ({self.SHOWN})"),
            (TITLE, "Transcript:", f"not made ({self.SHOWN})"),
        ):
            with self.subTest(label=label, want=want):
                text = cs_clip_txt.render(SOURCE, VOTE, DATED, title, speech, SCENE)
                self.assertEqual(_line(text, label), want)


class UnknownFlagTests(unittest.TestCase):
    """A flag the reasons do not know is a caller error, never the reset-clock wording."""

    def test_an_unknown_flag_raises(self) -> None:
        unknown: Flag = "new-flag"  # type: ignore[assignment]
        with self.assertRaises(AssertionError):
            cs_clip_txt._reason(_vote(DAY), unknown)


class TranscriptLineTests(unittest.TestCase):
    """The Transcript line for each transcript status."""

    def _speech(self, transcript: Transcript) -> str:
        return _line(
            cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, transcript, SCENE),
            "Transcript:",
        )

    def test_made_folds_line_breaks(self) -> None:
        transcript = Transcript(text=" hello\nthere\r\n", status="made")
        self.assertEqual(
            self._speech(transcript), "[machine-generated, local Whisper] hello there"
        )

    def test_no_speech(self) -> None:
        self.assertEqual(
            self._speech(Transcript(text="", status="no-speech")),
            "[machine-generated, local Whisper] (no speech detected)",
        )

    def test_skipped_gives_its_reason(self) -> None:
        for detail in (
            "--no-transcript",
            "Whisper is not installed: whisper-cli was not found on PATH or standard "
            "install folders",
        ):
            with self.subTest(detail=detail):
                self.assertEqual(
                    self._speech(Transcript(text="", status="skipped", detail=detail)),
                    f"not made ({detail})",
                )

    def test_failed(self) -> None:
        self.assertEqual(
            self._speech(
                Transcript(text="", status="failed", detail="whisper-cli exit 3")
            ),
            "not made (whisper-cli exit 3)",
        )


# Any text at all, line and paragraph separators included, for the free-text fields.
#: Any text, lone surrogates included, which st.text() leaves out by default.
TEXT = st.text(st.characters(exclude_categories=()))
FLAGS = st.lists(st.sampled_from(list(Flag)), unique=True).map(
    lambda picked: tuple(flag for flag in Flag if flag in picked)
)


@st.composite
def _records(
    draw: st.DrawFn,
) -> tuple[ClipSource, DateVote, Placement, TitleRead, Transcript, Scene]:
    """A random, internally consistent set of render's six arguments."""
    start = draw(st.floats(0.0, 1e6, allow_nan=False))
    name = draw(
        TEXT.filter(lambda s: "/" not in s and "\x00" not in s and s not in ("", "."))
    )
    source = ClipSource(
        path=Path("clips") / name,
        tape_slug="rec",
        tape_name=draw(TEXT),
        index=1,
        start=start,
        end=start + draw(st.floats(0.0, 1e5, allow_nan=False)),
        stamp_box=None,
    )
    flags = draw(FLAGS)
    # A clip with no flag, or one flagged about its voted day, always has a voted day.
    needs_day = not flags or Flag.IMPLAUSIBLE in flags or Flag.RESET_CLOCK in flags
    day = draw(st.dates() if needs_day else st.none() | st.dates())
    voters = draw(st.integers(0, 500))
    winners = draw(st.integers(0, voters))
    vote = DateVote(
        day=day,
        hhmm=draw(st.none() | TEXT),
        share=winners / voters if voters else 0.0,
        voters=voters,
        winners=winners,
        text=draw(TEXT),
    )
    title = TitleRead(
        lines=tuple(draw(st.lists(TEXT, max_size=4))),
        status=draw(st.sampled_from(["read", "none", "failed"])),
        detail=draw(TEXT),
    )
    transcript = Transcript(
        text=draw(TEXT),
        status=draw(st.sampled_from(["made", "no-speech", "skipped", "failed"])),
        detail=draw(TEXT),
    )
    scene = Scene(
        text=draw(TEXT),
        status=draw(st.sampled_from(["made", "skipped", "failed"])),
        detail=draw(TEXT),
        model=draw(TEXT),
    )
    placement = Placement(PurePosixPath("x.mp4"), flags)
    return source, vote, placement, title, transcript, scene


class RenderPropertyTests(unittest.TestCase):
    """Whatever the inputs, the record is six labeled lines and nothing else."""

    @given(record=_records())
    def test_fuzz_render(
        self,
        record: tuple[ClipSource, DateVote, Placement, TitleRead, Transcript, Scene],
    ) -> None:
        text = cs_clip_txt.render(*record)
        self.assertTrue(text.endswith("\n"))
        self.assertFalse(text.endswith("\n\n"))
        lines = text[:-1].split("\n")
        self.assertEqual(len(lines), len(LABELS))
        self.assertEqual(text.splitlines(), lines)
        text.encode("utf-8")
        for line, label in zip(lines, LABELS, strict=True):
            self.assertEqual(line[:13], f"{label:<13}")


class RewriteHeaderTests(unittest.TestCase):
    """extract_description_lines and rewrite_header preserve lines 4-6 verbatim."""

    def test_extract_description_lines_returns_lines_4_to_6(self) -> None:
        prior = cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, SCENE)
        lines = prior.splitlines()
        self.assertEqual(
            cs_clip_txt.extract_description_lines(prior),
            (lines[3], lines[4], lines[5]),
        )

    def test_extract_description_lines_rejects_malformed_records(self) -> None:
        valid = cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, SCENE)
        bad_cases = [
            "",
            "ok\n",
            "\n".join(valid.splitlines()[:5]) + "\n",
            valid + "\n",
            valid.replace("Title text:", "Titles:    "),
            valid.replace("Scene:     ", "Caption:   "),
            valid.replace("Transcript:", "Speech:    "),
            valid.replace("Clip:      ", "File:      "),
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad[:30]):
                self.assertIsNone(cs_clip_txt.extract_description_lines(bad))

    def test_rewrite_header_updates_lines_1_to_3_and_preserves_4_to_6(self) -> None:
        prior = cs_clip_txt.render(
            SOURCE, _vote(None), _undated(Flag.NO_STAMP), TITLE, SPEECH, SCENE
        )
        rewritten = cs_clip_txt.rewrite_header(prior, SOURCE, VOTE, DATED)
        expected = cs_clip_txt.render(SOURCE, VOTE, DATED, TITLE, SPEECH, SCENE)
        self.assertEqual(rewritten, expected)

    def test_rewrite_header_returns_none_for_corrupt_prior(self) -> None:
        self.assertIsNone(cs_clip_txt.rewrite_header("corrupt\n", SOURCE, VOTE, DATED))


if __name__ == "__main__":
    unittest.main()
