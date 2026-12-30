"""Aggregator for the page app kit's grouped suites in `tests/`, and the sample's check.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about, with the `pak_` prefix so no stem collides with another folder's in the
repository's one mypy batch. `load_tests` runs them all under this module, so a coverage
run of this file measures `page_app_kit.py` plus `src/`. The guard below fails when a
suite file yields fewer tests than its floor, so a suite that stops loading cannot pass
unseen.

Entry point assumptions: run bare, from any folder.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
_SAMPLE_DIR = _HERE / "samples" / "client"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import _pak_fixtures  # noqa: E402, F401 - puts the kit's sibling libraries on sys.path
import page_app_kit  # noqa: E402 - the subject

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_pak_cli.py": 19,
    "test_pak_install.py": 43,
    "test_pak_install_extra.py": 12,
    "test_pak_manifest.py": 44,
    "test_pak_manifest_extra.py": 32,
    "test_pak_manifest_paths.py": 16,
    "test_pak_manifest_secrets.py": 15,
    "test_pak_manifest_settings.py": 11,
    "test_pak_native_drift.py": 9,
    "test_pak_portable.py": 17,
    "test_pak_quick_action.py": 14,
    "test_pak_rename.py": 12,
    "test_pak_web.py": 6,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `tests/`, loaded as top-level modules."""
    loader = unittest.TestLoader()
    return loader.discover(str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR))


def _tests_by_module(suite: unittest.TestSuite) -> dict[str, int]:
    """Flatten a nested test suite into a per-module test count."""
    counts: dict[str, int] = {}
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            for module, count in _tests_by_module(item).items():
                counts[module] = counts.get(module, 0) + count
        else:
            filename = f"{type(item).__module__}.py"
            counts[filename] = counts.get(filename, 0) + 1
    return counts


class EntryPointTest(unittest.TestCase):
    """The entry puts src/ on the path."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(page_app_kit.SRC_DIR), sys.path)
        self.assertEqual(page_app_kit.SRC_DIR, _HERE / "src")


class SampleTest(unittest.TestCase):
    """The shipped sample manifest checks to its shipped report."""

    def test_the_sample_checks_to_its_report(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = page_app_kit.direct_main(
                [
                    "--mode",
                    "check-manifest",
                    "--manifest",
                    str(_SAMPLE_DIR / "sample.page-app.json"),
                    "--entry",
                    str(_SAMPLE_DIR / "sample.page-app.json"),
                ]
            )
        expected = (_SAMPLE_DIR / "check-manifest.txt").read_text(encoding="utf-8")
        self.assertEqual((code, out.getvalue()), (0, expected))


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when tests/ discovery loses a file or falls below a floor."""

    def test_grouped_suite_meets_its_per_file_floor(self) -> None:
        found_by_file = _tests_by_module(_grouped_suite())
        self.assertEqual(found_by_file.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found_by_file[filename], floor)


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: run this module's own tests and every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
