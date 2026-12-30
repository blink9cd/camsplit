"""compare's cleanup variants: the built-in lists, and --variants parsed and validated.

A variant's filter is spliced into a larger filtergraph as one linear chain, so it may
hold no `;`, `[` or `]` (which would start another chain or name a link), no line
break, and no other control character or lone surrogate, which no argv can carry. It
may name only the filters its rules allow: an ffmpeg filter can open a file by name
(`metadata`'s print mode writes one, and on a copy of a clip it emptied the clip), so a
denylist of the dangerous ones is never complete, and a short list of filters checked
to take no path is. No option may be read from a file either, which ffmpeg 7 and later
do for any option whose key starts with `/`, whatever the filter. Names and options are
read here as ffmpeg's own parsers read them, quoting and escapes undone, so neither can
hide one.

There are two lists, each a FilterRules value: PICTURE_RULES for a picture's chains and
AUDIO_RULES for a sound track's. The rules are only data (the names allowed, the one
option of a filter that names a file, and the built-in variants), so both are held to
every check here by the same code, and neither list admits the other's names.

A --baseline is one more chain held to exactly these checks, which every variant starts
from: a variant runs after it, joined by a comma. So every chain must also end where it
seems to: an unclosed quote or a trailing backslash would carry the parse on into the
text joined after it, and a variant's filters, checked alone, would then be read as
options of the baseline's last filter, deshake's `filename` or loudnorm's `stats_file`
among them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

from cs_errors import UsageError

#: The most variants one run renders, and a filter string's longest.
MAX_VARIANTS, MAX_FILTER_CHARS = 32, 1000
#: A variant's name: it names its files, so lowercase letters, digits, `_` and `-` only.
MAX_NAME_CHARS = 40
NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
#: The name the unfiltered stills carry, so no variant may take it.
RESERVED_NAME = "original"
#: What would break a variant out of its one linear chain.
FORBIDDEN_CHARS = (";", "[", "]", "\n", "\r")
#: The only filters a picture variant may name: the built-in list's, and picture filters
#: a comparison plausibly wants, each checked in `ffmpeg -h filter=<name>` to take no path.
ALLOWED_FILTERS = frozenset(
    {
        # The built-in list's.
        "bwdif", "drawbox", "chromashift", "hqdn3d", "atadenoise", "fftdnoiz",
        "bm3d", "nlmeans", "deshake", "normalize",
        # Others with no option that opens a file.
        "null", "format", "yadif", "rgbashift", "eq", "colorlevels", "colorbalance",
        "hue", "unsharp", "crop", "pad", "scale", "fps",
    }
)  # fmt: skip
#: Allowed filters with one option naming a file, which a variant may never set:
#: deshake's `filename` writes its motion search log. Such a filter takes only named
#: options, since a positional value can reach the path option by its place.
PATH_OPTIONS = {"deshake": "filename"}
#: The only filters an audio variant may name, checked the same way: the built-in
#: list's, and audio filters a comparison plausibly wants.
ALLOWED_AUDIO_FILTERS = frozenset(
    {
        # The built-in list's.
        "highpass", "bandreject", "afftdn", "adeclick", "adeclip",
        "loudnorm", "dynaudnorm",
        # Others with no option that opens a file.
        "anull", "aresample", "lowpass", "equalizer", "volume", "acompressor",
        "alimiter", "agate", "speechnorm",
    }
)  # fmt: skip
#: The audio list's one option naming a file: loudnorm's `stats_file` writes its
#: measurements, so loudnorm takes only named options and never that one.
AUDIO_PATH_OPTIONS = {"loudnorm": "stats_file"}
_VARIANT_KEYS = frozenset({"name", "filter"})
# What a filter may never hold: C0 controls (a tab and a line break among them), DEL,
# and the lone surrogates a JSON escape can carry.
_UNPASSABLE = re.compile("[\x00-\x1f\x7f\ud800-\udfff]")
# What ffmpeg's parsers skip before a token and drop after it.
_WHITESPACE = " \n\t\r"
# Where a filter's name ends, and its arguments, in ffmpeg's graph parser; and where one
# option ends in its option parser.
_NAME_STOPS, _ARGS_STOPS, _OPTION_STOPS = "=,;[", "[],;", ":"
# An option's key, as ffmpeg's option parser reads one: key characters, then `=`.
_OPTION_KEY = re.compile(r"[ \n\t\r]*([A-Za-z0-9_./-]*)[ \n\t\r]*=")
# The prefix ffmpeg 7 and later read an option's value from a file under.
_FROM_FILE = "/"
# The element a chain is followed by to see that it ends where it seems to.
_FOLLOWER, _BASELINE_LABEL = "null", "--baseline"


@dataclass(frozen=True)
class Variant:
    """One cleanup candidate: the name its files take, and its ffmpeg filter chain."""

    name: str
    filter: str


@dataclass(frozen=True)
class FilterRules:
    """What one kind of chain may hold: the checks are the same code for every kind.

    `allowed` is the only filter names a chain may use; `path_options` maps an allowed
    filter to its one option naming a file, which is never set and which holds that
    filter to named options; `defaults` is the built-in variants, in page order.
    """

    allowed: frozenset[str]
    path_options: Mapping[str, str]
    defaults: tuple[Variant, ...]


#: The candidates compare renders when --variants is omitted, in page order.
DEFAULT_VARIANTS = (
    Variant("bwdif", "bwdif=mode=send_frame:parity=auto:deint=all"),
    Variant("band_8", "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill"),
    Variant("band_12", "drawbox=x=0:y=ih-ih/40:w=iw:h=ih/40:color=black:t=fill"),
    Variant("chroma_left_2", "chromashift=cbh=-2:crh=-2"),
    Variant("chroma_left_4", "chromashift=cbh=-4:crh=-4"),
    Variant("hqdn3d_light", "hqdn3d=2:1.5:3:2.25"),
    Variant("hqdn3d", "hqdn3d=4:3:6:4.5"),
    Variant("hqdn3d_strong", "hqdn3d=8:6:12:9"),
    Variant("hqdn3d_chroma", "hqdn3d=2:6:3:9"),
    Variant("atadenoise", "atadenoise"),
    Variant("fftdnoiz", "fftdnoiz=sigma=4"),
    Variant("bm3d", "bm3d=sigma=4"),
    Variant("nlmeans", "nlmeans=s=3"),
    Variant("deshake", "deshake"),
    Variant("levels", "normalize=smoothing=30:independence=0"),
    Variant("levels_cast", "normalize=smoothing=30:independence=1"),
)
# One notch of mains hum, as wide as its center frequency over ten.
_HUM_NOTCH = "bandreject=f={}:width_type=q:w=10"
#: The candidates an audio comparison renders when --variants is omitted, in page order.
DEFAULT_AUDIO_VARIANTS = (
    Variant("highpass_80", "highpass=f=80"),
    Variant("hum_60", ",".join(_HUM_NOTCH.format(hz) for hz in (60, 120, 180))),
    Variant("afftdn_light", "afftdn=nr=6"),
    Variant("afftdn", "afftdn=nr=12"),
    Variant("afftdn_strong", "afftdn=nr=24"),
    # No anlmdn here, nor on ALLOWED_AUDIO_FILTERS: ffmpeg 9.0.2's anlmdn dies with
    # SIGSEGV or SIGTRAP on decoded samples, a memory-safety fault on the untrusted
    # clip, so it is neither allowed nor a built-in. Re-admit it only once the live
    # suite passes with it on the installed ffmpeg.
    Variant("adeclick", "adeclick"),
    Variant("adeclip", "adeclip"),
    Variant("loudnorm", "loudnorm=I=-16:TP=-1.5:LRA=11"),
    Variant("dynaudnorm", "dynaudnorm"),
)
#: The rules a picture's chains are held to, and a sound track's.
PICTURE_RULES = FilterRules(ALLOWED_FILTERS, PATH_OPTIONS, DEFAULT_VARIANTS)
AUDIO_RULES = FilterRules(
    ALLOWED_AUDIO_FILTERS, AUDIO_PATH_OPTIONS, DEFAULT_AUDIO_VARIANTS
)


# fuzz-target
def parse_variants(
    text: str, rules: FilterRules = PICTURE_RULES
) -> tuple[Variant, ...]:
    """Parse --variants, a JSON list of {name, filter} objects; UsageError if invalid.

    Each filter is held to `rules`: the picture's unless the audio rules are given.
    """
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise UsageError(f"--variants is not JSON: {exc}") from exc
    if not isinstance(doc, list) or not 1 <= len(doc) <= MAX_VARIANTS:
        raise UsageError(
            f"--variants must be a JSON list of 1 to {MAX_VARIANTS} variants"
        )
    variants: list[Variant] = []
    for n, item in enumerate(doc, start=1):
        variant = _parse_variant(n, item, rules)
        if any(v.name == variant.name for v in variants):
            raise UsageError(f"variant {n} {variant.name!r}: the name is used twice")
        variants.append(variant)
    return tuple(variants)


# fuzz-target
def parse_baseline(text: str, rules: FilterRules = PICTURE_RULES) -> str:
    """--baseline: `text` if it is one chain a variant could be; else UsageError.

    It is held to `rules`, which must be the ones its variants are held to.
    """
    return _check_filter(_BASELINE_LABEL, text, rules)


def after_baseline(baseline: str | None, chain: str) -> str:
    """`chain` run after `baseline`, joined by a comma; `chain` alone with no baseline.

    Both must have passed _check_filter under the same rules, whose check that a chain
    ends where it seems to is what makes the join read as the two chains one after the
    other.
    """
    return chain if baseline is None else f"{baseline},{chain}"


def _parse_variant(n: int, item: object, rules: FilterRules) -> Variant:
    """Validate the variant numbered `n` from 1; every message names it."""
    if not isinstance(item, dict) or set(item) != _VARIANT_KEYS:
        raise UsageError(f"variant {n} must be an object of just name and filter")
    name = item["name"]
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise UsageError(
            f"variant {n}: the name must be 1 to {MAX_NAME_CHARS} lowercase letters, "
            "digits, _ or -, starting with a letter or digit"
        )
    if name == RESERVED_NAME:
        raise UsageError(f"variant {n}: the name {RESERVED_NAME!r} is reserved")
    return Variant(name, _check_filter(f"variant {n} {name!r}", item["filter"], rules))


def _check_filter(label: str, chain: object, rules: FilterRules) -> str:
    """`chain` if it is one linear chain of filters `rules` allows; else UsageError."""
    if not isinstance(chain, str) or not 0 < len(chain) <= MAX_FILTER_CHARS:
        raise UsageError(
            f"{label}: the filter must be 1 to {MAX_FILTER_CHARS} characters"
        )
    if any(char in chain for char in FORBIDDEN_CHARS):
        raise UsageError(
            f"{label}: the filter must be one chain, with no ';', '[', ']' or line break"
        )
    if _UNPASSABLE.search(chain):
        # A NUL cannot be passed in argv, and a lone surrogate cannot be encoded for
        # it: either would stop the run with a traceback partway through.
        raise UsageError(
            f"{label}: the filter must hold no control character or lone surrogate"
        )
    elements = filter_elements(chain)
    if filter_elements(f"{chain},{_FOLLOWER}") != [*elements, (_FOLLOWER, None)]:
        raise UsageError(
            f"{label}: the filter must end where it seems to, with no unclosed quote "
            "or trailing backslash to take in what follows it"
        )
    for name, args in elements:
        _check_element(label, name, args or "", rules)
    return chain


def _check_element(label: str, name: str, args: str, rules: FilterRules) -> None:
    """UsageError unless the element naming `name` with `args` is one `rules` allows."""
    if not name.strip(_WHITESPACE):
        raise UsageError(f"{label}: an empty filter between commas, or at an end")
    if name not in rules.allowed:
        raise UsageError(
            f"{label}: the filter {name!r} is not one compare allows; it allows "
            + ", ".join(sorted(rules.allowed))
        )
    items = [i for i in option_items(args) if i.strip(_WHITESPACE)]
    keys = [option_key(i) for i in items]
    if any(k is not None and k.startswith(_FROM_FILE) for k in keys):
        raise UsageError(f"{label}: the filter {name!r} reads an option from a file")
    path_option = rules.path_options.get(name)
    if path_option is not None and (None in keys or path_option in keys):
        raise UsageError(
            f"{label}: {name} takes only named options here, never {path_option}"
        )


def _token(text: str, pos: int, stops: str) -> tuple[str, int]:
    """One token of `text` from `pos`, as ffmpeg's parsers read it, and where it ends.

    It runs to the first stop character outside quotes. Leading whitespace is skipped
    and trailing whitespace dropped; a backslash takes the next character literally and
    single quotes take what they hold literally, and both keep that text from the trim.
    """
    while pos < len(text) and text[pos] in _WHITESPACE:
        pos += 1
    out: list[str] = []
    kept = 0
    while pos < len(text) and text[pos] not in stops:
        char, pos = text[pos], pos + 1
        if char == "\\" and pos < len(text):
            out.append(text[pos])
            pos, kept = pos + 1, len(out)
        elif char == "'":
            close = text.find("'", pos)
            # An unclosed quote takes the rest, unprotected from the trim, as ffmpeg does.
            end = len(text) if close < 0 else close
            out.extend(text[pos:end])
            pos = end if close < 0 else close + 1
            kept = kept if close < 0 else len(out)
        else:
            out.append(char)
    end = len(out)
    while end > kept and out[end - 1] in _WHITESPACE:
        end -= 1
    return "".join(out[:end]), pos


def filter_elements(chain: str) -> list[tuple[str, str | None]]:
    """Each comma-separated element of `chain` as ffmpeg reads it: its name and arguments.

    An element is a name, then optionally `=` and its arguments (None when there is no
    `=`); a name's `@id` instance suffix is not part of it. Quoting and escapes are
    undone at this level, as the graph parser undoes them before the filter sees them.
    """
    elements: list[tuple[str, str | None]] = []
    pos = 0
    while pos <= len(chain):
        name, pos = _token(chain, pos, _NAME_STOPS)
        args: str | None = None
        if pos < len(chain) and chain[pos] == "=":
            args, pos = _token(chain, pos + 1, _ARGS_STOPS)
        elements.append((name.split("@", 1)[0], args))
        pos += 1  # past the comma, or past the end
    return elements


def filter_names(chain: str) -> list[str]:
    """The filter each comma-separated element of `chain` names, as ffmpeg reads it."""
    return [name for name, _ in filter_elements(chain)]


def option_items(args: str) -> list[str]:
    """`args` split into its `:`-separated options, each as written, quotes and all.

    The split is the option parser's: a `:` inside quotes or after a backslash does not
    end an option.
    """
    items: list[str] = []
    pos = 0
    while pos <= len(args):
        _, end = _token(args, pos, _OPTION_STOPS)
        items.append(args[pos:end])
        pos = end + 1
    return items


def option_key(item: str) -> str | None:
    """The key of one option as written, or None when it is a positional value.

    ffmpeg reads a key as key characters (letters, digits, `-`, `_`, `.`, `/`) between
    optional whitespace, then `=`; anything else, a quote or an escape included, starts
    a positional value.
    """
    match = _OPTION_KEY.match(item)
    return None if match is None else match.group(1)
