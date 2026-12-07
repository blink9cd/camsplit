"""Tests for cs_names: folders cut out of a reason, and control characters escaped."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic Hypothesis profile
import cs_names  # noqa: E402 - import follows the sys.path bootstrap above
from hypothesis import given  # noqa: E402 - same bootstrap
from hypothesis import strategies as st  # noqa: E402 - same bootstrap

RUN = Path(os.path.abspath("/area/work/tape/run-01"))
CLIPS = RUN / "clips"
CLEAN = RUN / "clean"
#: Every character a terminal may act on: C0, DEL, and C1.
CONTROLS = [chr(c) for c in (*range(0x20), *range(0x7F, 0xA0))]
#: Characters a name may hold that st.characters() never draws: surrogates, separators.
_ODD = st.sampled_from([*CONTROLS, "\udc80", "\ud800", "\u2028", "\u2029"])
_NAMES = st.lists(st.one_of(st.characters(), _ODD), max_size=60).map("".join)


class HideFoldersTests(unittest.TestCase):
    def test_a_path_under_a_folder_keeps_only_its_part_below_it(self) -> None:
        text = f"cannot read {CLIPS / 'tape_clip01.mp4'}: 'duration'"
        self.assertEqual(
            cs_names.hide_folders(text, [RUN, CLIPS, CLEAN]),
            "cannot read tape_clip01.mp4: 'duration'",
        )

    def test_the_file_protocol_form_goes_with_its_path(self) -> None:
        text = f"file:{CLEAN / 'tape_clip01.part.mp4'}: No space left on device"
        self.assertEqual(
            cs_names.hide_folders(text, [RUN, CLIPS, CLEAN]),
            "tape_clip01.part.mp4: No space left on device",
        )

    def test_a_folder_named_alone_becomes_its_name(self) -> None:
        text = f"{CLIPS} is not a folder; nor is file:{RUN}"
        self.assertEqual(
            cs_names.hide_folders(text, [RUN, CLIPS]),
            "clips is not a folder; nor is run-01",
        )

    def test_a_relative_folder_or_the_root_is_left_alone(self) -> None:
        text = "./c.mp4 and /c.mp4 and . alone"
        self.assertEqual(cs_names.hide_folders(text, [Path("."), Path("/")]), text)

    def test_a_folder_the_cut_puts_back_together_is_cut_again(self) -> None:
        # Cutting the folder out of the middle rebuilds it around the cut.
        work = Path(os.path.abspath("/area/work"))
        sep = os.sep
        text = f"{work.parent}{sep}{work}{sep}work{sep}x"
        hidden = cs_names.hide_folders(text, [work])
        self.assertNotIn(str(work), hidden)

    @given(st.text(max_size=40), st.text(max_size=40))
    def test_fuzz_hide_folders(self, before: str, after: str) -> None:
        # Whatever surrounds it, no folder's path is left in the text.
        folders = [RUN, CLIPS, CLEAN]
        text = f"{before}file:{CLIPS / 'x'}{after}{RUN}{before}"
        hidden = cs_names.hide_folders(text, folders)
        for folder in folders:
            self.assertNotIn(str(folder), hidden)


class CutTailTests(unittest.TestCase):
    def test_text_begun_partway_through_a_folder_loses_the_rest_of_it(self) -> None:
        text = f"{str(CLIPS)[7:]}{os.sep}x.mp4: bad"
        self.assertEqual(cs_names.drop_cut_start(text, [RUN, CLIPS]), "x.mp4: bad")

    def test_a_cut_through_a_folder_named_alone_leaves_its_name(self) -> None:
        text = f"{str(CLIPS)[7:]}: not a folder"
        self.assertEqual(cs_names.drop_cut_start(text, [CLIPS]), "clips: not a folder")

    def test_letters_that_only_end_a_folder_name_are_not_taken_for_it(self) -> None:
        for text in ["ps: bad", "nothing here", ""]:
            with self.subTest(text=text):
                self.assertEqual(cs_names.drop_cut_start(text, [CLIPS]), text)

    @given(st.integers(min_value=0, max_value=len(f"file:{CLIPS}/")))
    def test_any_cut_of_a_path_loses_all_of_its_folder(self, start: int) -> None:
        text = f"file:{CLIPS}/x.mp4: bad"[start:]
        # A cut on the separator itself holds nothing of the folder and is kept whole.
        expected = text if text.startswith("/x") else "x.mp4: bad"
        self.assertEqual(cs_names.drop_cut_start(text, [CLIPS]), expected)

    def test_a_cut_line_loses_its_words_through_the_first_path(self) -> None:
        line = "ab cd/ef gh: bad /x"
        self.assertEqual(cs_names.drop_cut_path(line), "gh: bad /x")

    def test_a_line_with_no_path_or_no_text_is_kept(self) -> None:
        for line in ["plain words", ""]:
            with self.subTest(line=line):
                self.assertEqual(cs_names.drop_cut_path(line), line)

    def test_a_blank_tail_has_no_problem_line(self) -> None:
        self.assertEqual(cs_names.problem_line(" \n\n", [RUN]), "")

    def test_a_whole_tail_keeps_its_first_line_and_its_folders_go(self) -> None:
        tail = f"[ctx @ 0x1] file:{CLIPS}/x.mp4: bad\nlater\n"
        self.assertEqual(cs_names.problem_line(tail, [CLIPS]), "x.mp4: bad")

    @given(st.text(max_size=40), st.integers(min_value=0, max_value=700))
    def test_fuzz_problem_line(self, words: str, pad: int) -> None:
        # Any tail, cut or not, gives one line holding no folder's path.
        tail = (f"{'p' * pad} file:{CLIPS}/x.mp4: {words}\n{words}{RUN}")[-600:]
        line = cs_names.problem_line(tail, [RUN, CLIPS])
        self.assertLessEqual(len(line.splitlines()), 1)
        self.assertNotIn(str(RUN), line)


class PrintableTests(unittest.TestCase):
    def test_a_line_break_in_a_name_cannot_forge_a_second_line(self) -> None:
        shown = cs_names.printable("tape\nOK forged.mp4")
        self.assertEqual(shown, "tape\\x0aOK forged.mp4")
        self.assertEqual(len(shown.splitlines()), 1)

    def test_every_control_character_is_escaped(self) -> None:
        for char in CONTROLS:
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(cs_names.printable(char), f"\\x{ord(char):02x}")

    def test_a_lone_surrogate_is_escaped_so_printing_cannot_fail(self) -> None:
        self.assertEqual(cs_names.printable("a\udc80b"), "a\\udc80b")

    def test_a_unicode_line_separator_is_escaped_too(self) -> None:
        self.assertEqual(cs_names.printable("a\u2028b\u2029"), "a\\u2028b\\u2029")

    def test_ordinary_text_is_unchanged(self) -> None:
        text = "Tape One, été ✓ \\x41"
        self.assertEqual(cs_names.printable(text), text)

    @given(_NAMES)
    def test_fuzz_printable(self, text: str) -> None:
        # No control character or surrogate survives, and the text is one line.
        shown = cs_names.printable(text)
        self.assertFalse(set(shown) & set(CONTROLS))
        self.assertFalse([c for c in shown if 0xD800 <= ord(c) <= 0xDFFF])
        self.assertLessEqual(len(shown.splitlines()), 1)
        shown.encode("utf-8")


class ErrorTextTests(unittest.TestCase):
    """An OSError's text with its file names as they are, so hide_folders can find them.

    str(OSError) shows each file name as its repr, which escapes a no-break space, a
    zero-width space, a backslash, and a quote when the name holds both kinds.
    """

    def test_each_odd_file_name_is_spelled_as_it_is(self) -> None:
        for name in ("a\u00a0b", "a\u200bb", "a\\b", "a'b\"c"):
            with self.subTest(name=name):
                exc = OSError(5, "Input/output error", f"/area/{name}/f.mp4")
                self.assertNotIn(f"/area/{name}/", str(exc))
                self.assertEqual(
                    cs_names.error_text(exc),
                    f"[Errno 5] Input/output error: '/area/{name}/f.mp4'",
                )

    def test_both_file_names_are_spelled_as_they_are(self) -> None:
        exc = OSError(18, "Cross-device link", "/a\\b/c.mp4", None, "/d\u00a0e/f.mp4")
        self.assertEqual(
            cs_names.error_text(exc),
            "[Errno 18] Cross-device link: '/a\\b/c.mp4' -> '/d\u00a0e/f.mp4'",
        )

    def test_a_bytes_name_is_decoded_as_the_file_system_spells_it(self) -> None:
        exc = OSError(2, "No such file or directory", b"/area/caf\xc3\xa9.mp4")
        self.assertEqual(
            cs_names.error_text(exc),
            "[Errno 2] No such file or directory: '/area/caf\u00e9.mp4'",
        )
        odd = b"/a/\xff.mp4"
        both = OSError(18, "Cross-device link", odd, None, b"/c/d.mp4")
        expected_odd = odd.decode("utf-8", "surrogateescape")
        self.assertEqual(
            cs_names.error_text(both),
            f"[Errno 18] Cross-device link: '{expected_odd}' -> '/c/d.mp4'",
        )

    def test_an_ordinary_name_reads_as_str_of_the_error(self) -> None:
        errors: list[BaseException] = [
            OSError(2, "No such file or directory", "/area/clip.mp4"),
            OSError(9, "Bad file descriptor", 3),
            OSError(5, "Input/output error"),
            OSError("no errno at all"),
            ValueError("not an OSError"),
        ]
        if sys.platform != "win32":
            # On Windows, passing None as the 4th arg (winerror) makes str(exc) render
            # `[WinError None]`, whereas error_text consistently uses `[Errno N]`.
            errors.append(
                OSError(18, "Cross-device link", "/a/b.mp4", None, "/c/d.mp4")
            )
        for exc in errors:
            with self.subTest(exc=exc):
                self.assertEqual(cs_names.error_text(exc), str(exc))


if __name__ == "__main__":
    unittest.main()
