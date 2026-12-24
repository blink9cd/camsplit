"""dock_kit.main with --via-app: queue, then bring the installed app forward, then drain.

No test here runs ``/usr/bin/open``, a tool or ``osascript``: the notify seam, which
``open`` runs through too, and the tool seam are recorders sharing one event list, so
the order of queueing, showing and running is read from it. The installed app is a fake
``.app`` folder under the temporary home (see ``test_dk_app_open``).
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import APP, write_icons  # noqa: E402 - shared Phase 2 sections
from _dk_seams import (  # noqa: E402 - puts the kit and its siblings on sys.path
    FakeTool,
    counting_clock,
    counting_iso,
    write_manifest,
)
from test_dk_app_open import (  # noqa: E402 - the fake app
    SCHEME,
    install_fake_app,
    link_check_fails,
)
from test_dk_cli import CliCase  # noqa: E402 - the CLI suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

_OPEN = "/usr/bin/open"


class EventNotifier:
    """The notify seam: records each argv as an event, with the queue as ``open`` saw it.

    ``open`` exits *open_code*; every other argv (a notification) exits 0.
    """

    def __init__(self, events: list[tuple[str, list[str]]], state: Path) -> None:
        self.events = events
        self.state = state
        self.open_code = 0
        #: The pending job file names at the moment ``open`` ran.
        self.pending_at_open: list[str] = []

    def __call__(self, argv: Sequence[str]) -> int:
        self.events.append(("run", list(argv)))
        if argv[0] != _OPEN:
            return 0
        self.pending_at_open = dk_spool.pending_names(self.state)
        return self.open_code


class ViaAppCase(CliCase):
    """The CLI case with an app section, the fake app installed, and one event list."""

    def setUp(self) -> None:
        super().setUp()
        folder = self.home / "tool" / "app-dock"
        write_icons(folder)
        self.manifest_path = write_manifest(folder, app=APP)
        self.events: list[tuple[str, list[str]]] = []
        self.notifier_events = EventNotifier(self.events, self.kit_state)
        self.tool = FakeTool(
            during=lambda argv: self.events.append(("tool", list(argv)))
        )

    def via_app(self, *items: Path) -> int:
        """Run enqueue-and-drain --via-app on *items* with the event-recording seams."""
        return self.run_cli(
            "--mode",
            "enqueue-and-drain",
            "--via-app",
            "--items",
            *(str(item) for item in items),
            seams=self.seams(),
        )

    def seams(self) -> dk_drain.Seams:
        """The fake tool and the event-recording notify seam, with fake clocks."""
        return dk_drain.Seams(
            run_item=self.tool,
            notify=self.notifier_events,
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )

    def open_calls(self) -> list[list[str]]:
        """Every ``open`` argv the seam saw."""
        return [
            argv for kind, argv in self.events if argv[0] == _OPEN and kind == "run"
        ]


class ViaAppTest(ViaAppCase):
    """With the app installed, it is shown the first queued job before the drain."""

    def test_via_app_queues_then_shows_then_drains(self) -> None:
        install_fake_app(self.home, self.kit_state)
        album = self.item("Album")
        self.assertEqual(self.via_app(album), 0)
        (record,) = self.history()
        url = f"{SCHEME}://show/{record.job_id}"
        self.assertEqual(self.open_calls(), [[_OPEN, url]])
        self.assertEqual(len(self.notifier_events.pending_at_open), 1)
        self.assertIn(record.job_id, self.notifier_events.pending_at_open[0])
        kinds = [kind if argv[0] != _OPEN else "open" for kind, argv in self.events]
        self.assertLess(kinds.index("open"), kinds.index("tool"))
        self.assertEqual(Path(record.item).name, "Album")

    def test_only_the_first_job_is_shown(self) -> None:
        install_fake_app(self.home, self.kit_state)
        self.assertEqual(self.via_app(self.item("One"), self.item("Two")), 0)
        first = self.history()[0]
        self.assertEqual(
            self.open_calls(), [[_OPEN, f"{SCHEME}://show/{first.job_id}"]]
        )
        self.assertEqual(len(self.history()), 2)

    def test_via_app_still_notifies_a_refused_item(self) -> None:
        install_fake_app(self.home, self.kit_state)
        stray = self.items / "notes.txt"
        stray.write_text("x", encoding="utf-8", newline="\n")
        album = self.item("Album")
        self.assertEqual(self.via_app(stray, album), 1)
        posted = [argv[-2:] for kind, argv in self.events if argv[0] != _OPEN]
        refusal = ["notes.txt", "refused: this tool takes folders, not files"]
        self.assertIn(refusal, posted)
        (record,) = self.history()
        self.assertEqual(
            self.open_calls(), [[_OPEN, f"{SCHEME}://show/{record.job_id}"]]
        )

    def test_via_app_drains_when_open_fails(self) -> None:
        install_fake_app(self.home, self.kit_state)
        self.notifier_events.open_code = 1
        self.assertEqual(self.via_app(self.item("Album")), 0)
        self.assertEqual(len(self.open_calls()), 1)
        self.assertEqual(self.tool.items(), ["Album"])
        self.assertEqual(len(self.history()), 1)
        self.assertIn("could not open the app on", self.err)

    def test_via_app_without_the_app_opens_nothing(self) -> None:
        self.assertEqual(self.via_app(self.item("Album")), 0)
        self.assertEqual(self.open_calls(), [])
        self.assertEqual(self.tool.items(), ["Album"])
        self.assertEqual(len(self.history()), 1)
        self.assertNotIn("could not open", self.err)

    def test_via_app_drains_when_the_link_check_raises(self) -> None:
        bundle = install_fake_app(self.home, self.kit_state)
        with link_check_fails(bundle):
            self.assertEqual(self.via_app(self.item("Album")), 0)
        self.assertEqual(self.open_calls(), [])
        self.assertEqual(self.tool.items(), ["Album"])
        self.assertEqual(len(self.history()), 1)

    def test_via_app_with_nothing_queued_opens_nothing(self) -> None:
        install_fake_app(self.home, self.kit_state)
        stray = self.items / "notes.txt"
        stray.write_text("x", encoding="utf-8", newline="\n")
        self.assertEqual(self.via_app(stray), 1)
        self.assertEqual(self.open_calls(), [])

    def test_without_via_app_the_app_is_not_shown(self) -> None:
        install_fake_app(self.home, self.kit_state)
        album = str(self.item("Album"))
        argv = ("--mode", "enqueue-and-drain", "--items", album)
        code = self.run_cli(*argv, seams=self.seams())
        self.assertEqual(code, 0)
        self.assertEqual(self.open_calls(), [])


class ViaAppUsageTest(ViaAppCase):
    """--via-app goes with enqueue-and-drain only."""

    def test_via_app_outside_enqueue_and_drain_is_a_usage_error(self) -> None:
        album = str(self.item("Album"))
        for argv in (
            ("--mode", "drain", "--via-app"),
            ("--mode", "enqueue", "--via-app", "--items", album),
        ):
            with self.subTest(argv=argv):
                err = self.usage_error(*argv)
                self.assertIn("--via-app works only with --mode enqueue-and-drain", err)
