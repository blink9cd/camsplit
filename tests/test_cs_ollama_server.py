"""Tests for cs_ollama_server: start, readiness, the model check, and stop.

Every server here is a fake `ollama` on a PATH holding nothing else (`_fakes`): a small
Python HTTP server that answers /api/version and /api/tags on the OLLAMA_HOST it is
given, and notes its environment and arguments beside itself. CS_FAKE_OLLAMA picks how
it behaves; no test reaches a real Ollama.
"""

from __future__ import annotations

import errno
import json
import os
import socket
import subprocess
import signal
import sys
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_ollama_api  # noqa: E402 - import follows the sys.path bootstrap above
import cs_ollama_server  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from _fakes import FakeToolsCase  # noqa: E402 - same bootstrap
from _ollama_double import OllamaDouble  # noqa: E402 - same bootstrap
from cs_errors import MissingToolError, ServiceError, UsageError  # noqa: E402 - same bootstrap
from cs_ollama_server import Server  # noqa: E402 - same bootstrap

#: A fake `ollama serve`. Modes: serve (answers), die (exits 1 at once), silent (never
#: answers), stubborn (answers, and ignores SIGTERM), family (answers, and first starts a
#: child in its own process group, as Ollama starts a runner, noting the child's pid; on
#: SIGTERM the fake exits and the child runs on).
FAKE_OLLAMA = """
import http.server, json, os, signal, subprocess, sys, time
from pathlib import Path

here = Path(sys.argv[0]).resolve().parent
noted = {k: v for k, v in os.environ.items() if k.startswith("OLLAMA_")}
(here / "ollama.env.json").write_text(json.dumps(noted), encoding="utf-8")
(here / "ollama.argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
mode = os.environ.get("CS_FAKE_OLLAMA", "serve")
print("models at " + os.environ.get("OLLAMA_MODELS", ""), flush=True)
print("models in " + str(Path(os.environ.get("OLLAMA_MODELS", "")).resolve()), flush=True)
if mode == "die":
    print("Error: listen tcp: bind: address already in use", flush=True)
    sys.exit(1)
if mode == "silent":
    time.sleep(600)
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode == "family":
    runner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    (here / "ollama.runner.json").write_text(json.dumps(runner.pid), encoding="utf-8")
names = json.loads(os.environ.get("CS_FAKE_OLLAMA_MODELS", "[]"))
answers = {
    "/api/version": {"version": "0.0.0"},
    "/api/tags": {"models": [{"name": n} for n in names]},
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(answers.get(self.path, {})).encode()
        self.send_response(200 if self.path in answers else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


host, port = os.environ["OLLAMA_HOST"].rsplit(":", 1)
http.server.HTTPServer((host, int(port)), Handler).serve_forever()
"""
MODELS = ["qwen2.5vl:3b", "llava:latest"]
#: Seconds a killed process is given to be gone, and the interval it is polled at.
GONE_TIMEOUT_S, GONE_POLL_S = 10.0, 0.05


class PureTests(unittest.TestCase):
    def test_a_hosted_model_name_is_refused(self) -> None:
        names = (
            "gpt-oss:120b-cloud",
            "qwen3-vl:cloud",
            "x:cloud-big",
            "x:CLOUD",
            "y:7b-Cloud",
            "foo-cloud:latest",
            "FOO-CLOUD:3b",
        )
        for name in names:
            with self.subTest(name=name), self.assertRaises(UsageError) as caught:
                cs_ollama_server.refuse_cloud(name)
            self.assertIn("hosted", str(caught.exception))

    def test_a_local_model_name_is_accepted(self) -> None:
        # Called through a callable typed to return object, so the check that it
        # returns None type-checks: a function typed -> None may not be used as a value.
        refuse: Callable[[str], object] = cs_ollama_server.refuse_cloud
        for name in ("qwen2.5vl:3b", "llava", "cloudy-vision:7b"):
            with self.subTest(name=name):
                self.assertIsNone(refuse(name))

    def test_a_model_is_listed_by_its_name_or_as_latest(self) -> None:
        self.assertTrue(cs_ollama_server.listed("qwen2.5vl:3b", MODELS))
        self.assertTrue(cs_ollama_server.listed("llava", MODELS))
        self.assertFalse(cs_ollama_server.listed("qwen2.5vl", MODELS))
        self.assertFalse(cs_ollama_server.listed("llava:7b", MODELS))

    def test_a_free_port_is_a_loopback_port_nothing_holds(self) -> None:
        port = cs_ollama_server.free_port()
        self.assertTrue(0 < port <= cs_ollama_api.MAX_PORT)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
            again.bind(("127.0.0.1", port))

    def test_the_server_env_drops_ollama_and_proxy_vars_and_sets_four(self) -> None:
        base = {
            "PATH": "p", "HOME": "h", "OLLAMA_ORIGINS": "*",
            "OLLAMA_HOST": "0.0.0.0:11434", "ollama_debug": "1",
            "HTTP_PROXY": "http://192.0.2.1:80", "https_proxy": "http://192.0.2.1:443",
            "ALL_PROXY": "socks5://192.0.2.1:1080", "no_proxy": "",
        }  # fmt: skip
        env = cs_ollama_server.server_env(base, 5000, Path("m") / "ollama")
        self.assertEqual(
            env,
            {
                "PATH": "p", "HOME": "h", "OLLAMA_HOST": "127.0.0.1:5000",
                "OLLAMA_MODELS": str(Path("m") / "ollama"), "OLLAMA_NO_CLOUD": "1",
                "NO_PROXY": "127.0.0.1",
            },
        )  # fmt: skip


class ServerCase(FakeToolsCase):
    def setUp(self) -> None:
        super().setUp()
        self._fake("ollama", FAKE_OLLAMA)
        self.models = self.tmp / "models" / "ollama"
        self.models.mkdir(parents=True)
        self.logs = self.tmp / "logs"
        self.logs.mkdir()
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "OLLAMA_ORIGINS": "*",
                    "OLLAMA_HOST": "0.0.0.0:11434",
                    "CS_FAKE_OLLAMA_MODELS": json.dumps(MODELS),
                },
            )  # fmt: skip
        )

    def start(self, mode: str = "serve", ready_timeout: float = 30.0) -> Server:
        with mock.patch.dict(os.environ, {"CS_FAKE_OLLAMA": mode}):
            server = cs_ollama_server.start(
                self.models, log_dir=self.logs, ready_timeout=ready_timeout
            )
        self.addCleanup(server.stop)
        return server

    def refused(self, mode: str, ready_timeout: float = 30.0) -> tuple[str, list[Any]]:
        """The start's MissingToolError message, and every process it started."""
        started: list[Any] = []
        real = subprocess.Popen

        def spy(*args: Any, **kwargs: Any) -> Any:
            started.append(real(*args, **kwargs))
            return started[-1]

        with (
            mock.patch.object(cs_ollama_server.subprocess, "Popen", side_effect=spy),
            mock.patch.dict(os.environ, {"CS_FAKE_OLLAMA": mode}),
            self.assertRaises(MissingToolError) as caught,
        ):
            cs_ollama_server.start(
                self.models, log_dir=self.logs, ready_timeout=ready_timeout
            )
        return str(caught.exception), started

    def noted(self, name: str) -> Any:
        return json.loads((self.bin / f"ollama.{name}.json").read_text("utf-8"))

    def runner_of(self) -> int:
        """The pid of the child a `family` server started, killed at cleanup if it lives."""
        pid = int(self.noted("runner"))
        self.addCleanup(_kill_if_alive, pid)
        return pid


def _kill_if_alive(pid: int) -> None:
    """Kill `pid` if it still runs, so a failing test leaves no process behind.

    SIGTERM, not SIGKILL: the fake's runner keeps the default handler, so SIGTERM ends
    it, and SIGTERM is defined on every platform the suite is type-checked for.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return


def _gone(pid: int) -> bool:
    """Poll until no process has `pid`; False if one still does after GONE_TIMEOUT_S.

    A killed orphan is reaped by the system's first process, not here, so its pid stays
    listed for a moment after the kill.
    """
    deadline = time.monotonic() + GONE_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(GONE_POLL_S)
    return False


class StartTests(ServerCase):
    def test_a_started_server_answers_on_loopback_under_its_own_settings(self) -> None:
        server = self.start()
        self.assertEqual(cs_ollama_api.version(server.port, timeout=5.0), "0.0.0")
        self.assertEqual(self.noted("argv"), ["serve"])
        self.assertEqual(
            self.noted("env"),
            {"OLLAMA_HOST": f"127.0.0.1:{server.port}",
             "OLLAMA_MODELS": str(self.models), "OLLAMA_NO_CLOUD": "1"},
        )  # fmt: skip
        self.assertEqual(server.log, self.logs / cs_ollama_server.LOG_NAME)

    def test_stop_ends_the_server(self) -> None:
        server = self.start()
        server.stop()
        self.assertIsNotNone(server.process.poll())
        with self.assertRaises(ServiceError):
            cs_ollama_api.version(server.port, timeout=2.0)
        server.stop()  # a second stop of an ended server is harmless

    def test_stop_kills_tree_before_reaping_process(self) -> None:
        server = self.start()
        reaped_at_kill: list[int | None] = []
        real_kill = cs_proc.kill_tree

        def spy_kill(pid: int) -> None:
            reaped_at_kill.append(server.process.returncode)
            real_kill(pid)

        with mock.patch.object(
            cs_ollama_server.cs_proc, "kill_tree", side_effect=spy_kill
        ):
            server.stop()
        self.assertEqual(reaped_at_kill, [None])
        self.assertIsNotNone(server.process.returncode)

    def test_log_tail_drops_truncated_path_and_escapes_controls(self) -> None:
        log = self.logs / "cut.log"
        secret = Path("/Volumes/secret-user-disk/models/ollama")
        prefix = "a" * (cs_ollama_server.LOG_TAIL_CHARS + 50)
        log.write_bytes(f"{prefix}{secret}/blobs\nError: \x1b[31mfail\u202e\n".encode())
        msg = cs_ollama_server._not_started(
            "it exited 1", cs_ollama_server.log_tail(log, (secret,)), (secret,)
        )
        self.assertNotIn("secret-user-disk", msg)
        self.assertNotIn("\x1b", msg)
        self.assertNotIn("\u202e", msg)
        self.assertIn("Error:", msg)
        rest = "x" * (cs_ollama_server.LOG_TAIL_CHARS - 12)
        log.write_bytes(f"lead {secret}/{rest}".encode())
        tail = cs_ollama_server.log_tail(log, (secret,))
        self.assertNotIn("secret-user-disk", tail)
        self.assertNotIn("ollama/", tail)

    def test_spawn_hides_ollama_binary_path_on_oserror(self) -> None:
        fake_bin = str(self.bin / "ollama")
        with (
            mock.patch.object(
                cs_ollama_server.subprocess,
                "Popen",
                side_effect=OSError(errno.ENOEXEC, "Exec format error", fake_bin),
            ),
            self.assertRaises(MissingToolError) as caught,
        ):
            cs_ollama_server.start(self.models, log_dir=self.logs)
        self.assertNotIn(str(self.bin), str(caught.exception))

    def test_a_second_stop_never_signals_the_reaped_pid_again(self) -> None:
        server = self.start()
        with mock.patch.object(
            cs_ollama_server.cs_proc, "kill_tree", wraps=cs_proc.kill_tree
        ) as kill:
            server.stop()
            server.stop()
        kill.assert_called_once_with(server.process.pid)

    @unittest.skipIf(sys.platform == "win32", "Windows terminates without a signal")
    def test_a_server_ignoring_terminate_is_killed_with_its_tree(self) -> None:
        server = self.start("stubborn")
        with mock.patch.object(
            cs_ollama_server.cs_proc, "kill_tree", wraps=cs_proc.kill_tree
        ) as kill:
            server.stop(grace=0.2)
        kill.assert_called_once_with(server.process.pid)
        self.assertIsNotNone(server.process.poll())

    @unittest.skipIf(sys.platform == "win32", "process groups are POSIX")
    def test_a_server_that_exits_at_terminate_has_its_runner_killed(self) -> None:
        server = self.start("family")
        runner = self.runner_of()
        server.stop()
        self.assertIsNotNone(server.process.poll())
        self.assertTrue(_gone(runner), "the runner outlived the server's stop")

    @unittest.skipIf(sys.platform == "win32", "process groups are POSIX")
    def test_a_server_that_already_exited_has_its_runner_killed(self) -> None:
        server = self.start("family")
        runner = self.runner_of()
        server.process.terminate()
        server.process.wait(timeout=GONE_TIMEOUT_S)
        server.stop()
        self.assertTrue(_gone(runner), "the runner outlived the server's stop")

    def test_without_ollama_on_path_it_is_not_installed(self) -> None:
        self._remove_fake("ollama")
        with self.assertRaises(MissingToolError) as caught:
            cs_ollama_server.start(self.models, log_dir=self.logs)
        self.assertEqual(str(caught.exception), cs_ollama_server.NOT_INSTALLED)
        self.assertEqual(caught.exception.exit_code, 2)

    def test_without_the_models_folder_nothing_starts(self) -> None:
        self.models.rmdir()
        message, started = self.refused("serve")
        self.assertEqual(message, cs_ollama_server.NO_MODELS_FOLDER)
        self.assertEqual(started, [])

    def test_a_server_that_exits_is_reported_with_its_log_naming_no_folder(
        self,
    ) -> None:
        message, started = self.refused("die")
        self.assertTrue(
            message.startswith("the Ollama server did not start (it exited 1): "),
            message,
        )
        self.assertIn("address already in use", message)
        self.assertNotIn(str(self.models), message)
        self.assertNotIn(str(self.tmp), message)
        self.assertIsNotNone(started[0].poll())

    @unittest.skipIf(sys.platform == "win32", "a folder link needs a privilege there")
    def test_a_linked_models_folder_is_hidden_as_named_and_as_resolved(self) -> None:
        # The models folder is commonly a link to another volume, and the server's log
        # may print the folder it resolves to. The machine's own folders are set aside
        # here, so only the start's own hiding keeps the target out of the message.
        target = self.tmp / "volume" / "ollama-models"
        target.mkdir(parents=True)
        self.models.rmdir()
        self.models.symlink_to(target, target_is_directory=True)
        nowhere = (Path(os.sep) / "nowhere-a", Path(os.sep) / "nowhere-b")
        with mock.patch.object(
            cs_ollama_server.cs_names, "machine_folders", return_value=nowhere
        ):
            message, _started = self.refused("die")
        self.assertIn("address already in use", message)
        self.assertIn("models in ", message)
        for folder in (self.models, target, target.resolve()):
            self.assertNotIn(str(folder), message)

    def test_a_server_that_never_answers_is_stopped(self) -> None:
        message, started = self.refused("silent", ready_timeout=0.5)
        self.assertIn("did not start (it did not answer within 0.5 s)", message)
        self.assertIsNotNone(started[0].poll())

    def test_a_stop_that_fails_after_a_failed_start_keeps_the_start_error(
        self,
    ) -> None:
        overdue = subprocess.TimeoutExpired(cs_ollama_server.OLLAMA, 5.0)
        with mock.patch.object(Server, "stop", side_effect=overdue) as stop:
            message, started = self.refused("die")
        stop.assert_called_once_with()
        self.assertIn("did not start (it exited 1)", message)
        started[0].wait(timeout=GONE_TIMEOUT_S)

    def test_a_failed_stop_is_noted_on_the_start_error(self) -> None:
        error = MissingToolError("the Ollama server did not start (it exited 1)")
        server = mock.Mock(spec=Server)
        server.stop.side_effect = subprocess.TimeoutExpired(
            cs_ollama_server.OLLAMA, 5.0
        )
        cs_ollama_server.stop_keeping(server, error)
        self.assertEqual(
            error.__notes__, ["stopping the server failed too: TimeoutExpired"]
        )

    def test_a_program_that_cannot_run_did_not_start(self) -> None:
        with (
            mock.patch.object(
                cs_ollama_server.subprocess, "Popen",
                side_effect=OSError(errno.ENOEXEC, "Exec format error"),
            ),
            self.assertRaises(MissingToolError) as caught,
        ):  # fmt: skip
            cs_ollama_server.start(self.models, log_dir=self.logs)
        self.assertIn(
            "did not start ([Errno 8] Exec format error)", str(caught.exception)
        )

    def test_an_answer_once_the_server_has_exited_is_never_ready(self) -> None:
        process = mock.Mock(spec=subprocess.Popen)
        process.poll.side_effect = [None, 1, 1]
        server = Server(process, 1, self.logs / "absent.log")
        with (
            mock.patch.object(cs_ollama_server, "_answers", return_value=True),
            self.assertRaises(MissingToolError) as caught,
        ):
            cs_ollama_server.wait_ready(server, 30.0)
        self.assertEqual(
            str(caught.exception), "the Ollama server did not start (it exited 1)"
        )


class RequireModelTests(ServerCase):
    def test_a_listed_model_passes_by_name_or_as_latest(self) -> None:
        server = self.start()
        cs_ollama_server.require_model(server.port, "qwen2.5vl:3b")
        cs_ollama_server.require_model(server.port, "llava")

    def test_a_model_not_listed_is_named(self) -> None:
        server = self.start()
        with self.assertRaises(MissingToolError) as caught:
            cs_ollama_server.require_model(server.port, "moondream:1.8b")
        self.assertEqual(
            str(caught.exception),
            cs_ollama_server.NO_MODEL.format(model="moondream:1.8b"),
        )

    def test_a_server_that_does_not_list_its_models_is_reported(self) -> None:
        server = self.start()
        server.stop()
        with self.assertRaisesRegex(
            MissingToolError, "the Ollama server did not list its models"
        ):
            cs_ollama_server.require_model(server.port, "qwen2.5vl:3b")


class RequireModelErrorTextTests(FakeToolsCase):
    """A refused model list's reason, which quotes Ollama's answer, names no models folder."""

    CARD = Path(os.path.abspath("/Volumes/camsplit-test-card/models/ollama"))

    def reason(self, hidden: tuple[Path, ...]) -> str:
        """The refusal when /api/tags answers HTTP 500 quoting a file under CARD."""
        with OllamaDouble() as double:
            double.answer(
                "/api/tags",
                {"error": f"read {self.CARD / 'manifests'}: permission denied"},
                status=500,
            )
            with self.assertRaises(MissingToolError) as caught:
                cs_ollama_server.require_model(double.port, "qwen2.5vl:3b", hidden)
        return str(caught.exception)

    def expected(self) -> str:
        return (
            "the Ollama server did not list its models (Ollama answered /api/tags "
            'with HTTP 500: {"error": "read manifests: permission denied"})'
        )

    def test_a_models_folder_off_home_and_tmp_is_cut_from_the_reason(self) -> None:
        reason = self.reason((self.CARD, self.CARD.resolve()))
        self.assertNotIn(str(self.CARD), reason)
        self.assertEqual(reason, self.expected())

    def test_a_linked_models_folder_is_cut_as_resolved_too(self) -> None:
        link = self.tmp / "models"
        link.symlink_to(self.CARD, target_is_directory=True)
        reason = self.reason((link, link.resolve()))
        self.assertNotIn(str(self.CARD), reason)
        self.assertEqual(reason, self.expected())


if __name__ == "__main__":
    unittest.main()
