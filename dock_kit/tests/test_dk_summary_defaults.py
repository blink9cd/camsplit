"""dk_manifest: a summary's `defaults`, the value a group holds when it took no part.

A tool's count line may leave out a count that is zero, so a pattern that also matches
the line without it leaves that group empty; `defaults` names what the template reads
then. Every manifest is written into a temporary folder from an invented document (see
``_dk_fixtures``).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import (  # noqa: E402 - puts the kit's src/ on sys.path
    ManifestCase,
    sample_document,
    sample_summary,
)
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported

#: A count line that names `kept` only when something was kept, or says so in words.
_PATTERN = r"^(?:kept (?P<kept>\d+)(?:, lost (?P<lost>\d+))?|nothing kept)$"
_TEMPLATE = "{kept} {kept:item|items} kept"


def _summary(**changes: object) -> dict[str, object]:
    """The invented count line's summary rule, with *changes* applied."""
    summary: dict[str, object] = {
        "pattern": _PATTERN,
        "sums": {},
        "template": _TEMPLATE,
        "defaults": {"kept": "0"},
    }
    summary.update(changes)
    return summary


class DefaultsRenderTests(ManifestCase):
    """A group that took no part in the last match reads as its default."""

    def render(self, stdout: str, **changes: object) -> str:
        """The summary of a run that printed *stdout* and exited 0."""
        manifest = self.load(sample_document(summary=_summary(**changes)))
        return dk_manifest.render_summary(manifest, stdout, 0)

    def test_an_absent_group_reads_its_default(self) -> None:
        self.assertEqual(self.render("nothing kept\n"), "0 items kept")

    def test_a_group_that_matched_keeps_its_own_value(self) -> None:
        self.assertEqual(self.render("kept 1\n"), "1 item kept")

    def test_a_default_feeds_a_sum(self) -> None:
        rendered = self.render(
            "nothing kept\n",
            sums={"all": ["kept", "lost"]},
            defaults={"kept": "0", "lost": "0"},
            template="{all} seen",
        )
        self.assertEqual(rendered, "0 seen")

    def test_no_matching_line_still_reads_finished(self) -> None:
        self.assertEqual(self.render("something else\n"), "finished (exit 0)")

    def test_without_a_default_an_absent_group_is_empty(self) -> None:
        rendered = self.render("nothing kept\n", defaults=None, template="[{kept}]")
        self.assertEqual(rendered, "[]")

    def test_the_values_hold_the_default(self) -> None:
        manifest = self.load(sample_document(summary=_summary()))
        values = dk_manifest.summary_values(manifest, "nothing kept\n")
        self.assertEqual(values, {"kept": "0", "lost": ""})


class DefaultsLoadTests(ManifestCase):
    """`defaults` loads read-only, absent and null alike as none, and is refused when wrong."""

    def test_defaults_load_read_only(self) -> None:
        manifest = self.load(sample_document(summary=_summary()))
        self.assertEqual(dict(manifest.summary.defaults), {"kept": "0"})
        with self.assertRaises(TypeError):
            manifest.summary.defaults["lost"] = "0"  # type: ignore[index]

    def test_absent_and_null_read_as_none(self) -> None:
        for summary in (sample_summary(), _summary(defaults=None)):
            with self.subTest(summary=summary):
                manifest = self.load(sample_document(summary=summary))
                self.assertEqual(dict(manifest.summary.defaults), {})

    def test_wrong_defaults_are_refused(self) -> None:
        cases = [
            ([], "summary.defaults must be a JSON object"),
            ({"kept": 0}, "summary.defaults.kept must be a string"),
            ({"nope": "0"}, "summary.defaults: not a pattern group: nope"),
            ({"all": "0"}, "summary.defaults: not a pattern group: all"),
        ]
        for defaults, message in cases:
            with self.subTest(defaults=defaults):
                summary = _summary(defaults=defaults, sums={"all": ["kept"]})
                self.assertIn(message, self.refused(sample_document(summary=summary)))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()
