"""Grouped suite: the llvm-cov export parsed into code regions, and the percent over them.

The fixture is the trimmed real export captured from ``fixtures/floorpkg``: the library's
two functions, its three tests, and the SwiftPM-generated test runner, which lives under
the scratch dir and so stands in for every file outside the package's ``Sources/``.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock
from tempfile import TemporaryDirectory

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from _fixtures import export_data, export_functions
from _json_fuzz import JSON_VALUES, mutated

import swgate_coverage
from swgate_model import ParseError


#: JSON nested deeper than the parser's recursion limit: ``json.loads`` raises
#: RecursionError on it (a regression seed for the parser's never-crash property).
_TOO_DEEP = "[" * 1_000_000

# The deterministic profile fuzz_gate's convention registers (fuzz_gate.md, "Determinism"):
# derandomized so the in-suite run is reproducible, with no per-example deadline and no
# too_slow check, so machine load cannot fail a property that holds. Loaded at import,
# before any @given below is decorated, because a property snapshots its settings then.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

LIB = "Sources/Floor/Floor.swift"
#: A region 8-tuple's file id and kind, and the kind of a code region (llvm-cov's own).
_FILE_ID, _KIND, _CODE = 5, 7, 0
#: The captured export, placeholders pointed at paths that need not exist, for mutation.
_FUZZ_ROOT = Path("/pkg")
_FUZZ_EXPORT = export_data(_FUZZ_ROOT, Path("/scratch"))


class _ExportCase(unittest.TestCase):
    """A temp package root and scratch dir the export's placeholders point at."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "floorpkg"
        self.scratch = Path(tmp.name).resolve() / "scratch"
        self.data = export_data(self.root, self.scratch)

    def parse(
        self, excludes: tuple[Path, ...] = ()
    ) -> tuple[swgate_coverage.FunctionRegions, ...]:
        """Parse the (possibly edited) export against this case's root."""
        return swgate_coverage.parse_export(json.dumps(self.data), self.root, excludes)


class ParseExportTests(_ExportCase):
    """Only the package's own Sources/, and only code regions, are measured."""

    def test_only_library_functions_are_kept(self) -> None:
        functions = self.parse()
        self.assertEqual(len(functions), 2)
        self.assertEqual({f.file for f in functions}, {self.root / LIB})

    def test_test_and_dependency_files_are_ignored(self) -> None:
        dependency = (
            self.scratch / "checkouts" / "Dep" / "Sources" / "Dep" / "Dep.swift"
        )
        export_functions(self.data)[0]["filenames"] = [str(dependency)]
        names = {f.file.name for f in self.parse()}
        self.assertEqual(names, {"Floor.swift"})

    def test_non_code_region_kinds_are_ignored(self) -> None:
        classify = export_functions(self.data)[-2]
        regions = classify["regions"]
        assert isinstance(regions, list)
        regions.append([12, 4, 12, 5, 0, 0, 0, 3])  # a gap region, never executed
        regions.append([13, 1, 13, 2, 0, 0, 0, 2])  # a skipped region
        measured = swgate_coverage.measure(self.parse(), frozenset(), self.root)
        self.assertEqual(measured.total, 7)

    def test_excluded_sources_are_ignored(self) -> None:
        self.assertEqual(self.parse((self.root / "Sources" / "Floor",)), ())

    def test_malformed_exports_are_parse_errors(self) -> None:
        for bad in (
            "{",
            "[]",
            '{"data": []}',
            '{"data": [{"functions": [{}]}]}',
            '{"data": [{"functions": {}}]}',
            '{"data": [{"functions": [[]]}]}',
        ):
            with self.subTest(bad=bad), self.assertRaises(ParseError):
                swgate_coverage.parse_export(bad, self.root, ())

    def test_a_short_region_tuple_is_a_parse_error(self) -> None:
        export_functions(self.data)[-1]["regions"] = [[17, 48, 19, 2, 0]]
        with self.assertRaises(ParseError):
            self.parse()

    def test_json_nested_too_deep_is_a_parse_error(self) -> None:
        # L5: RecursionError was not among the caught exceptions, so it left as a traceback.
        with self.assertRaises(ParseError):
            swgate_coverage.parse_export(_TOO_DEEP, self.root, ())

    def test_a_path_that_cannot_resolve_is_a_parse_error(self) -> None:
        # L5: Path.resolve raises RuntimeError on a symlink loop on Python before 3.13.
        with (
            mock.patch.object(
                Path, "resolve", side_effect=RuntimeError("Symlink loop")
            ),
            self.assertRaises(ParseError),
        ):
            self.parse()

    @given(st.text(max_size=200))
    @example(_TOO_DEEP)
    def test_fuzz_parse_export(self, text: str) -> None:
        """Never-crash: any text gives regions or raises ParseError, nothing else."""
        try:
            swgate_coverage.parse_export(text, Path("/pkg"), ())
        except ParseError:
            pass

    # fuzz-explore: parse_export
    @given(JSON_VALUES)
    def test_any_json_value_parses_or_is_a_parse_error(self, value: object) -> None:
        try:
            swgate_coverage.parse_export(json.dumps(value), Path("/pkg"), ())
        except ParseError:
            pass

    # fuzz-explore: parse_export
    @given(mutated(_FUZZ_EXPORT))
    def test_a_mutated_export_parses_or_is_a_parse_error(
        self, data: dict[str, object]
    ) -> None:
        try:
            swgate_coverage.parse_export(json.dumps(data), _FUZZ_ROOT, ())
        except ParseError:
            pass

    # fuzz-explore: parse_export
    @given(st.data())
    def test_an_accepted_export_names_a_real_file_for_every_region(
        self, data: st.DataObject
    ) -> None:
        """A region's file id is an index into its function's filenames, never past them."""
        export = json.loads(json.dumps(_FUZZ_EXPORT))
        functions = export_functions(export)
        function = data.draw(st.sampled_from(functions))
        regions = function["regions"]
        assert isinstance(regions, list) and regions
        region = data.draw(st.sampled_from(regions))
        assert isinstance(region, list)
        field = data.draw(st.integers(min_value=0, max_value=len(region) - 1))
        region[field] = data.draw(st.integers(min_value=-3, max_value=10))
        try:
            swgate_coverage.parse_export(json.dumps(export), _FUZZ_ROOT, ())
        except ParseError:
            return
        for each in functions:
            names, raws = each["filenames"], each["regions"]
            assert isinstance(names, list) and isinstance(raws, list)
            for raw in raws:
                self.assertGreaterEqual(raw[_FILE_ID], 0, raw)
                if raw[_KIND] == _CODE:
                    self.assertLess(raw[_FILE_ID], len(names), raw)

    def test_a_negative_file_id_is_a_parse_error(self) -> None:
        # The regression the property above found: index -1 picked the function's last
        # file, so a malformed export was measured against the wrong file, not exit 2.
        regions = export_functions(self.data)[-1]["regions"]
        assert isinstance(regions, list) and isinstance(regions[0], list)
        regions[0][_FILE_ID] = -1
        with self.assertRaises(ParseError):
            self.parse()


class MeasureTests(_ExportCase):
    """The percent, the misses as file:line:col, and the vacuous case."""

    def test_percent_from_the_fixture_export(self) -> None:
        measured = swgate_coverage.measure(self.parse(), frozenset(), self.root)
        self.assertEqual((measured.covered, measured.total), (6, 7))
        self.assertAlmostEqual(measured.percent or 0.0, 600 / 7)

    def test_misses_render_as_file_line_col(self) -> None:
        measured = swgate_coverage.measure(self.parse(), frozenset(), self.root)
        self.assertEqual(measured.misses, (f"{LIB}:17:48",))

    def test_excluded_regions_leave_the_total(self) -> None:
        functions = self.parse()
        excluded = frozenset(r.key for r in functions[-1].regions)
        measured = swgate_coverage.measure(functions, excluded, self.root)
        self.assertEqual(
            (measured.covered, measured.total, measured.percent), (6, 6, 100.0)
        )

    def test_duplicate_spans_count_once_and_covered_if_any_is(self) -> None:
        functions = export_functions(self.data)
        twin = json.loads(json.dumps(functions[-1]))
        twin["regions"][0][4] = 5
        functions.append(twin)
        measured = swgate_coverage.measure(self.parse(), frozenset(), self.root)
        self.assertEqual((measured.covered, measured.total), (7, 7))

    def test_zero_regions_is_vacuous(self) -> None:
        measured = swgate_coverage.measure((), frozenset(), self.root)
        self.assertIsNone(measured.percent)
        self.assertEqual(measured.total, 0)


if __name__ == "__main__":
    unittest.main()
