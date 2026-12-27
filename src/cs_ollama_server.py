"""A private Ollama server for one categorize run: started on loopback, checked, stopped.

`start` runs `ollama serve` in its own process group with an environment camsplit sets:
OLLAMA_HOST on a free loopback port, OLLAMA_MODELS at the models folder, and
OLLAMA_NO_CLOUD=1, so no hosted model can be reached. Every other OLLAMA_ variable of the
caller's environment is dropped, so a setting meant for the user's own server cannot
reach this one, and a server the user started is never used. `start` polls GET
/api/version until it answers, checking between polls that the process is still alive;
`require_model` checks that GET /api/tags lists the model. `Server.stop` terminates the
server, waits, and then kills its whole process tree, however the server ended: Ollama's
runners share its process group and outlive it. The tree is killed once per Server, so a
repeated stop never signals a pid the system may have reused. Every reason raised names
no folder of the machine, so it may be written into a clip's text record.
"""

from __future__ import annotations

import contextlib
import os
import select
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cs_clip_txt
import cs_names
import cs_ollama_api
import cs_proc
from cs_errors import MissingToolError, ServiceError, UsageError

#: The program and the subcommand that runs its server.
OLLAMA, SERVE = "ollama", "serve"
#: Every environment variable Ollama reads starts with this.
OLLAMA_PREFIX = "OLLAMA_"
#: Proxy environment variables stripped from the server's environment (case-insensitive).
PROXY_VARS = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})
#: Seconds the server is given to answer its first request. Answering loads no model, so
#: this only covers a slow start; the model's own load is the caption request's.
READY_TIMEOUT_S = 120.0
#: Seconds between readiness polls, and the timeout of each poll's and check's request.
POLL_INTERVAL_S = 0.25
PROBE_TIMEOUT_S = 2.0
#: Seconds a terminated server is given to exit before its process tree is killed.
STOP_GRACE_S = 10.0
#: Seconds between non-reaping polls while waiting for a terminated server to exit.
_STOP_POLL_S = 0.05
#: The server's combined output, in the log folder the caller owns.
LOG_NAME = "ollama-serve.log"
#: The characters of the log's end a failure quotes, and the tail bytes read for it.
LOG_TAIL_CHARS = 600
_LOG_TAIL_BYTES = 8 * 1024
#: How Ollama names a model it runs on its hosted service: -cloud, :cloud, or -cloud:.
CLOUD_SUFFIX, CLOUD_TAG, CLOUD_NAME_TAG = "-cloud", ":cloud", "-cloud:"
#: The tag Ollama lists for a model pulled without one.
LATEST_TAG = ":latest"
NOT_INSTALLED = (
    "Ollama is not installed: ollama was not found on PATH or standard install folders"
)
NO_MODELS_FOLDER = (
    "the Ollama models folder was not found; run Setup models in Camsplit, choose "
    "the Ollama models folder in Settings (Models), or pass --ollama-models "
    "(see categorize --help)"
)
NO_MODEL = (
    "the model {model} is not in the Ollama models folder; run Setup models in "
    "Camsplit, pick another caption model in Settings (Transcript and caption), "
    "or pass --caption-model (see categorize --help)"
)


def refuse_cloud(model: str) -> None:
    """UsageError when `model` names a hosted model, which would send frames off the machine."""
    # Ollama's own names are lower case; a name typed otherwise must not slip past.
    name = model.lower()
    if name.endswith(CLOUD_SUFFIX) or CLOUD_TAG in name or CLOUD_NAME_TAG in name:
        raise UsageError(
            f"caption model {model} names a model Ollama runs on its hosted service; "
            "camsplit only uses a model on this machine"
        )


def listed(model: str, names: Sequence[str]) -> bool:
    """True when `names` holds `model`, or `model`:latest for a name given with no tag."""
    return model in names or (":" not in model and model + LATEST_TAG in names)


def free_port() -> int:
    """A loopback TCP port nothing listens on now; the server binds it a moment later."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((cs_ollama_api.LOOPBACK, 0))
        return int(probe.getsockname()[1])


def server_env(base: Mapping[str, str], port: int, models: Path) -> dict[str, str]:
    """`base` with OLLAMA_ and proxy variables dropped, then this server's own settings."""
    env = {
        k: v
        for k, v in base.items()
        if not k.upper().startswith(OLLAMA_PREFIX) and k.upper() not in PROXY_VARS
    }
    env["OLLAMA_HOST"] = f"{cs_ollama_api.LOOPBACK}:{port}"
    env["OLLAMA_MODELS"] = str(models)
    env["OLLAMA_NO_CLOUD"] = "1"
    env["NO_PROXY"] = cs_ollama_api.LOOPBACK
    return env


def _wait_exit_event(  # pragma: no cover - macOS alone; its tests skip elsewhere
    pid: int, grace: float
) -> None:
    """Wait up to `grace` seconds for `pid` to exit, through kqueue, which never reaps it.

    A process that has already exited cannot be watched, which kqueue reports as an event,
    so the wait ends at once. Any other failure ends it too: the caller kills the tree
    next, and losing the grace is better than losing the kill.
    """
    if sys.platform == "darwin":
        watch = select.kevent(
            pid,
            filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
            fflags=select.KQ_NOTE_EXIT,
        )
        with (
            contextlib.suppress(OSError),
            contextlib.closing(select.kqueue()) as queue,
        ):
            queue.control([watch], 1, max(0.0, grace))


def _wait_unreaped(  # pragma: only-on posix
    process: subprocess.Popen[bytes], grace: float
) -> None:
    """Wait up to `grace` seconds for `process` to exit without reaping its pid."""
    # Typeshed marks os.waitid Linux-only, though macOS provides it from Python 3.13.
    waitid = getattr(os, "waitid", None)
    if waitid is None and sys.platform == "darwin":  # pragma: no cover - macOS alone
        _wait_exit_event(process.pid, grace)
        return
    if waitid is None:  # pragma: no cover - Windows, whose pids a handle pins
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=grace)
        return
    p_pid = getattr(os, "P_PID", 0)
    flags = (
        getattr(os, "WEXITED", 0)
        | getattr(os, "WNOWAIT", 0)
        | getattr(os, "WNOHANG", 0)
    )
    deadline = time.monotonic() + grace
    while True:
        try:
            ready = waitid(p_pid, process.pid, flags)
        except (
            ChildProcessError
        ):  # pragma: no cover - process already reaped externally
            return
        if ready is not None:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(_STOP_POLL_S, remaining))


@dataclass(frozen=True)
class Server:
    """A started `ollama serve`: its process, the port it answers on, and its log file."""

    process: subprocess.Popen[bytes]
    port: int
    log: Path
    # Set once the tree has been killed. The server is reaped only afterward, so its pid
    # stays pinned while the tree is signaled, and a later stop never signals it again.
    tree_killed: threading.Event = field(
        default_factory=threading.Event, compare=False, repr=False
    )
    _stop_lock: threading.Lock = field(
        default_factory=threading.Lock, compare=False, repr=False
    )

    def stop(self, grace: float = STOP_GRACE_S) -> None:
        """Terminate the server, wait up to `grace` seconds without reaping, then kill its tree.

        The tree is killed however the server ended: at terminate, past the grace, or
        before `stop` was called. Waiting with WNOWAIT keeps the zombie leader pinning
        its pid until `kill_tree` finishes, so the OS cannot reuse the pid mid-stop.
        The tree is killed once per Server, serialized by `_stop_lock`.
        """
        with self._stop_lock:
            if not self.tree_killed.is_set():
                try:
                    # On Windows, terminate() hard-kills only the leader and detaches
                    # children before taskkill /T can walk them; kill the tree directly.
                    if (
                        sys.platform != "win32" and self.process.returncode is None
                    ):  # pragma: only-on posix
                        self.process.terminate()
                        _wait_unreaped(self.process, grace)
                finally:
                    try:
                        cs_proc.kill_tree(self.process.pid)
                    finally:
                        self.tree_killed.set()
            self.process.wait(timeout=cs_proc.REAP_GRACE_S)


def log_tail(log: Path, hidden: Sequence[Path] = ()) -> str:
    """The end of the server's log on one line; empty when there is no log to read."""
    try:
        with log.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            start_pos = max(0, handle.tell() - _LOG_TAIL_BYTES)
            handle.seek(start_pos)
            raw = handle.read(_LOG_TAIL_BYTES)
    except OSError:
        # The log only adds detail to a failure already being reported.
        return ""
    text = raw.decode("utf-8", errors="replace")
    cut = start_pos > 0 or len(text) > LOG_TAIL_CHARS
    tail = text[-LOG_TAIL_CHARS:]
    if cut:
        all_hidden = (*hidden, *cs_names.machine_folders())
        rest = cs_names.drop_cut_start(tail, all_hidden)
        if rest == tail:
            first, sep, after = rest.partition("\n")
            rest = cs_names.drop_cut_path(first) + sep + after
        tail = rest
    return " ".join(tail.split())


def _not_started(why: str, tail: str, hidden: Sequence[Path]) -> str:
    """Why the server did not start, with its log's end, naming no folder of the machine."""
    text = f"the Ollama server did not start ({why})"
    cleaned = cs_names.hide_machine(f"{text}: {tail}" if tail else text, hidden)
    return cs_clip_txt.escape_controls(cs_names.printable(cleaned))


def _answers(port: int) -> bool:
    """True when the server at `port` answers GET /api/version; False while it does not."""
    try:
        cs_ollama_api.version(port, timeout=PROBE_TIMEOUT_S)
    except ServiceError:
        return False
    return True


def wait_ready(server: Server, timeout: float, hidden: Sequence[Path] = ()) -> None:
    """Poll until the server answers; MissingToolError if it exits or never answers.

    Readiness is an answer to GET /api/version on the server's port while its process is
    still alive. So a program that took the port is not taken for the server once the
    server has exited; while the server still runs, any answer on its port counts.
    """
    deadline = time.monotonic() + timeout
    while True:
        code = server.process.poll()
        if code is not None:
            why = f"it exited {code}"
            raise MissingToolError(
                _not_started(why, log_tail(server.log, hidden), hidden)
            )
        if _answers(server.port) and server.process.poll() is None:
            return
        if time.monotonic() >= deadline:
            why = f"it did not answer within {timeout:g} s"
            raise MissingToolError(
                _not_started(why, log_tail(server.log, hidden), hidden)
            )
        time.sleep(POLL_INTERVAL_S)


def start(
    models: Path, *, log_dir: Path, ready_timeout: float = READY_TIMEOUT_S
) -> Server:
    """A private server over `models`, answering on loopback; MissingToolError if none.

    `log_dir` must exist; the server's output goes to LOG_NAME there. A server that does
    not become ready is stopped before the error is raised.
    """
    ollama = cs_proc.find_tool(OLLAMA)
    if ollama is None:
        raise MissingToolError(NOT_INSTALLED)
    if not models.is_dir():
        raise MissingToolError(NO_MODELS_FOLDER)
    hidden = (*models_hidden(models), log_dir)
    port, log = free_port(), log_dir / LOG_NAME
    server: Server | None = None
    # The server is started inside the try, so an interrupt arriving the moment it is
    # running still stops it.
    try:
        process = _spawn(ollama, server_env(os.environ, port, models), log, hidden)
        server = Server(process, port, log)
        wait_ready(server, ready_timeout, hidden)
    except BaseException as exc:
        if server is not None:
            stop_keeping(server, exc)
        raise
    return server


def _spawn(
    ollama: str, env: Mapping[str, str], log: Path, hidden: Sequence[Path]
) -> subprocess.Popen[bytes]:
    """`ollama serve` in its own process group, writing to `log`; MissingToolError if it cannot."""
    try:
        with open(log, "xb") as out:
            return subprocess.Popen(
                [ollama, SERVE], env=env, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT, start_new_session=True,
            )  # fmt: skip
    except OSError as exc:
        raise MissingToolError(
            _not_started(cs_names.error_text(exc), "", (*hidden, Path(ollama)))
        ) from exc


def stop_keeping(server: Server, error: BaseException) -> None:
    """Stop a server while `error` is on its way out, leaving `error` the one raised.

    `error` says why the server is being stopped early (a start that did not become
    ready, a run that failed); a stop that fails too is added to it as a note, never
    raised in its place. The note names only the failure's type, since its text may name
    a folder of the machine.
    """
    try:
        server.stop()
    # Any failure to stop (a wait past its bound, a tree kill refused) is noted, not raised.
    except Exception as failed:
        error.add_note(f"stopping the server failed too: {type(failed).__name__}")


def models_hidden(models: Path) -> tuple[Path, Path, Path]:
    """The models folder as named, made absolute, and resolved: spellings no reason may hold.

    The folder is commonly a link to another volume, and the server's log, or its error
    answers, may print the folder the link leads to.
    """
    return models, Path(os.path.abspath(models)), models.resolve()


def require_model(port: int, model: str, hidden: Sequence[Path] = ()) -> None:
    """MissingToolError unless the server at `port` lists `model`.

    A refused list's reason quotes Ollama's answer, which can name a file of the models
    folder, so no folder of `hidden`, nor any machine folder, is left in it.
    """
    try:
        names = cs_ollama_api.models(port, timeout=PROBE_TIMEOUT_S)
    except ServiceError as exc:
        why = f"the Ollama server did not list its models ({exc})"
        raise MissingToolError(cs_names.hide_machine(why, hidden)) from exc
    if not listed(model, names):
        raise MissingToolError(NO_MODEL.format(model=model))
