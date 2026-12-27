"""Tests for cs_probe: the facts ffprobe reports, and every way its output can be bad."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import InputError, MissingToolError  # noqa: E402 - same bootstrap

SAMPLE = """{"streams": [
 {"codec_type": "video", "width": 720, "height": 480, "r_frame_rate": "30000/1001"},
 {"codec_type": "audio"}], "format": {"duration": "3600.396433"}}"""


def fake_runner(stdout: str) -> cs_proc.Runner:
    """A runner that ignores argv and answers with `stdout`, as a successful ffprobe."""

    def _run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 0, stdout, "")

    return _run


class ProbeTests(unittest.TestCase):
    def test_reads_duration_fps_size_audio(self) -> None:
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(SAMPLE))
        self.assertAlmostEqual(facts.duration, 3600.396433)
        self.assertAlmostEqual(facts.fps, 29.97, places=2)
        self.assertEqual((facts.width, facts.height, facts.has_audio), (720, 480, True))

    def test_no_video_stream_is_input_error(self) -> None:
        bad = '{"streams": [{"codec_type": "audio"}], "format": {"duration": "1"}}'
        with self.assertRaisesRegex(InputError, "no video stream"):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner(bad))

    def test_unparseable_output_is_input_error(self) -> None:
        with self.assertRaises(InputError):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner("not json"))

    def test_zero_denominator_rate_is_input_error(self) -> None:
        bad = SAMPLE.replace("30000/1001", "0/0")
        with self.assertRaisesRegex(InputError, "frame rate"):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner(bad))


class ProbeEdgeTests(unittest.TestCase):
    def test_reads_each_audio_streams_duration(self) -> None:
        doc = json.loads(SAMPLE)
        doc["streams"][1]["duration"] = "3600.25"
        doc["streams"].append({"codec_type": "audio", "duration": "3599.5"})
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(json.dumps(doc)))
        self.assertEqual(facts.audio_durations, (3600.25, 3599.5))

    def test_missing_or_non_numeric_audio_stream_duration_is_none(self) -> None:
        doc = json.loads(SAMPLE)
        doc["streams"].extend(
            [
                {"codec_type": "audio", "duration": "N/A"},
                {"codec_type": "audio", "duration": "nan"},
                {"codec_type": "audio", "duration": "inf"},
            ]
        )
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(json.dumps(doc)))
        self.assertTrue(facts.has_audio)
        self.assertEqual(facts.audio_durations, (None, None, None, None))

    def test_no_audio_stream_reports_no_audio(self) -> None:
        silent = SAMPLE.replace('{"codec_type": "audio"}', '{"codec_type": "data"}')
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(silent))
        self.assertFalse(facts.has_audio)
        self.assertEqual(facts.audio_durations, ())

    def test_first_video_stream_wins(self) -> None:
        doc = json.loads(SAMPLE)
        second = {"codec_type": "video", "width": 1, "height": 1, "r_frame_rate": "1/1"}
        doc["streams"].append(second)
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(json.dumps(doc)))
        self.assertEqual((facts.width, facts.height), (720, 480))

    def test_missing_duration_is_input_error_naming_the_path(self) -> None:
        bad = SAMPLE.replace('"duration": "3600.396433"', '"size": "1"')
        with self.assertRaisesRegex(InputError, "cannot read x.mp4"):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner(bad))

    def test_a_demuxer_is_forced_when_asked_or_named_mp4(self) -> None:
        seen: list[list[str]] = []

        def _run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            seen.append(list(argv))
            return subprocess.CompletedProcess(list(argv), 0, SAMPLE, "")

        cs_probe.probe(Path("x.mkv"), runner=_run)
        cs_probe.probe(Path("x.mkv"), runner=_run, demuxer="mp4")
        cs_probe.probe(Path("x.MP4"), runner=_run)
        self.assertNotIn("-f", seen[0])
        self.assertEqual(seen[1][-3:], ["-f", "mp4", "file:x.mkv"])
        self.assertEqual(seen[2][-3:], ["-f", "mp4", "file:x.MP4"])
        for argv in seen:
            at = argv.index("-format_whitelist")
            self.assertEqual(argv[at + 1], cs_probe.FORMAT_WHITELIST)

    def test_a_clip_named_mp4_is_read_as_mp4_whatever_its_case(self) -> None:
        self.assertEqual(cs_probe.CLIP_DEMUXER, "mp4")
        for name in ("c.mp4", "C.MP4", "concat.Mp4"):
            self.assertEqual(cs_probe.demuxer_for(Path(name)), "mp4", name)

    def test_any_other_name_is_read_as_its_content(self) -> None:
        for name in ("tape.mkv", "tape.avi", "tape", "mp4"):
            self.assertIsNone(cs_probe.demuxer_for(Path(name)), name)

    def test_null_streams_is_input_error(self) -> None:
        bad = '{"streams": null, "format": {"duration": "1"}}'
        with self.assertRaisesRegex(InputError, "cannot read"):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner(bad))

    def test_rate_without_slash_is_input_error(self) -> None:
        bad = SAMPLE.replace("30000/1001", "30")
        with self.assertRaisesRegex(InputError, "cannot read"):
            cs_probe.probe(Path("x.mp4"), runner=fake_runner(bad))

    def test_runner_gets_the_documented_argv_and_timeout(self) -> None:
        seen: list[tuple[list[str], float]] = []

        def _run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            seen.append((list(argv), timeout))
            return subprocess.CompletedProcess(list(argv), 0, SAMPLE, "")

        cs_probe.probe(Path("tape.mp4"), runner=_run)
        argv, timeout = seen[0]
        self.assertEqual(
            argv[1:],
            [
                "-v",
                "error",
                "-show_entries",
                cs_probe._SHOW_ENTRIES,
                "-of",
                "json",
                "-format_whitelist",
                cs_probe.FORMAT_WHITELIST,
                "-f",
                "mp4",
                "file:tape.mp4",
            ],
        )
        self.assertEqual(timeout, cs_probe.PROBE_TIMEOUT_S)

    def test_rotated_video_swaps_display_dimensions(self) -> None:
        for extra in (
            {"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]},
            {"side_data_list": [{"rotation": 270}]},
            {"tags": {"rotate": "90"}},
        ):
            doc = json.loads(SAMPLE)
            doc["streams"][0].update(extra)
            facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(json.dumps(doc)))
            self.assertEqual((facts.width, facts.height), (480, 720), extra)

        # 0, 180, and non-numeric rotation values do not swap dimensions
        for no_swap in (
            {"side_data_list": [{"rotation": 180}]},
            {"side_data_list": [{"rotation": "bad"}]},
            {"tags": {"rotate": "bad"}},
        ):
            doc_no = json.loads(SAMPLE)
            doc_no["streams"][0].update(no_swap)
            facts_no = cs_probe.probe(
                Path("x.mp4"), runner=fake_runner(json.dumps(doc_no))
            )
            self.assertEqual((facts_no.width, facts_no.height), (720, 480), no_swap)

    def test_skips_attached_pic_cover_art_stream(self) -> None:
        doc = {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 500,
                    "height": 500,
                    "r_frame_rate": "90000/1",
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "video",
                    "width": 720,
                    "height": 480,
                    "r_frame_rate": "30000/1001",
                    "disposition": {"attached_pic": 0},
                },
            ],
            "format": {"duration": "10.0"},
        }
        facts = cs_probe.probe(Path("x.mp4"), runner=fake_runner(json.dumps(doc)))
        self.assertEqual((facts.width, facts.height), (720, 480))


class DefaultRunnerTests(unittest.TestCase):
    def test_default_runner_resolves_ffprobe_on_path(self) -> None:
        # A fake ffprobe on a PATH holding nothing else, so the host's real one never runs.
        body = f"import sys\nsys.stdout.write({SAMPLE!r})\n"
        with tempfile.TemporaryDirectory() as tmp:
            _fakes.write_fake_tool(Path(tmp), "ffprobe", body)
            with mock.patch.dict(os.environ, {"PATH": tmp}):
                facts = cs_probe.probe(Path("x.mp4"))
        self.assertEqual((facts.width, facts.height), (720, 480))

    def test_default_runner_without_ffprobe_is_missing_tool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PATH": tmp}),
                mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()),
            ):
                with self.assertRaisesRegex(MissingToolError, "ffprobe"):
                    cs_probe.probe(Path("x.mp4"))


if __name__ == "__main__":
    unittest.main()
