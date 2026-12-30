"""Aggregator for the menu-bar kit's grouped suites in `tests/`, plus the entry's own.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about, with the `mk_` prefix so no stem collides with another folder's in the
project gate's one mypy batch. `load_tests` runs them all under this module, so
one coverage run measures them, scoped to `menubar_kit.py` plus `src/`. The guard
below fails when a suite file yields fewer tests than its floor, so a suite that stops
loading cannot pass unseen.

Entry point assumptions: run bare, or by a test runner from this folder.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import menubar_kit  # noqa: E402 - the subject
import mk_layout  # noqa: E402 - on sys.path once menubar_kit is imported

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_mk_about.py": 11,
    "test_mk_agent.py": 37,
    "test_mk_agent_pin.py": 9,
    "test_mk_agent_running.py": 9,
    "test_mk_agent_switch.py": 10,
    "test_mk_bundle.py": 17,
    "test_mk_bundle_folder.py": 10,
    "test_mk_bundle_signing.py": 5,
    "test_mk_layout.py": 20,
    "test_mk_libs.py": 12,
    "test_mk_retire.py": 23,
    "test_mk_status.py": 46,
    "test_mk_status_slow.py": 7,
    "test_mk_switch_limit.py": 1,
    "test_mk_switch.py": 12,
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
    """The entry puts src/ and the shared libraries on the path."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(menubar_kit.SRC_DIR), sys.path)
        self.assertEqual(menubar_kit.SRC_DIR, _HERE / "src")

    def test_every_library_the_kit_imports_is_named(self) -> None:
        for name in ("atomic_write", "launchd_agent", "signed_app"):
            with self.subTest(name=name):
                self.assertIn(name, menubar_kit.LIBRARIES)

    def test_the_libraries_are_on_the_path(self) -> None:
        import app_host  # noqa: F401 - the import is the assertion
        import atomic_write  # noqa: F401 - the import is the assertion
        import launchd_agent  # noqa: F401 - the import is the assertion


class SampleTest(unittest.TestCase):
    """The shipped sample layout reads as a tray's layout, for the doc and by hand."""

    def test_the_sample_layout_loads(self) -> None:
        layout = mk_layout.load_layout(_HERE / "samples" / "layout.json")
        self.assertEqual(layout.launchd_label, "local.example.menubar")

    def test_the_sample_holds_exactly_the_base_keys(self) -> None:
        document = json.loads((_HERE / "samples" / "layout.json").read_text("utf-8"))
        self.assertEqual(frozenset(document), mk_layout.BASE_KEYS)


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
    """unittest's hook: run this module's own tests plus every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
