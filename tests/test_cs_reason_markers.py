"""No failure reason holds a character of the folder layout, wherever the stderr was cut.

The marker-alphabet property: every folder component is drawn from one alphabet and
everything else (the clip and output names, ffmpeg's own words, the program) from a
disjoint one, so any folder character left in a reason is a leak, whatever shape of
folder made it. The folders mix in what each past leak needed: a component repeating
the path's own start, a `file:`-like piece, the characters ffmpeg logs as `?`, line
breaks a text-mode pipe translates, and bytes that are not UTF-8. Their stderr is
built as ffmpeg 9 and ffprobe 9 print it, passed through what the pipe does to it, and
cut to its last STDERR_TAIL_CHARS at and around every separator and at drawn offsets. The
named cases below are the leaks this property found; the live case runs the real
ffprobe, skipped without it.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_compare  # noqa: E402 - import follows the sys.path bootstrap above
import cs_names  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap
from hypothesis import given, settings  # noqa: E402 - same bootstrap
from hypothesis import strategies as st  # noqa: E402 - same bootstrap

TAIL = cs_proc.STDERR_TAIL_CHARS
#: The programs, clip and output names, and ffmpeg's words: upper case and digits only.
FFMPEG, FFPROBE = "/OPT/BIN/FFMPEG", "/OPT/BIN/FFPROBE"
CLIP, OUT = "CLIP01.MP4", "OUT02.MP4"
FILLER = "WQ "
#: What a folder component is made of. Lower case is the folder's alone, so ffmpeg's
#: own `file:` protocol, left behind, is caught too.
_LETTERS = "fileohmz"
_LOGGED_AS_QUESTION = "\x01\x07\x0e\x1b\x1f"
_SURROGATES = "\udc80\udce2\udc82\udce9"
# On Windows, ":" is illegal in folder names and "<char>:" is parsed by WindowsPath as a
# drive prefix, which drops the parent path and yields a relative drive-only path.
_COLON = "" if sys.platform == "win32" else ":"
FOLDER_CHARS = (
    _LETTERS + " ?" + _COLON + "\r\n\x0b\x7f\x85" + _LOGGED_AS_QUESTION + _SURROGATES
)
#: The folder characters a reason may not hold, with what the pipe turns them into.
#: Space and colon are ffmpeg's framing too, and textwrap folds line breaks to spaces.
MARKERS = (set(FOLDER_CHARS) - set(" :\r\n\x0b")) | {"/", "�"}
_FRAGMENTS = [
    item
    for item in ("file:", "file", "e:", ":", "?", " ", "\r", "\r\n", "\n", "\x01")
    if _COLON or ":" not in item
]
_COMPONENT = st.one_of(
    st.text(alphabet=FOLDER_CHARS, min_size=1, max_size=6),
    st.sampled_from(_FRAGMENTS),
)
#: How long a deep folder is: longer than the tail, so no tail holds it whole.
_DEEP_CHARS = TAIL + 100


def sanitized(text: str) -> str:
    """`text` as ffmpeg's logger prints it: C0 but backspace to carriage return as `?`."""
    return re.sub("[\x01-\x07\x0e-\x1f]", "?", text)


def decoded(text: str) -> str:
    """`text` written to a pipe as the file system's bytes and read back with replace."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def translated(text: str) -> str:
    """`text` read in text mode with universal newlines, as cs_proc.run reads stderr."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def piped(text: str, newlines: bool) -> str:
    """`text` as it reaches a reason: logged, decoded, and translated when `newlines`."""
    text = decoded(sanitized(text))
    return translated(text) if newlines else text


def probe_lines(clips: Path, _output: Path) -> tuple[str, str]:
    """ffprobe's one line for a clip that is not a video, split where filler goes."""
    return f"file:{clips}/{CLIP}: INVALID DATA FOUND ", "\n"


def open_lines(clips: Path, output: Path) -> tuple[str, str]:
    """ffmpeg's lines when it reads the clip but cannot open `output`."""
    head = (
        f"INPUT #0, MP4, FROM 'file:{clips}/{CLIP}':\n"
        "  DURATION: 00:00:12.00\n"
        f"[OUT#0 @ 0X1] ERROR OPENING OUTPUT file:{output}: PERMISSION DENIED\n"
        f"ERROR OPENING OUTPUT FILE file:{output}.\n"
        "ERROR OPENING OUTPUT FILES: DENIED "
    )
    return head, "\n"


def clean_case(run: Path, names: list[str]) -> tuple[tuple[Path, ...], Path, Path]:
    """Clean's folders (as cs_clean_run passes them), its clips folder and its output."""
    clips, clean = run / names[0], run / names[1]
    return (clips, clean, run), clips, clean / OUT


def compare_case(run: Path, names: list[str]) -> tuple[tuple[Path, ...], Path, Path]:
    """Compare's folders (as cs_compare_cli passes them), its clips folder and output."""
    clips, folder = run / names[0], run / names[1] / names[2]
    return (clips, Path(os.path.abspath(clips)), folder), clips, folder / OUT


def cut_offsets(head: str, drawn: list[int]) -> list[int]:
    """Where in `head` a kept tail starts: at and around every `/` and `:`, and `drawn`.

    Every past leak began its tail on a separator or beside one, so each of those is
    tried; the drawn offsets reach the rest.
    """
    edges = {i + step for i, c in enumerate(head) if c in "/:" for step in (-1, 0, 1)}
    picked = edges | {offset % (len(head) + 1) for offset in drawn}
    return sorted(offset for offset in picked if 0 <= offset <= len(head))


def messages(head: str, end: str, program: str, offsets: list[int]) -> list[str]:
    """`program`'s message for each cut of `head + filler + end` at one of `offsets`.

    The filler is sized so the kept tail starts at the offset in `head`, or as near
    as a head longer than the tail allows; one message keeps all of it.
    """
    found = {f"{program} exited 1: {head}{end}"}
    for start in offsets:
        filler = (FILLER * TAIL)[: max(0, TAIL - (len(head) - start) - len(end))]
        found.add(f"{program} exited 1: {(head + filler + end)[-TAIL:]}")
    return sorted(found)


def allowed_names(folders: tuple[Path, ...]) -> list[str]:
    """Each folder's own name, as named and as piped: a folder named alone becomes it."""
    names = {
        piped(folder.name, newlines) for folder in folders for newlines in (False, True)
    } | {folder.name for folder in folders}
    return sorted(names, key=len, reverse=True)


def markers_left(reason: str, program: str, folders: tuple[Path, ...]) -> set[str]:
    """The folder characters `reason` holds outside its program's prefix and the names."""
    body = reason.removeprefix(f"{Path(program).name} exited 1")
    for name in allowed_names(folders):
        body = body.replace(name, "")
    return set(body) & MARKERS


def folder_path(parts: list[str], repeat: int, echo: int) -> Path:
    """An absolute folder of `parts` repeated, ending in its own first `echo` parts.

    A `repeat` of 0 repeats them until the folder is longer than the kept tail.
    """
    anchor = Path.cwd().anchor
    once = len(str(Path(anchor, *parts)))
    times = repeat or -(-_DEEP_CHARS // once)
    return Path(anchor, *(parts * times), *parts[:echo])


CaseBuilder = Callable[[Path, list[str]], tuple[tuple[Path, ...], Path, Path]]
LineBuilder = Callable[[Path, Path], tuple[str, str]]


class MarkerAlphabetTests(unittest.TestCase):
    def _assert_no_markers(
        self,
        case: CaseBuilder,
        lines: LineBuilder,
        run: Path,
        names: list[str],
        drawn: list[int],
    ) -> None:
        """Every cut, through every pipe, of `lines` for `case` leaves no marker."""
        folders, clips, output = case(run, names)
        program = FFPROBE if lines is probe_lines else FFMPEG
        head, end = lines(clips, output)
        for newlines in (False, True):
            text = piped(head, newlines)
            for message in messages(text, end, program, cut_offsets(text, drawn)):
                reason = cs_compare.failure_reason(message, (FFMPEG, FFPROBE), folders)
                self.assertFalse(
                    markers_left(reason, program, folders),
                    f"{reason!r} from {message!r}",
                )

    @settings(max_examples=150)
    @given(
        parts=st.lists(_COMPONENT, min_size=1, max_size=3),
        names=st.lists(_COMPONENT, min_size=3, max_size=3),
        repeat=st.sampled_from([1, 2, 0]),
        echo=st.integers(0, 3),
        case=st.sampled_from([clean_case, compare_case]),
        lines=st.sampled_from([probe_lines, open_lines]),
        drawn=st.lists(st.integers(0, 10_000), max_size=8),
    )
    def test_no_folder_marker_survives_in_a_failure_reason(
        self,
        parts: list[str],
        names: list[str],
        repeat: int,
        echo: int,
        case: CaseBuilder,
        lines: LineBuilder,
        drawn: list[int],
    ) -> None:
        run = folder_path(parts, repeat, echo)
        self._assert_no_markers(case, lines, run, names, drawn)


def one_line_reason(folder: str, clip: str = "clip.mp4") -> str:
    """The reason for ffprobe's one line, its tail cut to start at `folder`."""
    line = f"{folder}/{clip}: Invalid data found when processing input"
    tail = (line + " " + "x" * TAIL)[:TAIL]
    message = f"/opt/ffprobe exited 1: {tail}"
    return cs_compare.failure_reason(message, ("/opt/ffprobe",), (Path(folder),))


class SelfSimilarFolderTests(unittest.TestCase):
    """A folder whose last components spell its own start, the cut on its first `/`."""

    def test_a_folder_ending_in_its_first_component(self) -> None:
        reason = one_line_reason("/hame/acctname/Videos/hame")
        self.assertTrue(
            reason.startswith("ffprobe exited 1: clip.mp4: Invalid data"), reason
        )

    def test_a_folder_ending_in_its_first_two_components(self) -> None:
        reason = one_line_reason("/Uzers/acct/bk/Uzers/acct")
        self.assertTrue(
            reason.startswith("ffprobe exited 1: clip.mp4: Invalid data"), reason
        )

    def test_a_folder_ending_in_part_of_its_first_component(self) -> None:
        reason = one_line_reason("/Uzers/acct/Movies/Uz")
        self.assertTrue(
            reason.startswith("ffprobe exited 1: clip.mp4: Invalid data"), reason
        )

    def test_a_cut_inside_the_file_protocol_takes_it_with_the_folder(self) -> None:
        # A folder ending in `file:`; the cut leaves `:` of the protocol before it.
        folder = "/area/file:"
        tail = f":{folder}/clip.mp4: Invalid data " + "x" * TAIL
        message = f"/opt/ffprobe exited 1: {tail[:TAIL]}"
        reason = cs_compare.failure_reason(message, ("/opt/ffprobe",), (Path(folder),))
        self.assertTrue(
            reason.startswith("ffprobe exited 1: clip.mp4: Invalid"), reason
        )


class PipedFolderTests(unittest.TestCase):
    """A folder as the pipe hands it on: line breaks translated, bad bytes replaced."""

    def test_a_carriage_return_read_as_a_line_break_is_cut(self) -> None:
        clips = Path("/area/Tape\r\nBox\rTwo/clips")
        message = (
            f"/opt/ffprobe exited 1: file:/area/Tape\nBox\nTwo/clips/{CLIP}: BAD\n"
        )
        reason = cs_compare.failure_reason(message, ("/opt/ffprobe",), (clips,))
        self.assertEqual(reason, f"ffprobe exited 1: {CLIP}: BAD")

    def test_a_carriage_return_logged_beside_a_question_mark_is_cut(self) -> None:
        clips = Path("/area/Tape\x07\rBox/clips")
        message = f"/opt/ffprobe exited 1: file:/area/Tape?\nBox/clips/{CLIP}: BAD\n"
        reason = cs_compare.failure_reason(message, ("/opt/ffprobe",), (clips,))
        self.assertEqual(reason, f"ffprobe exited 1: {CLIP}: BAD")

    def test_bytes_not_utf8_read_as_replacement_characters_are_cut(self) -> None:
        # `\xe2\x82` is one cut-short sequence, read back as one replacement character.
        clips = Path("/area/Tape\udce2\udc82Box\udce9/clips")
        message = f"/opt/ffprobe exited 1: file:/area/Tape�Box�/clips/{CLIP}: BAD"
        reason = cs_compare.failure_reason(message, ("/opt/ffprobe",), (clips,))
        self.assertEqual(reason, f"ffprobe exited 1: {CLIP}: BAD")


@unittest.skipUnless(shutil.which("ffprobe"), "needs ffprobe on PATH")
class LiveCarriageReturnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_a_carriage_return_folder_is_cut_from_real_output(self) -> None:
        clips = self.tmp / "Tape\rBox" / "clips"
        clips.mkdir(parents=True)
        (clips / CLIP).write_bytes(b"not a video")
        with self.assertRaises(ProcessError) as caught:
            cs_probe.probe(clips / CLIP)
        message = str(caught.exception)
        self.assertIn("Tape\nBox", message)  # the pipe's own spelling of the folder
        folders = (clips, clips.parent, clips.parent.parent)
        hidden = cs_names.hide_folders(message, folders)
        self.assertNotIn("Box", hidden)
        self.assertIn(f"\n{CLIP}: Invalid data found", hidden)
        reason = cs_compare.failure_reason(message, (), folders)
        self.assertNotIn("Box", reason)


if __name__ == "__main__":
    unittest.main()
