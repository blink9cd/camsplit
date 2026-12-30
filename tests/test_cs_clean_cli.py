"""Tests for cs_clean_cli: the `clean` command line, what it prints, and its exit codes.

The run itself is bound to _clean_case's fakes, so no real program runs.
"""

from __future__ import annotations

import argparse
import functools
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_clean  # noqa: E402 - same bootstrap
import cs_clean_cli  # noqa: E402 - same bootstrap
import cs_clean_run  # noqa: E402 - same bootstrap
from _clean_case import (  # noqa: E402 - same bootstrap
    FIRST,
    REAL_CLEAN_CLIPS,
    SECOND,
    CleanCase,
)
from cs_clean import CleanSettings  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap


class CleanCliCase(CleanCase):
    """camsplit.main with clean_clips bound to this case's fakes."""

    def setUp(self) -> None:
        super().setUp()
        bound = functools.partial(
            REAL_CLEAN_CLIPS, runner=self.ffmpeg, prober=self.prober
        )
        self.enterContext(mock.patch.object(cs_clean_run, "clean_clips", bound))

    def _main(self, *extra: str) -> tuple[int, str, str]:
        """Run `clean` on the case's clips folder with `extra` options."""
        return _cli_case.run_main(["clean", "--clips-dir", str(self.clips), *extra])


class CleanCliTests(CleanCliCase):
    def test_all_cleaned_prints_each_clip_then_the_folder_and_exits_0(self) -> None:
        code, out, _ = self._main()
        self.assertEqual(
            (code, out.splitlines()),
            (0, [f"OK {FIRST} (bwdif bff, from idet's counts)",
                 f"OK {SECOND} (not deinterlaced: idet read it progressive)",
                 f"-> {self.run_dir / 'clean'}"]),
        )  # fmt: skip

    def test_a_failing_clip_prints_fail_and_exits_1(self) -> None:
        self.ffmpeg.fail_encode = {SECOND}
        code, out, _ = self._main()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL {SECOND}: ffmpeg exited 1: Error while filtering", out)

    def test_each_skipped_entry_is_printed_with_its_reason(self) -> None:
        (self.clips / "notes.txt").write_bytes(b"x")
        code, out, _ = self._main()
        self.assertEqual(code, 0)
        self.assertIn("SKIP notes.txt: not a .mp4 clip", out.splitlines())

    def test_the_options_reach_the_run(self) -> None:
        code, _, _ = self._main(
            "--deinterlace", "on", "--band-lines", "0", "--chroma-shift", "2",
            "--denoise", "none", "--crf", "20", "--preset", "fast",
        )  # fmt: skip
        self.assertEqual(code, 0)
        encode = self._encodes()[1]
        self.assertEqual(
            encode[encode.index("-vf") + 1],
            # The second clip reads progressive, but its counts lean bottom first.
            "bwdif=mode=send_frame:parity=bff:deint=all,"
            "fps=30000/1001,chromashift=cbh=-2:crh=-2",
        )
        self.assertEqual(encode[encode.index("-crf") + 1], "20")
        self.assertEqual(encode[encode.index("-preset") + 1], "fast")

    def test_audio_filters_every_clip_by_default_and_with_flag(self) -> None:
        for extra in ((), ("--audio",)):
            with self.subTest(extra=extra):
                self.ffmpeg.calls.clear()
                code, _, _ = self._main(*extra)
                self.assertEqual(code, 0)
                for encode in self._encodes():
                    self.assertEqual(
                        encode[encode.index("-af") + 1], cs_clean.AUDIO_CHAIN
                    )
                    self.assertEqual(encode[encode.index("-c:a") + 1], "aac")

    def test_no_audio_copies_every_clip_without_filtering(self) -> None:
        code, _, _ = self._main("--no-audio")
        self.assertEqual(code, 0)
        for encode in self._encodes():
            self.assertNotIn("-af", encode)
            self.assertEqual(encode[encode.index("-c:a") + 1], "copy")

    def test_a_clip_changed_mid_run_exits_1(self) -> None:
        self.ffmpeg.on_encode = [self.first]
        code, _, err = self._main()
        self.assertEqual(code, 1)
        self.assertIn("input changed", err)

    def test_a_folder_with_no_clip_exits_2(self) -> None:
        for clip in (self.first, self.second):
            clip.unlink()
        code, out, err = self._main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("holds no .mp4 clip", err)

    def test_a_missing_ffmpeg_exits_2_before_anything_runs(self) -> None:
        self._remove_fake("ffmpeg")
        code, _, err = self._main()
        self.assertEqual(code, 2)
        self.assertIn("ffmpeg", err)
        self.assertEqual(self.ffmpeg.calls, [])

    def test_an_out_of_range_or_unlisted_option_is_a_usage_error(self) -> None:
        for flag, value in (("--band-lines", "65"), ("--chroma-shift", "-1"),
                            ("--chroma-shift", "4:crh=9"), ("--crf", "52"),
                            ("--denoise", "strong"), ("--deinterlace", "yes"),
                            ("--preset", "x")):  # fmt: skip
            with (
                self.subTest(flag=flag, value=value),
                mock.patch("sys.stderr"),
                self.assertRaises(SystemExit) as caught,
            ):
                camsplit.main(["clean", "--clips-dir", str(self.clips), flag, value])
            self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.ffmpeg.calls, [])


class PrintedNameTests(CleanCliCase):
    """A name holding a control character is printed escaped, so no line can be forged."""

    @unittest.skipIf(
        sys.platform == "win32", "Windows forbids control characters in file names"
    )
    def test_a_clip_name_cannot_forge_a_line(self) -> None:
        forged = "tape_clip03\nOK forged\x1b[2J.mp4"
        (self.clips / forged).write_bytes(b"clip")
        self.ffmpeg.fail_encode = {forged}
        code, out, _ = self._main()
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertFalse([line for line in lines if line.startswith("OK forged")])
        self.assertIn(
            "FAIL tape_clip03\\x0aOK forged\\x1b[2J.mp4: ffmpeg exited 1: "
            "Error while filtering",
            lines,
        )

    @unittest.skipIf(
        sys.platform == "win32", "Windows forbids control characters in file names"
    )
    def test_a_skipped_name_and_the_folder_are_escaped_too(self) -> None:
        (self.clips / "note\x85\rSKIP x.txt").write_bytes(b"x")
        clips = self.tmp.resolve() / "odd\x07dir" / "clips"
        clips.mkdir(parents=True)
        for clip in (self.first, self.second):
            clip.rename(clips / clip.name)
        for entry in self.clips.iterdir():
            entry.rename(clips / entry.name)
        code, out, _ = _cli_case.run_main(["clean", "--clips-dir", str(clips)])
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("SKIP note\\x85\\x0dSKIP x.txt: not a .mp4 clip", lines)
        self.assertEqual(lines[-1], f"-> {self.tmp.resolve()}/odd\\x07dir/clean")

    def test_a_reason_naming_the_clips_folder_prints_the_clip_name_only(self) -> None:
        real = self.prober.__call__

        def fail_with_path(path: Path) -> ProbeFacts:
            if path.name == FIRST:
                raise InputError(f"cannot read {path}: 'duration'")
            return real(path)

        self.enterContext(
            mock.patch.object(
                type(self.prober), "__call__", lambda _s, p: fail_with_path(p)
            )
        )
        _, out, _ = self._main()
        fail = [line for line in out.splitlines() if line.startswith("FAIL")]
        self.assertEqual(fail, [f"FAIL {FIRST}: cannot read {FIRST}: 'duration'"])


class ParserTests(unittest.TestCase):
    def _clean_parser(self) -> argparse.ArgumentParser:
        """The parser build_parser() gives `clean`."""
        parser = camsplit.build_parser()
        [commands] = [
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        ]
        sub = commands.choices["clean"]
        assert isinstance(sub, argparse.ArgumentParser)
        return sub

    def test_clean_has_its_options_and_their_defaults(self) -> None:
        args = self._clean_parser().parse_args(["--clips-dir", "c"])
        self.assertEqual(args.clips_dir, Path("c"))
        self.assertEqual(cs_clean_cli.settings_from(args), CleanSettings())

    def test_audio_defaults_on_and_no_audio_clears_it(self) -> None:
        parser = self._clean_parser()
        for extra, expected in (
            ([], True),
            (["--audio"], True),
            (["--no-audio"], False),
        ):
            with self.subTest(extra=extra):
                args = parser.parse_args(["--clips-dir", "c", *extra])
                self.assertIs(cs_clean_cli.settings_from(args).audio, expected)

    def test_the_help_names_the_audio_chain_and_its_bitrate(self) -> None:
        text = " ".join(self._clean_parser().format_help().split())
        self.assertIn(cs_clean.AUDIO_CHAIN, text)
        self.assertIn(f"AAC at {cs_clean.AUDIO_BITRATE}", text)
        self.assertIn("--no-audio", text)

    def test_the_help_names_the_prerequisites_and_every_default(self) -> None:
        text = self._clean_parser().format_help()
        self.assertIn("ffmpeg", text)
        for default in ("(default: auto)", "(default: 12)", "(default: 4)",
                        "(default: light)", "(default: 18)", "(default: medium)"):  # fmt: skip
            self.assertIn(default, text)


if __name__ == "__main__":
    unittest.main()
