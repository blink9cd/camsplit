"""Aggregator for the dock kit's grouped suites in `tests/`, the sample's, and the entry's own.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about, with the `dk_` prefix so no stem collides with another folder's in the
project gate's one mypy batch. `load_tests` runs them all under this module, so
`python_gate` measures them with coverage scoped to `dock_kit.py` plus `src/`. It also
runs the tests the hand-verification sample ships in `samples/`, which the tree sweep
excludes as a unit of its own; the sample's scripts stay outside the coverage scope. The
guards below fail when a suite file yields fewer tests than its floor, so a suite that
stops loading cannot pass unseen.

Entry point assumptions: run bare, or under `python_gate`, which runs it from this folder.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
_SAMPLE_DIR = _HERE / "samples"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import _dk_seams  # noqa: E402, F401 - puts the kit's sibling libraries on sys.path
import dock_kit  # noqa: E402 - the subject
import dk_manifest  # noqa: E402 - on sys.path once dock_kit is imported

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_dk_accepts.py": 14,
    "test_dk_action_again.py": 5,
    "test_dk_action_button.py": 16,
    "test_dk_action_offered_on.py": 17,
    "test_dk_action_order.py": 8,
    "test_dk_action_pictures.py": 11,
    "test_dk_action_record.py": 27,
    "test_dk_action_symbol.py": 7,
    "test_dk_actions.py": 33,
    "test_dk_app_cli.py": 17,
    "test_dk_app_install.py": 30,
    "test_dk_app_layout.py": 20,
    "test_dk_app_open.py": 21,
    "test_dk_app_portable.py": 14,
    "test_dk_app_rename.py": 17,
    "test_dk_app_scratch.py": 16,
    "test_dk_app_uninstall.py": 15,
    "test_dk_ask.py": 5,
    "test_dk_cli.py": 29,
    "test_dk_cli_modes.py": 28,
    "test_dk_cli_via_app.py": 8,
    "test_dk_cover.py": 14,
    "test_dk_drain.py": 24,
    "test_dk_drain_faults.py": 5,
    "test_dk_drain_reason.py": 12,
    "test_dk_drain_settings.py": 13,
    "test_dk_drain_stopped.py": 12,
    "test_dk_drain_stream.py": 16,
    "test_dk_enqueue.py": 20,
    "test_dk_expand.py": 28,
    "test_dk_global_actions.py": 16,
    "test_dk_global_record.py": 10,
    "test_dk_handoff.py": 37,
    "test_dk_history.py": 22,
    "test_dk_history_cleared.py": 16,
    "test_dk_history_fields.py": 19,
    "test_dk_history_files.py": 13,
    "test_dk_icon_paths.py": 7,
    "test_dk_job_action.py": 13,
    "test_dk_manifest.py": 42,
    "test_dk_manifest_run.py": 19,
    "test_dk_media_callouts.py": 31,
    "test_dk_notify.py": 15,
    "test_dk_page_bridge.py": 12,
    "test_dk_page_views.py": 9,
    "test_dk_pick_file_flow.py": 10,
    "test_dk_quick_action.py": 37,
    "test_dk_quick_action_icon.py": 17,
    "test_dk_quick_action_menu.py": 5,
    "test_dk_r4_manifest.py": 8,
    "test_dk_r4_regressions.py": 10,
    "test_dk_remove_race.py": 5,
    "test_dk_roles.py": 12,
    "test_dk_running.py": 18,
    "test_dk_running_bounds.py": 12,
    "test_dk_script_line.py": 7,
    "test_dk_secrets_spec.py": 16,
    "test_dk_settings_argv.py": 13,
    "test_dk_settings_spec.py": 39,
    "test_dk_settings_values.py": 20,
    "test_dk_spool.py": 30,
    "test_dk_status.py": 26,
    "test_dk_status_choose_label.py": 3,
    "test_dk_status_live.py": 1,
    "test_dk_stop.py": 17,
    "test_dk_stop_live.py": 1,
    "test_dk_stream.py": 12,
    "test_dk_summary_defaults.py": 9,
    "test_dk_toml_switches.py": 13,
    "test_dk_view_spec.py": 18,
    "test_dk_windows_runtime.py": 12,
    "test_dk_windows_stop_open.py": 12,
}

#: The same floor for the hand-verification sample's own tests under samples/. The sample
#: ships tests beside its scripts, and the tree sweep excludes samples/ as a unit of its
#: own, so this suite is the one that runs them.
_MIN_SAMPLE_TESTS_BY_FILE: dict[str, int] = {
    "test_example_entry.py": 4,
    "test_example_tool.py": 5,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `tests/`, loaded as top-level modules."""
    loader = unittest.TestLoader()
    return loader.discover(str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR))


def _sample_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `samples/`, loaded as top-level modules, as each runs alone."""
    loader = unittest.TestLoader()
    return loader.discover(str(_SAMPLE_DIR), top_level_dir=str(_SAMPLE_DIR))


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
        self.assertIn(str(dock_kit.SRC_DIR), sys.path)
        self.assertEqual(dock_kit.SRC_DIR, _HERE / "src")


class SampleTest(unittest.TestCase):
    """The shipped sample manifest loads, and its sample stdout renders its summary."""

    def test_the_sample_renders_its_summary(self) -> None:
        samples = _HERE / "samples"
        manifest = dk_manifest.load_manifest(samples / "manifest.json")
        stdout = (samples / "stdout.txt").read_text(encoding="utf-8")
        expected = (samples / "summary.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(dk_manifest.render_summary(manifest, stdout, 0), expected)


class SampleSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when samples/ discovery loses a file or falls below a floor."""

    def test_sample_suite_meets_its_per_file_floor(self) -> None:
        found_by_file = _tests_by_module(_sample_suite())
        self.assertEqual(found_by_file.keys(), _MIN_SAMPLE_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_SAMPLE_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found_by_file[filename], floor)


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
    """unittest's hook: run this module's own tests, every grouped suite and the sample's."""
    return unittest.TestSuite([tests, _grouped_suite(), _sample_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
