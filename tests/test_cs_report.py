"""Tests for cs_report: thumbnail times, the HTML page, and writing both into a run folder."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
import cs_report  # noqa: E402 - import follows the sys.path bootstrap above
from _plan_fixtures import TempCase, sample_plan  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap
from cs_types import Boundary, Dropped, Rejected  # noqa: E402 - same bootstrap

# Elements HTML never closes, so the balance check below skips them.
_VOID = frozenset({"meta", "img", "br", "hr", "link", "input"})


class _BalanceParser(HTMLParser):
    """Records every start tag and fails on a close tag that does not match the open one."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.starts: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.starts.append((tag, dict(attrs)))
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            raise AssertionError(f"unbalanced </{tag}>")


def parse(page: str) -> _BalanceParser:
    """Parse `page`, asserting every element it opens is closed in order."""
    parser = _BalanceParser()
    parser.feed(page)
    parser.close()
    if parser.stack:
        raise AssertionError(f"unclosed {parser.stack}")
    return parser


def thumbs_for(plan: cs_report.Plan) -> dict[str, str]:
    """The relative thumbnail path render_html expects for every stem of `plan`."""
    return {stem: f"thumbs/{stem}.jpg" for stem, _ in cs_report.thumb_times(plan)}


class ThumbTimesTests(unittest.TestCase):
    def test_two_per_boundary_two_per_rejection_and_two_per_dropped_span(self) -> None:
        got = cs_report.thumb_times(sample_plan())
        self.assertEqual(
            got,
            [
                ("b01_before", 9.5),
                ("b01_after", 12.0),
                ("r01_before", 19.5),
                ("r01_after", 20.5),
                ("d01_start", 10.2),
                ("d01_end", 10.6),
            ],
        )

    def test_times_clamp_into_the_tape(self) -> None:
        plan = dataclasses.replace(
            sample_plan(),
            boundaries=(Boundary(0.2, 29.8, "gap", "medium", "edge"),),
            rejected=(Rejected(30.0, "end"),),
        )
        got = dict(cs_report.thumb_times(plan))
        self.assertEqual(got["b01_before"], 0.0)
        self.assertEqual(got["b01_after"], 30.0)
        self.assertEqual(got["r01_after"], 30.0)

    def test_a_dropped_span_at_the_tape_end_clamps_its_end_thumb(self) -> None:
        plan = dataclasses.replace(
            sample_plan(), dropped=(Dropped(29.5, 31.0, "short"),)
        )
        self.assertEqual(dict(cs_report.thumb_times(plan))["d01_end"], 30.0)


class FormatTests(unittest.TestCase):
    def test_clock_time_has_milliseconds(self) -> None:
        self.assertEqual(cs_report.clock(3725.5), "01:02:05.500")

    def test_clock_rounds_to_the_millisecond(self) -> None:
        self.assertEqual(cs_report.clock(59.9996), "00:01:00.000")


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = sample_plan()
        self.page = cs_report.render_html(self.plan, thumbs_for(self.plan))

    def test_parses_with_every_element_closed(self) -> None:
        parse(self.page)

    def test_one_row_per_clip_with_times_duration_trims_and_flags(self) -> None:
        rows = [a for t, a in parse(self.page).starts if a.get("class") == "clip"]
        self.assertEqual(len(rows), 2)
        for text in ("00:00:00.000", "00:00:10.000", "00:00:11.500", "00:00:30.000"):
            self.assertIn(text, self.page)
        self.assertIn("00:00:18.500", self.page)  # clip 2's duration
        self.assertIn("head 0.250 s, tail 0.500 s", self.page)
        self.assertIn("short", self.page)

    def test_boundary_section_has_kind_confidence_reason_and_thumbs(self) -> None:
        for text in ("gap", "high", "snow run"):
            self.assertIn(text, self.page)
        imgs = [a["src"] for t, a in parse(self.page).starts if t == "img"]
        self.assertIn("thumbs/b01_before.jpg", imgs)
        self.assertIn("thumbs/b01_after.jpg", imgs)

    def test_a_date_boundary_shows_its_kind(self) -> None:
        plan = dataclasses.replace(
            self.plan,
            boundaries=(Boundary(10.0, 11.5, "cut+date", "high", "day changed"),),
        )
        page = cs_report.render_html(plan, thumbs_for(plan))
        self.assertIn("kind cut+date, confidence high: day changed", page)

    def test_rejected_section_and_clock_caveat(self) -> None:
        self.assertIn("Rejected candidates", self.page)
        self.assertIn("clock continuous", self.page)
        self.assertIn("camera&#x27;s clock was set to, which may be wrong", self.page)

    def test_dropped_section_lists_each_span_with_thumbs_and_how_to_keep_it(
        self,
    ) -> None:
        self.assertIn("Dropped spans", self.page)
        self.assertIn("under --min-clip 1 s", self.page)
        self.assertIn("--min-clip 0", self.page)
        self.assertIn(
            "Set Min clip to 0 in Settings (Cut detection) or pass --min-clip 0 and run again to keep them.",
            self.page,
        )
        self.assertIn("start, 00:00:10.200", self.page)
        self.assertIn("end, 00:00:10.600", self.page)
        imgs = [a["src"] for t, a in parse(self.page).starts if t == "img"]
        self.assertIn("thumbs/d01_start.jpg", imgs)
        self.assertIn("thumbs/d01_end.jpg", imgs)

    def test_no_dropped_spans_says_none_and_omits_the_keep_hint(self) -> None:
        page = cs_report.render_html(dataclasses.replace(self.plan, dropped=()), {})
        self.assertIn("Dropped spans", page)
        self.assertNotIn("Set Min clip to 0", page)

    def test_no_external_url(self) -> None:
        self.assertNotIn("http", self.page)

    def test_light_and_dark_schemes_inline(self) -> None:
        self.assertIn("prefers-color-scheme: dark", self.page)
        self.assertIn("max-width: 100%", self.page)

    def test_plan_strings_are_escaped(self) -> None:
        plan = dataclasses.replace(
            self.plan,
            boundaries=(Boundary(10.0, 11.5, "gap", "high", "<script>x</script>"),),
        )
        page = cs_report.render_html(plan, {"b01_before": 'a"b.jpg'})
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn('src="a&quot;b.jpg"', page)

    def test_missing_thumb_is_named_not_linked(self) -> None:
        page = cs_report.render_html(self.plan, {})
        self.assertNotIn("<img", page)
        self.assertIn("no thumbnail", page)

    def test_clip_without_flags_or_stamp_shows_dashes(self) -> None:
        clip = dataclasses.replace(self.plan.clips[1], flags=())
        plan = dataclasses.replace(self.plan, clips=(clip,))
        page = cs_report.render_html(plan, {})
        self.assertIn("<td>-</td>", page)

    def test_captions_show_the_tape_time(self) -> None:
        self.assertIn("before, 00:00:09.500", self.page)
        self.assertIn("after, 00:00:12.000", self.page)
        self.assertIn("after, 00:00:20.500", self.page)

    def test_clock_caveat_shown_without_clips(self) -> None:
        plan = dataclasses.replace(self.plan, clips=())
        page = cs_report.render_html(plan, {})
        self.assertIn("which may be wrong", page)

    def test_empty_plan_says_none(self) -> None:
        plan = dataclasses.replace(self.plan, boundaries=(), rejected=(), clips=())
        page = cs_report.render_html(plan, {})
        parse(page)
        self.assertIn("None.", page)


class _Recorder:
    """A runner that records each argv and writes the JPEG ffmpeg would have written."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], float]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(argv), timeout))
        Path(argv[-1].removeprefix("file:")).write_bytes(b"jpeg")
        return subprocess.CompletedProcess(list(argv), 0, "", "")


class WriteReportTests(TempCase):
    def test_one_ffmpeg_call_per_thumb_then_the_page(self) -> None:
        plan, tape, rec = sample_plan(), self.dir / "tape.mp4", _Recorder()
        out = cs_report.write_report(self.dir, plan, tape, runner=rec)
        self.assertEqual(out, self.dir / "report.html")
        self.assertEqual(len(rec.calls), 6)
        argv, timeout = rec.calls[0]
        thumb = self.dir / "thumbs" / "b01_before.jpg"
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-ss", "9.500"]
            + ["-format_whitelist", cs_probe.FORMAT_WHITELIST, "-f", "mp4"]
            + ["-i", f"file:{tape}"]
            + ["-frames:v", "1", "-vf", "scale=240:-2", "-n", f"file:{thumb}"],
        )
        self.assertEqual(timeout, cs_report.THUMB_TIMEOUT_S)
        self.assertTrue(thumb.is_file())
        page = out.read_text(encoding="utf-8")
        self.assertIn('src="thumbs/b01_before.jpg"', page)
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()), ["report.html", "thumbs"]
        )

    def test_a_thumb_ffmpeg_did_not_write_is_a_missing_thumbnail(self) -> None:
        # Seeking past the last frame exits 0 with no file; the page must not link it.
        def _writes_nothing(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        out = cs_report.write_report(
            self.dir, sample_plan(), self.dir / "t.mp4", runner=_writes_nothing
        )
        page = out.read_text(encoding="utf-8")
        self.assertNotIn("<img", page)
        self.assertIn("no thumbnail (b01_before)", page)

    def test_existing_thumbs_folder_is_refused_before_ffmpeg(self) -> None:
        (self.dir / "thumbs").mkdir()
        rec = _Recorder()
        with self.assertRaisesRegex(UsageError, "thumbs"):
            cs_report.write_report(
                self.dir, sample_plan(), self.dir / "t.mp4", runner=rec
            )
        self.assertEqual(rec.calls, [])

    def test_existing_report_is_refused_and_kept(self) -> None:
        (self.dir / "report.html").write_text("mine", encoding="utf-8", newline="\n")
        rec = _Recorder()
        with self.assertRaisesRegex(UsageError, "report.html"):
            cs_report.write_report(
                self.dir, sample_plan(), self.dir / "t.mp4", runner=rec
            )
        self.assertEqual((self.dir / "report.html").read_text(encoding="utf-8"), "mine")
        self.assertEqual(rec.calls, [])
        self.assertFalse((self.dir / "thumbs").exists())

    def test_missing_run_dir_is_usage_error(self) -> None:
        rec = _Recorder()
        missing = self.dir / "nope"
        with self.assertRaisesRegex(UsageError, "nope"):
            cs_report.write_report(
                missing, sample_plan(), self.dir / "t.mp4", runner=rec
            )
        self.assertEqual(rec.calls, [])

    def test_thumbs_taken_after_the_check_is_still_refused(self) -> None:
        # A race backstop: another program claims thumbs/ between check and mkdir.
        with (
            mock.patch.object(Path, "mkdir", side_effect=FileExistsError),
            self.assertRaisesRegex(UsageError, "thumbs"),
        ):
            cs_report.write_report(
                self.dir, sample_plan(), self.dir / "t.mp4", runner=_Recorder()
            )

    def test_report_taken_after_the_check_is_still_refused(self) -> None:
        # A race backstop: another program claims report.html while thumbs are made.
        with (
            mock.patch.object(cs_report, "publish_bytes", side_effect=FileExistsError),
            self.assertRaisesRegex(UsageError, "report.html"),
        ):
            cs_report.write_report(
                self.dir, sample_plan(), self.dir / "t.mp4", runner=_Recorder()
            )

    def test_ffmpeg_failure_passes_through_unchanged(self) -> None:
        def _fail(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise ProcessError("ffmpeg exited 1: boom")

        with self.assertRaisesRegex(ProcessError, "^ffmpeg exited 1: boom$"):
            cs_report.write_report(
                self.dir, sample_plan(), self.dir / "t.mp4", runner=_fail
            )
        self.assertFalse((self.dir / "report.html").exists())

    def test_default_runner_looks_ffmpeg_up_on_path(self) -> None:
        rec = _Recorder()

        def _bounded(
            argv: list[str], timeout: float, *, memory_limit: int = 0
        ) -> subprocess.CompletedProcess[str]:
            del memory_limit
            return rec(argv, timeout)

        # The real run_thumb stays the default; only its process launch is replaced, so
        # no ffmpeg runs and the PATH lookup is the patched one.
        with (
            mock.patch.object(cs_proc, "require_tool", return_value="/x/ffmpeg") as req,
            mock.patch.object(cs_proc.bounded_run, "run_bounded", _bounded),
        ):
            cs_report.write_report(self.dir, sample_plan(), self.dir / "t.mp4")
        req.assert_called_once_with("ffmpeg")
        self.assertEqual(rec.calls[0][0][0], "/x/ffmpeg")


if __name__ == "__main__":
    unittest.main()
