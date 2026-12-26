"""The signed_app library's bootstrap and host helper, and a runner's way into tests/.

A runner that runs only each folder's top-level test file reaches the suites in tests/
only through this file, so `load_tests` below folds every suite there into this module's
run; without it the modules in src/ would be measured with no tests at all.
"""

from __future__ import annotations

import errno
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

_LIBRARY_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_LIBRARY_ROOT))

import signed_app  # noqa: E402 - import follows the sys.path bootstrap above
import app_host  # noqa: E402 - on sys.path once signed_app is imported
import bounded_run  # noqa: E402 - on sys.path once signed_app is imported
import launchd_agent  # noqa: E402 - on sys.path once signed_app is imported
import swgate_signing  # noqa: E402 - on sys.path once signed_app is imported


#: What each file in tests/ must yield, floored per file: "no tests ran" and "every test
#: passed" share an exit code, and one combined floor would let a whole small file go
#: missing while the others' growth covers it. Restated rather than derived, since a
#: floor taken from discovery would compare discovery with itself. The key set is
#: checked too, so a new file arrives unfloored loudly.
_MIN_TESTS_BY_FILE: dict[str, int] = {
    "test_app_bundle.py": 34,
    "test_app_hardening.py": 10,
    "test_app_host.py": 4,
    "test_app_icon.py": 27,
    "test_app_install.py": 21,
    "test_app_location.py": 39,
    "test_app_plist.py": 7,
    "test_app_resources.py": 15,
    "test_app_signable.py": 22,
    "test_app_swap.py": 27,
    "test_sa_notarize.py": 17,
    "test_sa_notarize_hardening.py": 2,
}
#: This module's own tests, exactly: counted apart from the grouped floors, so no growth
#: there can pay for a deleted test here.
_OWN_TESTS = 14


def _grouped_suite(loader: unittest.TestLoader | None = None) -> unittest.TestSuite:
    """Every test in tests/, discovered by walking the directory."""
    suite_dir = _LIBRARY_ROOT / "tests"
    active_loader = loader if loader is not None else unittest.TestLoader()
    return active_loader.discover(
        str(suite_dir), pattern="test_*.py", top_level_dir=str(suite_dir)
    )


def _tests_by_file(suite: unittest.TestSuite) -> dict[str, int]:
    """A (nested) suite's test count per ``<module>.py``, however deep discovery nests it."""
    counts: dict[str, int] = {}
    for item in suite:
        found = (
            _tests_by_file(item)
            if isinstance(item, unittest.TestSuite)
            else {f"{type(item).__module__}.py": 1}
        )
        for name, count in found.items():
            counts[name] = counts.get(name, 0) + count
    return counts


class GroupedSuiteTest(unittest.TestCase):
    """A lost suite in tests/ fails loudly: per file, and through the real load."""

    def test_the_module_load_runs_the_grouped_suites(self) -> None:
        # Through loadTestsFromModule, which honors `load_tests` as a bare run does, so
        # deleting or renaming that hook fails here; a call to `_grouped_suite` would not.
        loaded = _tests_by_file(
            unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
        )
        self.assertEqual(loaded.pop(f"{__name__}.py", 0), _OWN_TESTS)
        self.assertGreaterEqual(
            sum(loaded.values()),
            sum(_MIN_TESTS_BY_FILE.values()),
            "load_tests may be gone: the tests/ suites did not run",
        )

    def test_each_grouped_file_meets_its_floor(self) -> None:
        found = _tests_by_file(_grouped_suite())
        self.assertEqual(found.keys(), _MIN_TESTS_BY_FILE.keys())
        for name, floor in _MIN_TESTS_BY_FILE.items():
            with self.subTest(file=name):
                self.assertGreaterEqual(found[name], floor)

    def test_load_tests_forwards_loader_name_patterns(self) -> None:
        """``unittest -k`` sets ``loader.testNamePatterns`` and must reach tests/."""
        loader = unittest.TestLoader()
        loader.testNamePatterns = ["*test_the_bundle_names*"]
        loaded = _tests_by_file(loader.loadTestsFromModule(sys.modules[__name__]))
        self.assertEqual({"test_app_icon.py": 1}, loaded)


class BootstrapTest(unittest.TestCase):
    """Importing the front module puts this library's src/ folder on sys.path."""

    def test_the_src_folder_is_this_library_s(self) -> None:
        self.assertEqual(signed_app.SRC_DIR, _LIBRARY_ROOT / "src")
        self.assertIn(str(signed_app.SRC_DIR), sys.path)

    def test_the_shared_libraries_it_needs_are_importable(self) -> None:
        for folder, module in signed_app._LIBRARIES:
            with self.subTest(module=module):
                self.assertTrue(
                    any(
                        Path(entry).as_posix().endswith(folder)
                        and Path(entry, f"{module}.py").is_file()
                        for entry in sys.path
                    )
                )

    def test_fresh_interpreter_imports_modules_requiring_atomic_write(self) -> None:
        code = (
            f"import sys; sys.path.insert(0, {str(_LIBRARY_ROOT)!r}); "
            "import signed_app, app_icon, app_location, app_signable, sa_notarize"
        )
        done = bounded_run.run_bounded([sys.executable, "-c", code], timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)


class HostTest(unittest.TestCase):
    """The host seam's one pure helper."""

    def test_tools_speak_untranslated_english_and_ignore_inherited_git_settings(
        self,
    ) -> None:
        inherited = {
            "LANG": "fr_FR.UTF-8",
            "GIT_DIR": "/invented/.git",
            "GIT_WORK_TREE": "/invented",
            "GIT_COMMON_DIR": "/invented/.git",
            "GIT_CEILING_DIRECTORIES": "/invented",
        }
        self.assertEqual(
            app_host.tool_environment(inherited),
            {"LANG": "fr_FR.UTF-8", "LC_ALL": "C"},
        )

    def test_the_tool_environment_is_swift_gate_s_one_git_environment(self) -> None:
        # One definition of git's rules for both libraries, so they cannot drift apart.
        self.assertIs(app_host.tool_environment, swgate_signing.git_environment)

    @unittest.skipIf(sys.platform == "win32", "real_host uses POSIX uid")
    def test_the_real_host_carries_the_fstab_its_app_names(self) -> None:
        # Construction only, with launchctl's handle faked: nothing is installed or read.
        fstab = Path("/opt/fixture/fstab")
        with mock.patch.object(launchd_agent, "real_launchctl"):
            host = app_host.real_host(Path(__file__), fstab=fstab)
        self.assertEqual(host.fstab, fstab)

    def test_app_host_imports_cleanly_on_win32(self) -> None:
        # Re-execute app_host under a patched win32 platform to prove it does not
        # fail at import time off macOS.
        probe = "_app_host_win32_probe"
        mod_spec = importlib.util.spec_from_file_location(
            probe, _LIBRARY_ROOT / "src" / "app_host.py"
        )
        assert mod_spec is not None and mod_spec.loader is not None
        module = importlib.util.module_from_spec(mod_spec)
        sys.modules[probe] = module
        try:
            with mock.patch.object(sys, "platform", "win32"):
                mod_spec.loader.exec_module(module)
        finally:
            sys.modules.pop(probe, None)
        self.assertTrue(hasattr(module, "Host"))

    def test_real_host_refuses_win32(self) -> None:
        with (
            mock.patch.object(app_host.sys, "platform", "win32"),
            self.assertRaises(OSError) as caught,
        ):
            app_host.real_host(Path(__file__), fstab=None)
        self.assertEqual(caught.exception.errno, errno.ENOSYS)

    def test_real_host_refuses_linux(self) -> None:
        with (
            mock.patch.object(app_host.sys, "platform", "linux"),
            self.assertRaises(OSError) as caught,
        ):
            app_host.real_host(Path(__file__), fstab=None)
        self.assertEqual(caught.exception.errno, errno.ENOSYS)

    def test_system_tool_environment_strips_codesign_allocate_and_dyld(self) -> None:
        inherited = {
            "PATH": "/usr/bin:/bin",
            "CODESIGN_ALLOCATE": "/tmp/evil",
            "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
            "dyld_library_path": "/tmp",
            "GIT_DIR": "/tmp/.git",
        }
        cleaned = app_host.system_tool_environment(inherited)
        self.assertEqual(cleaned, {"PATH": "/usr/bin:/bin", "LC_ALL": "C"})

    def test_fake_launchd_supports_enable_disable_and_print_disabled(self) -> None:
        sys.path.insert(0, str(_LIBRARY_ROOT / "tests"))
        import _app_fixtures as fx

        clock = fx.FakeClock()
        fake = fx.FakeLaunchd(clock=clock, log=[])
        ctl = fake.launchctl()
        self.assertFalse(launchd_agent.is_disabled(ctl, "local.invented.a"))
        launchd_agent.disable_agent(ctl, label="local.invented.a", unload=False)
        self.assertTrue(launchd_agent.is_disabled(ctl, "local.invented.a"))
        done = fake.run(
            [launchd_agent.LAUNCHCTL, "enable", f"gui/{fx.UID}/local.invented.a"],
            timeout=1.0,
        )
        self.assertEqual(done.returncode, 0)
        self.assertFalse(launchd_agent.is_disabled(ctl, "local.invented.a"))


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: fold every suite in tests/ in beside this file's own tests."""
    return unittest.TestSuite([tests, _grouped_suite(loader)])


if __name__ == "__main__":
    unittest.main()
