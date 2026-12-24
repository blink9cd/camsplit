"""A stand-in `camsplit.py` for the dock suites, driven by environment variables.

Run as `python fake_camsplit.py <command> [options...]`. It appends its argv as one JSON
line to the file `FAKE_CAMSPLIT_LOG` names, so a suite can tell which commands ran and
with what. Then it reads its script for that command from `FAKE_CAMSPLIT_<COMMAND>` (the
command upper-cased), a JSON object whose keys are all optional:

- `files`: path to text; each is written first, its folder made as needed.
- `stdout`, `stderr`: lines to print, in order, each flushed as it is printed.
- `interrupt`: when true, wait a moment, send SIGINT to the parent (the job runner), as the kit's Stop
  does to the whole process group, then sleep `sleep` seconds and exit 130.
- `close_stdout`: when true, close stdout after printing and sleep `sleep` seconds before
  exiting, as a program that lingers after its output ends.
- `exit`: the exit code, 0 by default.

No real camsplit code runs and nothing outside the paths named is touched.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

#: The environment variable naming the call log, and the prefix of each script's.
LOG_VARIABLE: Final = "FAKE_CAMSPLIT_LOG"
SCRIPT_PREFIX: Final = "FAKE_CAMSPLIT_"
#: The exit code of a program stopped with Ctrl-C.
INTERRUPTED: Final = 130
#: How long the fake waits before it sends Stop's SIGINT.
SETTLE_SECONDS: Final = 0.2


def script_variable(command: str) -> str:
    """The environment variable holding *command*'s script."""
    return SCRIPT_PREFIX + command.upper()


def _log(argv: Sequence[str]) -> None:
    """Append *argv* as one JSON line to the call log, when one is named."""
    log = os.environ.get(LOG_VARIABLE)
    if log:
        with Path(log).open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(list(argv)) + "\n")


def _write_files(files: Mapping[str, str]) -> None:
    """Write each file of *files*, making its folder first."""
    for name, text in files.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _print_lines(lines: Sequence[str], stream: TextIO) -> None:
    """Print each of *lines* to *stream*, flushed as it goes."""
    for line in lines:
        print(line, file=stream, flush=True)


def main(argv: Sequence[str]) -> int:
    """Act out the script for `argv[0]`, the command; return its exit code."""
    _log(argv)
    script = json.loads(os.environ.get(script_variable(argv[0]), "{}"))
    _write_files(script.get("files", {}))
    _print_lines(script.get("stdout", []), sys.stdout)
    _print_lines(script.get("stderr", []), sys.stderr)
    pause = float(script.get("sleep", 0))
    if script.get("interrupt"):
        # Let the runner relay what was printed and wait on the next line first.
        time.sleep(SETTLE_SECONDS)
        os.kill(os.getppid(), signal.SIGINT)
        time.sleep(pause)
        return INTERRUPTED
    if script.get("close_stdout"):
        # The descriptor itself: closing sys.stdout leaves a standard stream's open.
        os.close(sys.stdout.fileno())
        time.sleep(pause)
    return int(script.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
