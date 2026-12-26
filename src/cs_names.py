"""Text made safe to record or print: folder paths cut out, control characters escaped.

A failure reason is built from what a program said, and ffmpeg and ffprobe name the files
they were given in full, so a reason recorded in clean.json or compare.json would carry
the folders a clip sits in, the machine's own layout. `hide_folders` cuts them out,
leaving each file's name. A file name is the user's to choose and may hold any character
but `/` and NUL, a line break or a terminal's escape among them, so a name printed as it
is could forge a line of the command's own output; `printable` escapes every such
character. A stderr tail cut to its last characters can begin partway through a path,
which `drop_cut_start` and `drop_cut_path` keep out of a reason. str(OSError) shows a
file name as its repr, escaped, so `error_text` spells it as it is for hide_folders to
find. All are pure.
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
# Path separators recognized in tool output: POSIX `/` always, plus `os.sep` and its
# JSON-escaped `\\` form on Windows.
_SEPS = frozenset(("/", os.sep))
_SEP_ALTS = {"\\": (r"\\\\", r"\\", "/"), "/": ("/",)}[os.sep]
_SEP_RE = "(?:" + "|".join(_SEP_ALTS) + ")"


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
    text = re.sub(prefix + _SEP_RE, "", text)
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


def _quoted(name: object) -> str:
    """A file name of an OSError as str(OSError) puts it, but spelled as it is.

    A bytes name is decoded as the file system spells it (os.fsdecode), so it reads as
    its str would; any other name that is not a str (a descriptor) keeps its repr.
    """
    if isinstance(name, bytes):
        raw = name
        try:
            name = os.fsdecode(raw)
        except (
            UnicodeDecodeError
        ):  # pragma: no cover - Windows fsdecode is strict UTF-8
            name = raw.decode("utf-8", "surrogateescape")
    return f"'{name}'" if isinstance(name, str) else repr(name)


def error_text(exc: BaseException) -> str:
    """str(exc), but an OSError's file names spelled as they are, not as their repr.

    str(OSError) shows `[Errno N] strerror: 'f'`, or `... 'f' -> 'f2'` with two names,
    each name its repr: a no-break space, a zero-width space, a backslash, or a quote
    beside the other kind is escaped, so a folder in it no longer matches the folder
    hide_folders cuts. The same shape is kept, each name in plain quotes; a bytes name
    is decoded first, a name of any other type (a descriptor) keeps its repr, and any
    other error is str(exc).
    """
    if not isinstance(exc, OSError) or exc.filename is None:
        return str(exc)
    text = f"[Errno {exc.errno}] {exc.strerror}: {_quoted(exc.filename)}"
    if exc.filename2 is not None:
        text += f" -> {_quoted(exc.filename2)}"
    return text


def machine_folders() -> tuple[Path, ...]:
    """The temporary folder and the home folder (raw and resolved), which no record may name.

    Every scratch folder sits under the first, and the clips, the models and a program
    installed per user commonly sit under the second. Including `.resolve()` covers
    symlinked roots such as macOS `/var` -> `/private/var`.
    """
    seen: list[Path] = []
    for base in (Path(tempfile.gettempdir()), Path.home()):
        for candidate in (base, base.resolve()):
            if candidate not in seen:
                seen.append(candidate)
    return tuple(seen)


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
    named: list[str] = []
    for folder in folders:
        if (folder.is_absolute() or folder.root) and folder.name:
            raw = str(folder)
            named.append(raw)
            posix = folder.as_posix()
            if posix != raw:  # pragma: no cover - Windows spells paths with backslashes
                named.append(posix)
                named.append(raw.replace("\\", "\\\\"))
    return _spelled(tuple(named))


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
        if text.startswith(piece) and any(
            sep in piece + text[len(piece) :][:1] for sep in _SEPS
        ):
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
    return rest[1:] if rest[:1] in _SEPS else name + rest


def drop_cut_path(line: str) -> str:
    """`line` without its words up to and including the first holding a separator.

    For a line cut partway through a path no known folder matches: what is left of
    the path goes, with the words before it. A line with no separator is kept.
    """
    words = line.split()
    for index, word in enumerate(words):
        if any(sep in word for sep in _SEPS):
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
