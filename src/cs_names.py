"""Text made safe to record or print: folder paths cut out, control characters escaped.

A failure reason is built from what a program said, and ffmpeg and ffprobe name the files
they were given in full, so a reason recorded in clean.json or compare.json would carry
the folders a clip sits in, the machine's own layout. `hide_folders` cuts them out,
leaving each file's name. A file name is the user's to choose and may hold any character
but `/` and NUL, a line break or a terminal's escape among them, so a name printed as it
is could forge a line of the command's own output; `printable` escapes every such
character. A stderr tail cut to its last characters can begin partway through a path,
which `drop_cut_start` and `drop_cut_path` keep out of a reason. All are pure.
"""

from __future__ import annotations

import functools
import os
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path

from cs_proc import FILE_PROTOCOL, STDERR_TAIL_CHARS

# What a terminal or a line reader may act on: C0, DEL and C1, the two Unicode line
# separators, and the lone surrogates a name undecodable as UTF-8 is read into, which
# would make printing it fail.
_UNPRINTABLE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")

# What ffmpeg's logger prints as `?` (libavutil's sanitize, measured on ffprobe 9): C0
# but backspace to carriage return. DEL and C1 reach stderr as they are.
_LOGGED_AS_QUESTION = re.compile("[\x01-\x07\x0e-\x1f]")
# What cs_proc.run's text-mode pipe reads a carriage return as (universal newlines).
_CARRIAGE_RETURN = re.compile("\r\n?")
# A run of bytes a name undecodable as UTF-8 holds, each read in as a lone surrogate.
_ESCAPED_BYTES = re.compile("[\udc80-\udcff]+")
_SURROGATE = re.compile("[\ud800-\udfff]")
# How many folder sets' spellings are kept: a run reasons about one or two at a time.
_SPELLINGS_KEPT = 16
# The `[name @ 0x...] ` context prefixes ffmpeg puts before a log line, one or more.
_LOG_CONTEXT = re.compile(r"(?:\[[^\]]*\]\s*)+")


def _escape(found: re.Match[str]) -> str:
    r"""One unprintable character as a `\xNN` or `\uNNNN` escape."""
    code = ord(found.group())
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


# fuzz-target
def printable(text: str) -> str:
    """`text` with every control character, line separator, and surrogate escaped."""
    return _UNPRINTABLE.sub(_escape, text)


def _cut(text: str, folder: str) -> str:
    """`text` with paths under `folder` cut to the part below it, and `folder` to its name.

    The `file:` form ffmpeg is handed each path in goes with it.
    """
    prefix = f"(?:{re.escape(FILE_PROTOCOL)})?{re.escape(folder)}"
    text = re.sub(prefix + re.escape(os.sep), "", text)
    return re.sub(prefix, lambda _m: Path(folder).name, text)


# fuzz-target
def hide_folders(text: str, folders: Sequence[Path]) -> str:
    """`text` with no absolute path of `folders` left in it; each file keeps its name.

    Each folder is matched as named and as ffmpeg logs it, with `?` for the control
    characters its logger replaces. A relative folder, or the root, names nothing of
    the machine and is left alone. Each cut shortens the text, and a cut can leave
    text that spells a folder again, so the cuts repeat until none is left.
    """
    hidden = sorted(_spellings(folders), key=len, reverse=True)
    while any(folder in text for folder in hidden):
        for folder in hidden:
            text = _cut(text, folder)
    return text


def machine_folders() -> tuple[Path, Path]:
    """The temporary folder and the home folder, which no shipped record may name.

    Every scratch folder sits under the first, and the clips, the models and a program
    installed per user commonly sit under the second.
    """
    return Path(tempfile.gettempdir()), Path.home()


def hide_machine(text: str, folders: Sequence[Path] = ()) -> str:
    """`text` with no path of `folders` or of machine_folders() left in it."""
    return hide_folders(text, (*folders, *machine_folders()))


def _as_replaced(name: str) -> str:
    """`name` as its bytes read back with errors="replace", as cs_proc reads stderr.

    A run of bytes that is not UTF-8 reads back as U+FFFD, one per bad sequence, so
    each run is decoded as the pipe decodes it; any other surrogate is one U+FFFD.
    """
    name = _ESCAPED_BYTES.sub(
        lambda run: bytes(ord(c) - 0xDC00 for c in run.group()).decode(
            "utf-8", "replace"
        ),
        name,
    )
    return _SURROGATE.sub("\ufffd", name)


# What stands between a folder's name and the text a reason is built from: ffmpeg's
# logger, the decoding with errors="replace", and the text-mode pipe's newlines (which
# Watched.check, decoding bytes itself, does not apply, so every subset is a spelling).
_PIPE_CHANGES = (
    lambda name: _LOGGED_AS_QUESTION.sub("?", name),
    _as_replaced,
    lambda name: _CARRIAGE_RETURN.sub("\n", name),
)


def _spellings(folders: Sequence[Path]) -> frozenset[str]:
    """Each absolute folder but the root, as named and as each pipe may print it."""
    return _spelled(tuple(str(f) for f in folders if f.is_absolute() and f.name))


@functools.lru_cache(maxsize=_SPELLINGS_KEPT)
def _spelled(named: tuple[str, ...]) -> frozenset[str]:
    """Every spelling of the `named` folders; kept, as one reason spells them thrice."""
    spelled = set(named)
    for change in _PIPE_CHANGES:
        spelled |= {change(name) for name in spelled}
    return frozenset(spelled)


def _cut_piece(text: str, folder: str) -> int:
    """The length of the longest end of `folder`, or its `file:` form, `text` begins with.

    The whole of either counts. Only an end holding a separator, or followed by one,
    does: a few letters that merely happen to end the folder's name are not its path.
    """
    whole = FILE_PROTOCOL + folder
    # Only an end starting with the text's first character can be its start.
    start = whole.find(text[:1]) if text else -1
    while start >= 0:
        piece = whole[start:]
        if text.startswith(piece) and os.sep in piece + text[len(piece) :][:1]:
            return len(piece)
        start = whole.find(text[0], start + 1)
    return 0


def drop_cut_start(text: str, folders: Sequence[Path]) -> str:
    """`text`, which a cut may have started partway through a folder's path, without it.

    The longest end of a folder `text` begins with is dropped as hide_folders drops a
    whole one: with the separator after it, or else for the folder's name. Nothing is
    put back for hide_folders to find, since a folder whose last components spell its
    own start would be found in the copy put back, not the real path.
    """
    longest, name = 0, ""
    for folder in _spellings(folders):
        length = _cut_piece(text, folder)
        if length > longest:
            longest, name = length, Path(folder).name
    rest = text[longest:]
    if not longest:
        return text
    return rest[len(os.sep) :] if rest.startswith(os.sep) else name + rest


def drop_cut_path(line: str) -> str:
    """`line` without its words up to and including the first holding a separator.

    For a line cut partway through a path no known folder matches: what is left of
    the path goes, with the words before it. A line with no separator is kept.
    """
    words = line.split()
    for index, word in enumerate(words):
        if os.sep in word:
            return " ".join(words[index + 1 :])
    return line


# fuzz-target
def problem_line(tail: str, folders: Sequence[Path]) -> str:
    """The first whole line of a stderr `tail`, no folder in it nor `[context]` prefix.

    A tail as long as cs_proc keeps was cut, so it may begin partway through a path;
    its length is read before folders are cut out, which shortens it. Its first line
    is then skipped when another follows. Otherwise the rest of a folder a cut began
    inside is dropped, and any other path the line begins inside is dropped with the
    words before it. "" when the tail is blank.
    """
    cut = len(tail) >= STDERR_TAIL_CHARS
    rest = drop_cut_start(tail, folders) if cut else tail
    lines = [line for line in hide_folders(rest, folders).splitlines() if line.strip()]
    if cut and len(lines) > 1:
        lines = lines[1:]
    elif cut and lines and rest == tail:
        lines = [drop_cut_path(lines[0])]
    return _LOG_CONTEXT.sub("", lines[0], count=1).strip() if lines else ""
