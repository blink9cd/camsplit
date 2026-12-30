"""Regression tests for setup-models path redaction and temp-dir cleanup."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_DOCK_SRC = _HERE.parent / "src"
_CORE_SRC = _HERE.parent.parent / "src"
sys.path[:0] = [str(_DOCK_SRC), str(_CORE_SRC)]

import cd_setup_models  # noqa: E402 - import follows sys.path bootstrap above
import cs_names  # noqa: E402 - same bootstrap


class _FakeServer:
    """Minimal private-server double recording stop calls."""

    port = 11439

    def __init__(self) -> None:
        self.stopped = 0

    def stop(self) -> None:
        self.stopped += 1


class PullPrivateServerHardeningTests(unittest.TestCase):
    """Path-form redaction and cleanup-error resilience in pull_via_private_server."""

    def test_pull_via_private_server_redacts_relative_and_resolved_symlink_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            real_parent = base / "secret-volume" / "store"
            real_parent.mkdir(parents=True)
            link_parent = base / "link-store"
            try:
                link_parent.symlink_to(real_parent, target_is_directory=True)
            except OSError as error:
                if sys.platform == "win32" and getattr(error, "winerror", None) == 1314:
                    self.skipTest(
                        "directory symlinks require Windows Developer Mode or admin privilege"
                    )
                raise

            rel_models = Path("link-store") / "ollama"
            abs_parent = Path(os.path.abspath(base / "link-store"))
            resolved_target = real_parent / "ollama" / "blobs"
            abs_target = abs_parent / "ollama" / "blobs"

            def _failing_run(
                argv: list[str], *, timeout: float, env: dict[str, str]
            ) -> subprocess.CompletedProcess[str]:
                del timeout, env
                return subprocess.CompletedProcess(
                    argv,
                    1,
                    stdout="",
                    stderr=f"err {resolved_target} and {abs_target} and {real_parent}\n",
                )

            server = _FakeServer()
            old_cwd = os.getcwd()
            try:
                os.chdir(base)
                with mock.patch.object(cs_names, "machine_folders", return_value=()):
                    code, detail = cd_setup_models.pull_via_private_server(
                        rel_models,
                        "qwen2.5vl:3b",
                        start_server=lambda _d, **_kw: server,  # type: ignore[arg-type, return-value]  # test double provides port and stop only
                        run_cmd=_failing_run,
                        find_tool=lambda _name: "/usr/local/bin/ollama",
                    )
                    code_err, detail_err = cd_setup_models.pull_via_private_server(
                        rel_models,
                        "qwen2.5vl:3b",
                        start_server=lambda _d, **_kw: (_ for _ in ()).throw(
                            OSError(13, "denied", str(resolved_target))
                        ),
                        run_cmd=_failing_run,
                        find_tool=lambda _name: "/usr/local/bin/ollama",
                    )
            finally:
                os.chdir(old_cwd)

            self.assertEqual(code, 1)
            self.assertEqual(server.stopped, 1)
            self.assertNotIn("secret-volume", detail)
            self.assertNotIn(str(abs_parent), detail)
            self.assertNotIn(str(real_parent), detail)

            self.assertEqual(code_err, 1)
            self.assertNotIn("secret-volume", detail_err)
            self.assertNotIn(str(real_parent), detail_err)

    def test_pull_via_private_server_ignores_log_tmp_cleanup_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ollama_dir = root / "ollama"
            fake_logs = root / "fake-logs"
            fake_logs.mkdir()
            cleanup_calls = 0

            class _FailingTempDir:
                name = str(fake_logs)

                def cleanup(self) -> None:
                    nonlocal cleanup_calls
                    cleanup_calls += 1
                    raise OSError(13, "busy")

            server = _FakeServer()

            def _ok_run(
                argv: list[str], *, timeout: float, env: dict[str, str]
            ) -> subprocess.CompletedProcess[str]:
                del timeout, env
                return subprocess.CompletedProcess(
                    argv, 0, stdout="success\n", stderr=""
                )

            with mock.patch.object(
                tempfile, "TemporaryDirectory", return_value=_FailingTempDir()
            ):
                code, detail = cd_setup_models.pull_via_private_server(
                    ollama_dir,
                    "qwen2.5vl:3b",
                    start_server=lambda _d, **_kw: server,  # type: ignore[arg-type, return-value]  # test double provides port and stop only
                    run_cmd=_ok_run,
                    find_tool=lambda _name: "/usr/local/bin/ollama",
                )

            self.assertEqual((code, detail), (0, "success"))
            self.assertEqual(server.stopped, 1)
            self.assertEqual(cleanup_calls, 1)


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
