"""Tests for `compare --audio` on the command line: its parse, its hand-off, its output.

camsplit.main runs with cs_compare_audio_cli.compare_audio_clip bound to
_compare_audio_case's fakes, so no real program runs.
"""

from __future__ import annotations

import argparse
import functools
import itertools
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_compare_audio_cli  # noqa: E402 - same bootstrap
import cs_compare_cli  # noqa: E402 - same bootstrap
from _compare_audio_case import (  # noqa: E402 - same bootstrap
    REAL_COMPARE_AUDIO_CLIP,
    TWO,
    AudioCase,
)
from _compare_case import FakeProber  # noqa: E402 - same bootstrap
from cs_compare_variants import AUDIO_RULES  # noqa: E402 - same bootstrap

TWO_JSON = json.dumps([{"name": v.name, "filter": v.filter} for v in TWO])


class AudioMainCase(AudioCase):
    """camsplit.main with compare_audio_clip bound to this case's fakes."""

    def setUp(self) -> None:
        super().setUp()
        bound = functools.partial(
            REAL_COMPARE_AUDIO_CLIP, runner=self.ffmpeg, prober=FakeProber(),
            clock=functools.partial(next, itertools.count(0.0, 0.5)),
        )  # fmt: skip
        self.enterContext(
            mock.patch.object(cs_compare_audio_cli, "compare_audio_clip", bound)
        )
        self.picture = self.enterContext(
            mock.patch.object(cs_compare_cli, "compare_clip")
        )

    def _main(self, *extra: str) -> tuple[int, str, str]:
        """Run `compare --audio` on the clip over 2 s from 1 s."""
        argv = ["compare", "--input", str(self.clip), "--audio", "--start", "1",
                "--seconds", "2", *extra]  # fmt: skip
        return _cli_case.run_main(argv)


class AudioMainTests(AudioMainCase):
    def test_all_passing_prints_each_variant_then_the_folder_and_exits_0(self) -> None:
        code, out, _ = self._main("--variants", TWO_JSON)
        self.assertEqual(
            (code, out.splitlines()),
            (0, ["OK hp (4.00x real time)", "OK hiss (4.00x real time)",
                 f"-> {self.folder}"]),
        )  # fmt: skip
        self.picture.assert_not_called()

    def test_a_failing_variant_prints_fail_and_exits_1(self) -> None:
        self.ffmpeg.fail_timing = {"highpass=f=80"}
        code, out, _ = self._main("--variants", TWO_JSON)
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines()[0],
            "FAIL hp: ffmpeg exited 1: No such filter 'highpass=f=80'",
        )

    def test_without_variants_every_audio_built_in_runs(self) -> None:
        code, out, _ = self._main()
        self.assertEqual(code, 0)
        names = [line.split()[1] for line in out.splitlines()[:-1]]
        self.assertEqual(names, [v.name for v in AUDIO_RULES.defaults])
        self.assertEqual(len(names), len(AUDIO_RULES.defaults))

    def test_an_audio_baseline_is_handed_to_the_run(self) -> None:
        code, _, _ = self._main("--variants", TWO_JSON, "--baseline", "highpass=f=50")
        self.assertEqual(code, 0)
        self.assertEqual(self._doc(self.folder)["baseline"], "highpass=f=50")

    def test_stills_under_audio_are_accepted_and_ignored(self) -> None:
        code, _, _ = self._main("--variants", TWO_JSON, "--stills", "5")
        self.assertEqual(code, 0)
        self.assertFalse((self.folder / "stills").exists())

    def test_a_picture_chain_under_audio_exits_2_before_anything_runs(self) -> None:
        picture = json.dumps([{"name": "soft", "filter": "hqdn3d=4"}])
        for extra in (("--variants", picture), ("--baseline", "hqdn3d=4")):
            with self.subTest(option=extra[0]):
                code, _, err = self._main(*extra)
                self.assertEqual(code, 2)
                self.assertIn("'hqdn3d' is not one compare allows", err)
        self.assertEqual(self.ffmpeg.calls, [])

    def test_an_audio_chain_without_audio_exits_2(self) -> None:
        code, _, err = _cli_case.run_main(
            ["compare", "--input", str(self.clip), "--variants", TWO_JSON]
        )
        self.assertEqual(code, 2)
        self.assertIn("'highpass' is not one compare allows", err)
        self.picture.assert_not_called()

    def test_a_clip_with_no_audio_stream_exits_2(self) -> None:
        self.ffmpeg.streams = ""
        code, out, err = self._main("--variants", TWO_JSON)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no audio stream", err)

    def test_an_original_longer_than_the_excerpt_exits_2_leaving_no_folder(
        self,
    ) -> None:
        self.ffmpeg.durations = {"original": "45.309667"}
        code, out, err = self._main("--variants", TWO_JSON)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("audio timestamps do not match its decoded length", err)
        self.assertFalse(self.folder.exists())

    def test_an_original_at_its_size_cap_exits_2_leaving_no_folder(self) -> None:
        # Its length reads as the excerpt's: only its size says ffmpeg cut it.
        self.ffmpeg.from_cap = {"original": 0}
        code, out, err = self._main("--variants", TWO_JSON)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("the original audio reached its size cap", err)
        self.assertFalse(self.folder.exists())


class AudioParserTests(unittest.TestCase):
    def _compare_parser(self) -> argparse.ArgumentParser:
        """The parser build_parser() gives `compare`."""
        parser = camsplit.build_parser()
        [commands] = [
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        ]
        sub = commands.choices["compare"]
        assert isinstance(sub, argparse.ArgumentParser)
        return sub

    def test_audio_is_a_flag_off_by_default(self) -> None:
        sub = self._compare_parser()
        self.assertFalse(sub.parse_args(["--input", "c.mp4"]).audio)
        self.assertTrue(sub.parse_args(["--input", "c.mp4", "--audio"]).audio)

    def test_every_options_help_starts_lowercase(self) -> None:
        for action in self._compare_parser()._actions:
            with self.subTest(option=action.dest):
                self.assertTrue(action.help, action.dest)
                assert action.help is not None
                self.assertTrue(action.help[0].islower(), action.help)

    def test_the_description_covers_audio(self) -> None:
        text = " ".join(self._compare_parser().format_help().split())
        self.assertIn(
            "With --audio it renders the clip's sound instead, an audio player per "
            "filter, so the audio filters can be chosen by ear.",
            text,
        )

    def test_the_help_says_stills_is_ignored_under_audio(self) -> None:
        text = " ".join(self._compare_parser().format_help().split())
        self.assertIn("an audio player per variant beside the original's", text)
        self.assertEqual(text.count("--stills is ignored under --audio"), 2)


if __name__ == "__main__":
    unittest.main()
