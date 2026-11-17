"""The categorize options table in camsplit.md names exactly the command's options.

This suite holds the whole table to the parser: a new option the table lacks, a table
row for an option that no longer exists, and a Default cell that differs from a literal
default the parser holds each fail with the option named.
"""

from __future__ import annotations

import argparse
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import camsplit  # noqa: E402 - import follows the sys.path bootstrap above

DOC = ROOT / "camsplit.md"
#: The header of the options table under the categorize section.
TABLE_HEADER = "| Option |"
LONG_OPTION = re.compile(r"--[a-z][a-z0-9-]*")


def categorize_actions() -> list[argparse.Action]:
    """The categorize subparser's actions."""
    parser = camsplit.build_parser()
    [commands] = [
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    ]
    return list(commands.choices["categorize"]._actions)


def parser_options() -> set[str]:
    """The categorize subparser's long options, without --help."""
    return {
        opt
        for a in categorize_actions()
        for opt in a.option_strings
        if opt.startswith("--")
    } - {"--help"}


def parser_defaults() -> dict[str, str]:
    """Each long option whose default is a literal number or text, and that default.

    A flag's False, a None, and a derived path are left out: the table words those.
    The help option's default is argparse's marker for none, so it is left out too.
    """
    return {
        opt: str(a.default)
        for a in categorize_actions()
        if isinstance(a.default, int | float | str)
        and not isinstance(a.default, bool)
        and a.default != argparse.SUPPRESS
        for opt in a.option_strings
        if opt.startswith("--")
    }


def table_rows(text: str) -> list[list[str]]:
    """Each row of the categorize options table, as its stripped cells."""
    section = text.split("\n## categorize\n", 1)[1].split("\n## ", 1)[0]
    lines = section.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith(TABLE_HEADER))
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def table_options(text: str) -> set[str]:
    """The `--` tokens in the first cell of each row of the categorize options table."""
    return {token for row in table_rows(text) for token in LONG_OPTION.findall(row[0])}


def default_disagreement(text: str) -> str:
    """Empty when each literal default's Default cell matches it; else which differ."""
    cells = {
        token: row[1].strip("`")
        for row in table_rows(text)
        for token in LONG_OPTION.findall(row[0])
    }
    return "; ".join(
        f"{option}: the table says {cells.get(option)!r}, the parser {default!r}"
        for option, default in sorted(parser_defaults().items())
        if cells.get(option) != default
    )


def disagreement(text: str) -> str:
    """Empty when the table and the parser agree; else which options differ."""
    want, got = parser_options(), table_options(text)
    missing, stale = sorted(want - got), sorted(got - want)
    parts = [f"missing from the table: {missing}"] if missing else []
    parts += [f"in the table but not the parser: {stale}"] if stale else []
    return "; ".join(parts)


class CategorizeDocTests(unittest.TestCase):
    def test_the_table_names_exactly_the_commands_options(self) -> None:
        self.assertEqual(disagreement(DOC.read_text(encoding="utf-8")), "")

    def test_a_dropped_row_is_named_as_missing(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        row = next(x for x in text.split("\n") if x.startswith("| `--link`"))
        self.assertEqual(
            disagreement(text.replace(row + "\n", "")),
            "missing from the table: ['--link']",
        )

    def test_a_renamed_row_is_named_as_stale_and_missing(self) -> None:
        text = DOC.read_text(encoding="utf-8").replace(
            "| `--link` |", "| `--hardlink` |"
        )
        self.assertEqual(
            disagreement(text),
            "missing from the table: ['--link']; "
            "in the table but not the parser: ['--hardlink']",
        )


class CategorizeDocDefaultTests(unittest.TestCase):
    def test_each_literal_default_matches_the_parser(self) -> None:
        self.assertEqual(default_disagreement(DOC.read_text(encoding="utf-8")), "")

    def test_the_literal_defaults_include_the_share_and_the_language(self) -> None:
        self.assertLessEqual(
            {"--min-confidence": "0.8", "--language": "en"}.items(),
            parser_defaults().items(),
        )

    def test_a_doctored_default_is_named(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        for option, doctored in (
            ("--min-confidence", "| `--min-confidence SHARE` | 0.9 |"),
            ("--language", "| `--language CODE` | `fr` |"),
        ):
            row = next(x for x in text.split("\n") if x.startswith(f"| `{option} "))
            start = "|".join(row.split("|")[:3]) + "|"
            with self.subTest(option=option):
                self.assertIn(
                    f"{option}: the table says",
                    default_disagreement(text.replace(start, doctored)),
                )


if __name__ == "__main__":
    unittest.main()
