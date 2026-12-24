"""dk_manifest: a loaded manifest turned into argv, tested against items, and its summary rendered.

Every manifest is written into a temporary folder from an invented document (see
``_dk_fixtures``), and every item is an invented file or folder under the same folder.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import (  # noqa: E402 - puts the kit's src/ on sys.path
    COUNTS_LINE,
    SAMPLE,
    ManifestCase,
    sample_document,
    sample_summary,
)
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported


class ItemArgvTests(ManifestCase):
    """The command becomes argv for one item."""

    def test_substitutes_and_resolves(self) -> None:
        command = ["{python}", "../tool.py", "./helper", "plain", "{item}", "a/../b"]
        manifest = self.load(sample_document(command=command))
        item = self.root / "Album One"
        argv = dk_manifest.item_argv(manifest, item, "/usr/bin/python3")
        self.assertEqual(
            argv,
            [
                "/usr/bin/python3",
                str(self.root / "tool" / "tool.py"),
                str(self.tool_dir / "helper"),
                "plain",
                str(item),
                "a/../b",
            ],
        )

    def test_sample_command(self) -> None:
        manifest = self.load(SAMPLE)
        item = self.root / "Album"
        argv = dk_manifest.item_argv(manifest, item, "py")
        self.assertEqual(
            argv[:2], ["py", os.path.join(str(self.root / "tool"), "lyricstool.py")]
        )
        self.assertEqual(argv[4], str(item))


class AcceptsItemTests(ManifestCase):
    """An item is taken when it is a folder the manifest takes, or a file of its kind."""

    def _manifest(self, folders: bool, extensions: list[str]) -> dk_manifest.Manifest:
        accepts = {"folders": folders, "extensions": extensions}
        return self.load(sample_document(accepts=accepts))

    def test_folder(self) -> None:
        folder = self.root / "Album"
        folder.mkdir()
        self.assertTrue(dk_manifest.accepts_item(self._manifest(True, []), folder))
        self.assertFalse(
            dk_manifest.accepts_item(self._manifest(False, [".mp3"]), folder)
        )

    def test_matching_file_any_case(self) -> None:
        track = self.root / "Track.MP3"
        track.write_bytes(b"")
        self.assertTrue(
            dk_manifest.accepts_item(self._manifest(False, [".mp3"]), track)
        )

    def test_non_matching_file(self) -> None:
        notes = self.root / "notes.txt"
        notes.write_bytes(b"")
        self.assertFalse(
            dk_manifest.accepts_item(self._manifest(True, [".mp3"]), notes)
        )

    def test_missing_item(self) -> None:
        absent = self.root / "gone.mp3"
        self.assertFalse(
            dk_manifest.accepts_item(self._manifest(True, [".mp3"]), absent)
        )


class RenderSummaryTests(ManifestCase):
    """The summary line a run's stdout and exit code come to."""

    def test_counts_line(self) -> None:
        manifest = self.load(SAMPLE)
        stdout = f"track rows\n{COUNTS_LINE}\nwritten: 4\n"
        self.assertEqual(
            dk_manifest.render_summary(manifest, stdout, 0),
            "4 got lyrics, 2 need a look",
        )

    def test_last_match_wins(self) -> None:
        manifest = self.load(SAMPLE)
        earlier = COUNTS_LINE.replace("synced 3 ·", "synced 9 ·", 1)
        stdout = f"{earlier}\n{COUNTS_LINE}\n"
        self.assertEqual(
            dk_manifest.render_summary(manifest, stdout, 0),
            "4 got lyrics, 2 need a look",
        )

    def test_no_match_zero_exit(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(
            dk_manifest.render_summary(manifest, "nothing\n", 0),
            "finished (exit 0)",
        )

    def test_no_match_non_zero_exit(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(dk_manifest.render_summary(manifest, "", 2), "failed (exit 2)")

    def test_match_with_exit_one(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(
            dk_manifest.render_summary(manifest, COUNTS_LINE, 1),
            "4 got lyrics, 2 need a look, exit 1",
        )

    def test_unmatched_optional_group_fills_empty(self) -> None:
        summary = {
            "pattern": "^done(?: (?P<note>\\w+))?",
            "sums": {},
            "template": "done[{note}]",
        }
        manifest = self.load(sample_document(summary=summary))
        self.assertEqual(dk_manifest.render_summary(manifest, "done", 0), "done[]")

    def test_sum_over_non_numbers_falls_back(self) -> None:
        summary = {
            "pattern": "^(?P<a>\\w+) (?P<b>\\w+)$",
            "sums": {"total": ["a", "b"]},
            "template": "{total}",
        }
        manifest = self.load(sample_document(summary=summary))
        self.assertEqual(
            dk_manifest.render_summary(manifest, "x y", 0), "finished (exit 0)"
        )
        self.assertEqual(
            dk_manifest.render_summary(manifest, "1 y", 3), "failed (exit 3)"
        )
        self.assertEqual(dk_manifest.render_summary(manifest, "1 2", 0), "3")

    def test_a_failure_with_a_reason_names_it(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(
            dk_manifest.render_summary(manifest, "", 2, reason="no MP3 under A"),
            "failed: no MP3 under A",
        )

    def test_a_reason_never_replaces_counts_or_a_pass(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertEqual(
            dk_manifest.render_summary(manifest, COUNTS_LINE, 1, reason="why"),
            "4 got lyrics, 2 need a look, exit 1",
        )
        self.assertEqual(
            dk_manifest.render_summary(manifest, "", 0, reason="why"),
            "finished (exit 0)",
        )

    def test_count_words_follow_the_count(self) -> None:
        template = "{got} got lyrics, {look} {look:needs|need} a look"
        manifest = self.load(sample_document(summary=sample_summary(template=template)))
        one = COUNTS_LINE.replace("flagged 1", "flagged 0")
        cases = [
            (one, "4 got lyrics, 1 needs a look"),
            (COUNTS_LINE, "4 got lyrics, 2 need a look"),
        ]
        for stdout, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(
                    dk_manifest.render_summary(manifest, stdout, 0), expected
                )

    def test_a_count_word_on_text_that_is_not_a_number_is_plural(self) -> None:
        summary = {
            "pattern": "^(?P<n>\\S+)$",
            "sums": {},
            "template": "{n:one|many}",
        }
        manifest = self.load(sample_document(summary=summary))
        for stdout, expected in (
            ("1", "one"),
            ("01", "one"),
            ("x", "many"),
            ("2", "many"),
        ):
            with self.subTest(stdout=stdout):
                self.assertEqual(
                    dk_manifest.render_summary(manifest, stdout, 0), expected
                )


class SummaryValuesTests(ManifestCase):
    """summary_values gives the last match's groups and sums, or nothing usable."""

    def test_groups_and_sums_of_the_last_match(self) -> None:
        manifest = self.load(SAMPLE)
        values = dk_manifest.summary_values(manifest, "other\n" + COUNTS_LINE)
        self.assertEqual(
            (values["synced"], values["got"], values["look"]), ("3", "4", "2")
        )

    def test_no_match_or_a_sum_over_non_numbers_is_empty(self) -> None:
        summary = {
            "pattern": "^(?P<a>\\w+) (?P<b>\\w+)$",
            "sums": {"total": ["a", "b"]},
            "template": "{total}",
        }
        manifest = self.load(sample_document(summary=summary))
        self.assertEqual(dk_manifest.summary_values(manifest, "x y"), {})
        self.assertEqual(dk_manifest.summary_values(manifest, ""), {})
        self.assertEqual(
            dk_manifest.summary_values(manifest, "1 2"),
            {"a": "1", "b": "2", "total": "3"},
        )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
