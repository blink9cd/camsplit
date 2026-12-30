"""One set of JSON validators for the documents camsplit reads back: plan, signals, list.

plan.json, signals.json, and a reviewed boundary list are each read through a JsonCheck,
so all three refuse the same malformed text alike: a key given twice in one object, NaN
or Infinity, and nesting past the parser's recursion limit. Every field helper takes
the field's JSON path (`clips[2].end`) and raises InputError naming it, opened by the
checker's own words (`plan field`), so a hand-edited file that is wrong says where.
Nothing here knows any document's records; each format's module assembles them.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from cs_errors import InputError

type Doc = dict[str, object]

# The slug names every output file, so it may hold nothing a path could act on.
_SLUG = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_SHA256_LOWER = re.compile(r"[0-9a-f]{64}")
_SHA256_ANY_CASE = re.compile(r"[0-9a-f]{64}", re.IGNORECASE)
# The least value of each stamp_box entry: a position may be 0, a size may not.
_BOX_MINIMA = (0, 0, 1, 1)


@dataclass(frozen=True)
class JsonCheck:
    """The validators for one kind of document, each message in that document's words.

    `document` names the whole document in a load error (`plan`), `allows` the file the
    NaN refusal names (`plan.json`), and `field` opens every field's error, its space
    included (`plan field `; empty when the caller's own wrapper names the file).
    `lowercase_hex` is whether a SHA-256 must be written in lowercase, as plan.json and
    signals.json write it, or may be in either case, as a hand-written list may.
    """

    document: str
    allows: str
    field: str
    lowercase_hex: bool = True

    def load_object(self, text: str, top: str) -> Doc:
        """Parse `text` as one JSON object; `top` names it when it is not one."""
        try:
            raw = json.loads(
                text,
                object_pairs_hook=self._refuse_duplicates,
                parse_constant=self._refuse_constant,
            )
        # A document nested past the parser's recursion limit raises RecursionError.
        except (ValueError, RecursionError) as exc:
            raise InputError(f"{self.document} is not valid JSON: {exc}") from exc
        return self.as_obj(raw, top)

    def _refuse_duplicates(self, pairs: list[tuple[str, object]]) -> Doc:
        """The JSON object hook: build the object, or InputError naming a key given twice."""
        out: Doc = {}
        for key, value in pairs:
            if key in out:
                raise InputError(
                    f"{self.document} key {key!r} appears twice in one object"
                )
            out[key] = value
        return out

    def _refuse_constant(self, word: str) -> object:
        """The JSON constant hook for NaN and Infinity, which no document holds."""
        raise InputError(
            f"{self.document} holds {word}, which is not a number {self.allows} allows"
        )

    def fail(self, name: str, problem: str) -> InputError:
        """The InputError saying field `name` has `problem`, in this document's words."""
        return InputError(f"{self.field}{name} {problem}")

    def get(self, doc: Doc, key: str, prefix: str) -> object:
        """`doc[key]`, or InputError naming `prefix + key` when it is missing."""
        if key not in doc:
            raise self.fail(prefix + key, "is missing")
        return doc[key]

    def check_keys(self, doc: Doc, known: Iterable[str], prefix: str) -> None:
        """InputError naming the first key of `doc` (in sorted order) not in `known`."""
        unknown = sorted(set(doc) - set(known))
        if unknown:
            raise self.fail(prefix + unknown[0], "is not a known field")

    def as_obj(self, value: object, name: str) -> Doc:
        """`value` as a JSON object, or InputError naming `name`."""
        if not isinstance(value, dict):
            raise self.fail(name, "must be an object")
        return value

    def as_list(self, value: object, name: str) -> list[object]:
        """`value` as a JSON array, or InputError naming `name`."""
        if not isinstance(value, list):
            raise self.fail(name, "must be a list")
        return value

    def as_str(self, value: object, name: str) -> str:
        """`value` as a string, or InputError naming `name`."""
        if not isinstance(value, str):
            raise self.fail(name, "must be a string")
        return value

    def as_bool(self, value: object, name: str) -> bool:
        """`value` as a strict boolean, or InputError naming `name`."""
        if not isinstance(value, bool):
            raise self.fail(name, "must be a boolean")
        return value

    def as_int(self, value: object, name: str, minimum: int = 0) -> int:
        """`value` as an integer of at least `minimum` (a bool is not one), or InputError."""
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise self.fail(name, f"must be a whole number of at least {minimum}")
        return value

    def as_number(self, value: object, name: str) -> float:
        """`value` as a finite number of either sign (a bool is not one), or InputError."""
        number = _float_of(value)
        if number is None:
            raise self.fail(name, "must be a number")
        if not math.isfinite(number):
            raise self.fail(name, "must be a finite number")
        return number

    def as_time(self, value: object, name: str) -> float:
        """`value` as a finite number of seconds of at least 0, or InputError naming `name`."""
        number = _float_of(value)
        if number is None or not math.isfinite(number) or number < 0:
            raise self.fail(name, "must be a number of at least 0")
        return number

    def as_slug(self, value: object) -> str:
        """The slug: lowercase letters and digits in runs joined by single underscores."""
        if not isinstance(value, str) or not _SLUG.fullmatch(value):
            raise self.fail(
                "slug", "must be lowercase letters, digits, and single underscores"
            )
        return value

    def as_sha256(self, value: object, name: str) -> str:
        """`value` as 64 hex digits, lowercase unless `lowercase_hex` is off, or InputError."""
        digest = self.as_str(value, name)
        pattern = _SHA256_LOWER if self.lowercase_hex else _SHA256_ANY_CASE
        if not pattern.fullmatch(digest):
            case = "lowercase " if self.lowercase_hex else ""
            raise self.fail(name, f"must be 64 {case}hex digits")
        return digest

    def as_box(self, value: object) -> tuple[int, int, int, int] | None:
        """The stamp box: null, or x and y of at least 0 and width and height of at least 1."""
        if value is None:
            return None
        items = self.as_list(value, "stamp_box")
        if len(items) != len(_BOX_MINIMA):
            raise self.fail("stamp_box", "must hold four numbers or be null")
        x, y, w, h = (
            self.as_int(v, f"stamp_box[{i}]", low)
            for i, (v, low) in enumerate(zip(items, _BOX_MINIMA, strict=True))
        )
        return (x, y, w, h)


def _float_of(value: object) -> float | None:
    """`value` as a float, None when it is no JSON number (a bool is not one).

    A literal past a float's range (1e400) reads as infinity, never a real value.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value)
    except OverflowError:
        return math.inf
