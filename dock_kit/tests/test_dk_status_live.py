"""The status document, live: the sample entry run through a shell prints what the app reads.

The sample's entry script is run by ``/bin/sh`` under a temporary ``HOME``, so the kit's
state folder lands there: it queues the sample album, the drainer runs the real sample
tool in-process through the real streamed seam (notifications go to a recorder, so none
is shown), one more job is queued to wait, and ``--mode status --format json`` is read
back through the shell. Its shape is compared with the Dock app's own decoding fixtures,
``app/Tests/DockCoreTests/Fixtures``: the same keys at every level the app reads, and the
same JSON kind for every value both hold.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from bounded_run import run_bounded  # noqa: E402 - on sys.path once _dk_seams is
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
from _dk_shape import (  # noqa: E402 - beside this file
    app_fixture,
    assert_same_action_shape,
    assert_same_shape,
    fixture_action,
)

_KIT = Path(__file__).resolve().parent.parent
_SAMPLES = _KIT / "samples"
_SHELL = "/bin/sh"
#: How long one run of the entry script may take.
_RUN_SECONDS = 60

if shutil.which(_SHELL) is None:  # pragma: no cover - every POSIX host has it
    raise unittest.SkipTest(f"no {_SHELL} here")


class StatusLiveTest(unittest.TestCase):
    """The entry, through the shell, prints a document of the app's fixtures' shape."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.manifest = dk_manifest.load_manifest(_SAMPLES / "manifest.json")
        self.state = dk_spool.state_dir(self.manifest.name, self.home)

    def album(self, name: str) -> Path:
        """A sample album under the temporary home: two files and a subfolder."""
        folder = self.home / name
        (folder / "Extras").mkdir(parents=True)
        for file in ("one.txt", "two.txt"):
            (folder / file).write_bytes(b"x")
        return folder

    def shell(self, *argv: str) -> str:
        """Run the sample entry through the shell with *argv*; its stdout, exit 0 checked."""
        env = {**os.environ, "HOME": str(self.home)}
        # Each argument reaches the entry as one argv part: "$@", never pasted text.
        command = [
            _SHELL,
            "-c",
            '"$@"',
            "sh",
            sys.executable,
            str(_SAMPLES / "example_entry.py"),
        ]
        done = run_bounded([*command, *argv], timeout=_RUN_SECONDS, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return str(done.stdout)

    def drain_quietly(self) -> None:
        """Drain through the real streamed seam, notifications to a recorder."""

        def record(argv: Sequence[str]) -> int:
            return 0

        seams = dk_drain.Seams(
            run_item=dk_drain.real_run_item,
            notify=record,
            clock_ns=time.time_ns,
            now_iso=dk_drain.utc_now_iso,
        )
        dk_drain.drain_records(self.manifest, self.state, sys.executable, seams)

    def test_the_document_has_the_fixtures_shape(self) -> None:
        self.shell("--mode", "enqueue", "--items", str(self.album("Ran")))
        self.drain_quietly()
        self.shell("--mode", "enqueue", "--items", str(self.album("Waits")))
        document = json.loads(self.shell("--mode", "status", "--format", "json"))
        history_fixture = app_fixture("status-history.json")
        running_fixture = app_fixture("status-running.json")
        assert_same_shape(self, document, running_fixture)
        (waiting,) = document["waiting"]
        assert_same_shape(
            self, waiting, app_fixture("status-waiting.json")["waiting"][0]
        )
        (ran,) = document["history"]
        assert_same_shape(self, ran, history_fixture["history"][0])
        self.assertEqual(ran["record"].split("/")[0], ".example")
        self.assertTrue((self.home / "Ran" / ran["record"]).is_file())
        # Each action against the fixture's of the same name, inside its offer rule, its
        # causes and its pictures too.
        for action in document["actions"]:
            theirs = fixture_action(action["name"], history_fixture)
            assert_same_action_shape(self, action, theirs)
        # The running fixture's tracks carry overrides, reasons and notes; the history
        # fixture's are the plain spec the app's older decoding tests read.
        assert_same_shape(self, document["tracks"], running_fixture["tracks"])
        self.assertIsNone(document["running"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
