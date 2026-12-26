"""The one entry point that runs the dock's whole suite: every test file in tests/.

Running this file (`python test_dock.py`, or under `python_gate`) runs `load_tests`
below, which discovers every suite in tests/ and folds it into this module's run, so the
modules in src/ are measured against all of them. `check_all` prunes `tests/` by name and
reaches the dock's suites through this file.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Final
from unittest import mock

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
sys.path.insert(0, str(_SUITE_DIR))

import dock_case  # noqa: E402, F401 - in tests/; puts the dock and camsplit on sys.path

import dock  # noqa: E402 - beside this file
from bounded_run import run_bounded  # noqa: E402 - on sys.path once camsplit is imported

#: How long one run of the entry file may take.
RUN_TIMEOUT_SECONDS: Final = 120


def _modules(suite: unittest.TestSuite) -> set[str]:
    """The modules every test in `suite`, however nested, was defined in."""
    found: set[str] = set()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            found |= _modules(item)
        else:
            found.add(type(item).__module__)
    return found


def _type_check_dirs(project: Path, target: Path) -> set[Path]:
    """Return mypy search dirs for *target*: explicit ``mypy_path`` or derived."""
    with (project / "pyproject.toml").open("rb") as stream:
        raw = tomllib.load(stream).get("tool", {}).get("mypy", {}).get("mypy_path")
    if isinstance(raw, list):
        return {
            Path(entry.replace("$MYPY_CONFIG_FILE_DIR", str(project))).resolve()
            for entry in raw
        }
    gate = next(
        (
            ancestor / "utilities" / "python_gate" / "python_gate.py"
            for ancestor in project.resolve().parents[:4]
            if (ancestor / "utilities" / "python_gate" / "python_gate.py").is_file()
        ),
        None,
    )
    assert gate is not None, "no mypy_path declared and utilities/python_gate not found"
    spec = importlib.util.spec_from_file_location("_pg_mypypath", gate)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return {Path(entry).resolve() for entry in module.resolve_mypy_paths(target, ())}


class AggregatorTest(unittest.TestCase):
    """The wiring: this file folds in every suite in tests/, and mypy sees the dock."""

    def test_every_suite_file_is_folded_in(self) -> None:
        loaded = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
        expected = {path.stem for path in _SUITE_DIR.glob("test_*.py")}
        # The record suite also runs a camsplit case it subclasses, defined elsewhere.
        self.assertLessEqual(expected, _modules(loaded))
        self.assertTrue(expected, "no suite file found in tests/")

    def test_the_dock_folders_are_type_checked(self) -> None:
        dirs = _type_check_dirs(_HERE.parent, _HERE)
        for folder in ("dock", "dock/src", "dock/tests", "camsplit_project"):
            self.assertIn((_HERE.parent / folder).resolve(), dirs)


class EntryFileTest(unittest.TestCase):
    """The entry file hands each job command to cd_cli, in-process and as a script."""

    def test_a_job_command_reaches_cd_cli(self) -> None:
        err = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {"HOME": home}),
            redirect_stderr(err),
        ):
            code = dock.main(["show", "--item", "/tapes/a.mp4"])
        self.assertEqual((code, err.getvalue()), (2, "work folder: not set\n"))

    def test_run_as_a_script_it_finds_every_module(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            done = run_bounded(
                [sys.executable, "-I", str(_HERE / "dock.py"), "run", "--help"],
                timeout=RUN_TIMEOUT_SECONDS,
                cwd=home,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--item", done.stdout)

    def test_any_other_argv_reaches_the_kit_as_a_script(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            done = run_bounded(
                [sys.executable, "-I", str(_HERE / "dock.py"), "--mode", "status",
                 "--format", "json"],
                timeout=RUN_TIMEOUT_SECONDS,
                cwd=home,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )  # fmt: skip
        self.assertEqual(done.returncode, 0, done.stderr)
        document = json.loads(done.stdout)
        self.assertEqual(document["display_name"], "Camsplit")

    def test_the_app_install_modes_find_every_library_they_import(self) -> None:
        # Imported only, never run: install-app would build, sign and install the app.
        probe = (
            f"import sys; sys.path.insert(0, {str(_HERE)!r}); import dock, dock_kit;"
            " import dk_app_install, signed_app, launchd_agent, inkscape_locate;"
            " import swgate_signing; print('imported')"
        )
        with tempfile.TemporaryDirectory() as home:
            done = run_bounded(
                [sys.executable, "-I", "-c", probe],
                timeout=RUN_TIMEOUT_SECONDS,
                cwd=home,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "imported")


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: this file's own tests, plus every suite in tests/."""
    tests.addTests(loader.discover(str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR)))
    return tests


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
