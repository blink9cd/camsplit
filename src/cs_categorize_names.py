"""Human-readable clip filenames and separate `notes/` sidecar layout for `categorize`.

Pure helpers used when `--clean-names` or `--separate-notes` is enabled: `condense_scene`
shortens a caption or title line into a filesystem-safe summary, `compact_tape_tag`
shortens vendor batch slugs while keeping generic tape names readable, `pick_summary`
selects the best available description (`Scene` -> `Title text` -> empty), `clean_placement`
builds the dated or undated relative path, and `sidecar_path` resolves the `.txt` location.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Final

from cs_categorize_place import TXT_SUFFIX
from cs_categorize_types import ClipSource, DateVote, Flag, Placement, Scene, TitleRead
from cs_vote import BY_YEAR, UNDATED, undated_subdir

#: Subfolder holding mirrored `.txt` sidecars when `--separate-notes` is enabled.
NOTES_DIR: Final = "notes"
#: Maximum character and word budget for the condensed summary inside a filename.
MAX_TITLE_CHARS: Final = 72
MAX_TITLE_WORDS: Final = 12
#: Maximum character length for a generic (non-vendor) compact tape tag.
MAX_TAG_CHARS: Final = 24
#: Minimum length kept after stripping a leading boilerplate phrase.
_MIN_CORE_CHARS: Final = 8
#: Minimum words kept when splitting a long title on an internal separator.
_MIN_HEAD_WORDS: Final = 3
#: Minimum words kept while trimming to the character budget.
_MIN_BUDGET_WORDS: Final = 3
#: Minimum words kept while dropping trailing dangling function words.
_MIN_CLEAN_WORDS: Final = 2
#: Vendor numbered batch slug: `<tape_num>_<6+ digit batch id>_<label>[_<part>]_video`.
_VENDOR_SLUG_RE: Final = re.compile(
    r"^(\d{1,3})_\d{6,}_.+?(?:_(\d{1,2}))?(?:_video)?$",
    re.IGNORECASE,
)
#: Secondary clauses trimmed so the filename keeps the primary action.
_CLAUSE_SPLIT_RE: Final = re.compile(
    r"(?:,\s*(?:while|with|then|and\s+then|and\s+another|and\s+a\s+|and\s+the\s+|"
    r"surrounded|passing|moving|looking|showing|followed|pursued|entering|"
    r"gesturing|occasionally|as\s+)"
    r"|\s+while\s+"
    r"|\s+with\s+another\s+"
    r"|\s+with\s+.*?\s+in\s+the\s+background"
    r"|\s+in\s+the\s+background"
    r"|\.\s+)",
    re.IGNORECASE,
)
#: Single garment noun matched inside clothing parentheticals.
_GARMENT: Final = (
    r"(?:shirt|jersey|sweater|suit|dress|coat|jacket|hat|cap|outfit|clothing|"
    r"pajamas|costume|shorts|pants|top|vest|robe|hoodie|t-shirt|onesie|"
    r"tie|jeans|skirt|blouse|shoes|boots|socks|gloves|scarf|swimsuit|trunks|"
    r"overalls|bib|beanie|bonnet|uniform|cardigan|sweatshirt|polo|tee)"
)
#: Subject clothing parentheticals removed so the core activity fits in budget.
_CLOTHING_RE: Final = re.compile(
    r"\b(person|child|boy|girl|man|woman|baby|toddler|children)\s+"
    r"(?:in|wearing)\s+(?:a\s+|an\s+)?(?:[\w-]+\s+){0,3}"
    + _GARMENT
    + r"(?:(?:,\s*(?:and\s+)?|\s+and\s+)(?:a\s+|an\s+)?(?:[\w-]+\s+){0,3}"
    + _GARMENT
    + r"){0,2}\b",
    re.IGNORECASE,
)
#: Leading vision-caption boilerplate stripped once when enough text remains.
_LEAD_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"^From\s+behind,\s+", re.IGNORECASE), ""),
    (re.compile(r"^A\s+series\s+of\s+frames\s+depicting\s+", re.IGNORECASE), ""),
    (
        re.compile(
            r"^(?:A\s+|The\s+)?(?:video|clip|scene|camera)\s+"
            r"(?:shows|begins\s+with|captures|opens\s+with|depicts)\s*:?\s*",
            re.IGNORECASE,
        ),
        "",
    ),
    (re.compile(r"^A\s+group\s+of\s+", re.IGNORECASE), ""),
    (re.compile(r"^A\s+person\s+is\s+seen\s+", re.IGNORECASE), ""),
    (re.compile(r"^A\s+person\s+is\s+", re.IGNORECASE), ""),
    (
        re.compile(
            r"^An?\s+(child|baby|boy|girl|man|woman|toddler|adult|dog|cat)\s+is\s+seen\s+",
            re.IGNORECASE,
        ),
        r"\1 ",
    ),
    (
        re.compile(
            r"^An?\s+(child|baby|boy|girl|man|woman|toddler|adult|dog|cat)\s+is\s+",
            re.IGNORECASE,
        ),
        r"\1 ",
    ),
    (re.compile(r"^An?\s+", re.IGNORECASE), ""),
    (re.compile(r"^The\s+", re.IGNORECASE), ""),
)
#: Characters forbidden in cross-platform or cloud-drive filenames.
_BAD_CHARS_RE: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]+')
#: Windows reserved device names (case-insensitive) that cannot be bare filename stems.
_WINDOWS_RESERVED: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{n}" for n in range(1, 10)}
    | {f"LPT{n}" for n in range(1, 10)}
)
#: Maximum UTF-8 byte length for a generated filename stem (leaves room for `.mp4`/`.txt`).
MAX_STEM_BYTES: Final = 240
#: Trailing words dropped so trimmed titles do not end mid-phrase.
_DANGLING_END: Final = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "with",
        "of",
        "in",
        "on",
        "at",
        "to",
        "by",
        "for",
        "from",
        "while",
        "as",
        "into",
        "near",
        "next",
        "that",
        "who",
        "which",
        "wearing",
        "holding",
        "carrying",
        "using",
        "behind",
        "beside",
        "around",
        "about",
        "between",
        "against",
        "onto",
        "their",
        "his",
        "her",
        "its",
        "this",
        "these",
        "those",
        "across",
        "towards",
        "toward",
        "through",
        "over",
        "under",
        "front",
        "side",
        "brick",
        "red",
        "blue",
        "white",
        "green",
        "yellow",
        "black",
        "brown",
        "large",
        "small",
    }
)
#: Internal clause separators preferred over hard word truncation.
_INTERNAL_SEPS: Final = (", ", " in front of ", " next to ", " with ", " and ")


def _shorten_core(core: str) -> str:
    """Trim *core* to the word and character budget without dangling words."""
    if len(core) > MAX_TITLE_CHARS or len(core.split()) > MAX_TITLE_WORDS:
        for sep in _INTERNAL_SEPS:
            if sep in core:
                head = core.split(sep, 1)[0].strip(" ,;:-.")
                if (
                    len(head.split()) >= _MIN_HEAD_WORDS
                    and len(head) <= MAX_TITLE_CHARS
                ):
                    core = head
                    break
    words = core.split()[:MAX_TITLE_WORDS]
    while len(" ".join(words)) > MAX_TITLE_CHARS and len(words) > _MIN_BUDGET_WORDS:
        words.pop()
    while (
        len(words) > _MIN_CLEAN_WORDS
        and words[-1].lower().rstrip(",;:") in _DANGLING_END
    ):
        words.pop()
    return " ".join(words).rstrip(",;:-.")


def condense_scene(text: str) -> str:
    """Distill a scene caption or title line into a short, filesystem-safe title."""
    cleaned = _CLOTHING_RE.sub(r"\1", text.strip().rstrip("."))
    cleaned = re.sub(r"\s+", " ", cleaned)
    core = _CLAUSE_SPLIT_RE.split(cleaned, maxsplit=1)[0].strip().rstrip(",;:")
    for pattern, repl in _LEAD_PATTERNS:
        candidate = pattern.sub(repl, core, count=1).strip()
        if len(candidate) >= _MIN_CORE_CHARS:
            core = candidate
    core = _BAD_CHARS_RE.sub(" ", core)
    core = re.sub(r"\s+", " ", core).strip(" ,;:-.")
    result = _shorten_core(core)
    if not result:
        return ""
    return result[0].upper() + result[1:]


def _guard_reserved(name: str) -> str:
    """Suffix *name* with `_` if its base stem is a Windows reserved device name."""
    base = name.split(".", 1)[0].rstrip(" .").upper()
    return f"{name}_" if base in _WINDOWS_RESERVED else name


def _cap_utf8_bytes(text: str, max_bytes: int) -> str:
    """Trim *text* to at most *max_bytes* UTF-8 bytes without splitting a character."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip(" .-_")


def compact_tape_tag(tape_slug: str) -> str:
    """Shorten *tape_slug* to a compact provenance tag for clean filenames."""
    match = _VENDOR_SLUG_RE.match(tape_slug)
    if match is not None:
        tape_num, part_num = match.group(1), match.group(2)
        return f"T{tape_num}-{part_num}" if part_num is not None else f"T{tape_num}"
    stripped = re.sub(r"_video$", "", tape_slug, flags=re.IGNORECASE)
    spaced = re.sub(r"[_]+", " ", _BAD_CHARS_RE.sub(" ", stripped))
    spaced = re.sub(r"\s+", " ", spaced).strip(" .-_")
    if not spaced:
        return "tape"
    if len(spaced) <= MAX_TAG_CHARS:
        return _guard_reserved(spaced)
    words = spaced.split()
    kept: list[str] = []
    for word in words:
        trial = " ".join([*kept, word])
        if len(trial) > MAX_TAG_CHARS and kept:
            break
        kept.append(word)
    return _guard_reserved(" ".join(kept)[:MAX_TAG_CHARS].rstrip(" .-_"))


def pick_summary(scene: Scene | None, title: TitleRead | None) -> str:
    """Best available short summary: made scene caption, else read title text, else empty."""
    if scene is not None and scene.status == "made" and scene.text.strip():
        summary = condense_scene(scene.text)
        if summary:
            return summary
    if title is not None and title.status == "read" and title.lines:
        return condense_scene(" ".join(title.lines))
    return ""


def clean_placement(
    source: ClipSource,
    vote: DateVote,
    flags: tuple[Flag, ...],
    scene: Scene | None,
    title: TitleRead | None,
    *,
    tag: str | None = None,
) -> Placement:
    """Build a human-readable relative path under `by_year/` or `undated/`."""
    resolved_tag = compact_tape_tag(source.tape_slug) if tag is None else tag
    clip_tag = f"{resolved_tag} c{source.index:02d}"
    summary = pick_summary(scene, title)
    if flags:
        stem = f"{clip_tag} - {summary}" if summary else clip_tag
        stem = _guard_reserved(_cap_utf8_bytes(stem, MAX_STEM_BYTES))
        return Placement(
            PurePosixPath(UNDATED, undated_subdir(flags), f"{stem}.mp4"), flags
        )
    if vote.day is None:
        raise ValueError("a clip with no voted day must carry the no-stamp flag")
    date_part = vote.day.isoformat()
    if vote.hhmm is not None:
        date_part += " " + vote.hhmm.replace(":", "-")
    if summary:
        suffix = f" ({clip_tag})"
        budget = (
            MAX_STEM_BYTES
            - len(f"{date_part} - ".encode("utf-8"))
            - len(suffix.encode("utf-8"))
        )
        capped_summary = _cap_utf8_bytes(summary, max(0, budget))
        stem = (
            f"{date_part} - {capped_summary}{suffix}"
            if capped_summary
            else f"{date_part} - {clip_tag}"
        )
    else:
        stem = f"{date_part} - {clip_tag}"
    stem = _guard_reserved(_cap_utf8_bytes(stem, MAX_STEM_BYTES))
    year = f"{vote.day.year:04d}"
    return Placement(PurePosixPath(BY_YEAR, year, f"{stem}.mp4"), flags)


def sidecar_path(
    run_dir: Path, relpath: PurePosixPath, *, separate_notes: bool
) -> Path:
    """Absolute path of the `.txt` sidecar, beside the clip or mirrored under `notes/`."""
    txt_rel = relpath.with_suffix(TXT_SUFFIX)
    if separate_notes:
        return run_dir.joinpath(NOTES_DIR, *txt_rel.parts)
    return run_dir.joinpath(*txt_rel.parts)
