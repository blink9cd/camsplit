"""dk_handoff: each result goes to the installed app, or to osascript when it cannot.

No test here runs `open` or `osascript`: every `announce` call gets a recording runner,
and the drainer case runs with the fake seams of ``_dk_seams``. The app's two files are
written under a temporary state folder, and the bundle is a temporary folder.
"""

from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
import unittest
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import APP as APP_SECTION, write_icons  # noqa: E402 - shared sections
from _dk_seams import COUNTS_SUMMARY, load_manifest  # noqa: E402 - puts the kit on sys.path
from _dk_state import StateCase  # noqa: E402 - the temporary state folder
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_handoff  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_notify  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

#: A job id as the spool makes them.
JOB_ID = "00000000000000001000-0123abcd"
SCHEME = "lyricstool-dock"
#: The bundle id the sample manifest's app is installed under.
KIT_BUNDLE_ID = "local.dockkit.lyricstool"
URL = f"{SCHEME}://finished/{JOB_ID}"
TITLE = "Album One"
MESSAGE = "2 got lyrics"
#: The summary a stranded job is recorded and announced with.
STOPPED_SUMMARY = "stopped before it finished"


class Recorder:
    """A fake runner: records each argv and answers each in turn from *answers*.

    An answer is an exit code or an exception to raise; past the last, it exits 0.
    """

    def __init__(self, *answers: int | BaseException) -> None:
        self.calls: list[list[str]] = []
        self._answers = list(answers)

    def __call__(self, argv: Sequence[str]) -> int:
        self.calls.append(list(argv))
        answer = self._answers.pop(0) if self._answers else 0
        if isinstance(answer, BaseException):
            raise answer
        return answer


def open_argv() -> list[str]:
    """The argv the hand-off runs for JOB_ID."""
    return ["/usr/bin/open", "-g", URL]


def osascript_argv() -> list[str]:
    """The argv the runner's own notification runs."""
    return dk_notify.notification_argv(TITLE, MESSAGE)


class UrlTest(unittest.TestCase):
    """The URL names the scheme and the job id, and nothing else."""

    def test_the_url_is_scheme_finished_job_id(self) -> None:
        self.assertEqual(dk_handoff.url_for(SCHEME, JOB_ID), URL)

    def test_the_url_parses_as_the_app_expects(self) -> None:
        # The app's IncomingURL takes exactly <scheme>://finished/<id>: no user, port,
        # query or fragment.
        parts = urllib.parse.urlsplit(dk_handoff.url_for(SCHEME, JOB_ID))
        self.assertEqual(parts.scheme, SCHEME)
        self.assertEqual(parts.netloc, "finished")
        self.assertEqual(parts.path, f"/{JOB_ID}")
        self.assertEqual((parts.query, parts.fragment), ("", ""))

    def test_a_bad_scheme_is_refused(self) -> None:
        for scheme in (
            "",
            "1abc-dock",
            "a:b",
            "a/b",
            "a b",
            "a.b",
            "a+b",
            "d\u00f3ck",
            "a\n",
        ):
            with self.subTest(scheme=scheme), self.assertRaises(ValueError):
                dk_handoff.url_for(scheme, JOB_ID)

    def test_an_overlong_scheme_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            dk_handoff.url_for("a" * (dk_handoff.MAX_SCHEME_CHARS + 1), JOB_ID)

    def test_a_bad_job_id_is_refused(self) -> None:
        for job_id in (
            "",
            "../x",
            f"{JOB_ID}\n",
            f"{JOB_ID}?q",
            "\u0660" * 20 + "-0123abcd",
        ):
            with self.subTest(job_id=job_id), self.assertRaises(ValueError):
                dk_handoff.url_for(SCHEME, job_id)

    def test_show_url_names_the_job(self) -> None:
        url = dk_handoff.show_url(SCHEME, JOB_ID)
        self.assertEqual(url, f"{SCHEME}://show/{JOB_ID}")
        parts = urllib.parse.urlsplit(url)
        self.assertEqual((parts.netloc, parts.path), ("show", f"/{JOB_ID}"))

    def test_show_url_refuses_a_bad_job_id(self) -> None:
        for scheme, job_id in (
            (SCHEME, "../x"),
            (SCHEME, f"{JOB_ID}?q"),
            ("a b", JOB_ID),
        ):
            with self.subTest(job_id=job_id), self.assertRaises(ValueError):
                dk_handoff.show_url(scheme, job_id)

    def test_the_hand_off_argv_is_open_in_the_background(self) -> None:
        self.assertEqual(dk_handoff.handoff_argv(URL), open_argv())


def app_manifest(folder: Path) -> dk_manifest.Manifest:
    """The sample manifest with an `app` section, its icon files written beside it."""
    write_icons(folder)
    return load_manifest(folder, app=APP_SECTION)


def make_kit_bundle(home: Path) -> Path:
    """A fake ``.app`` folder under *home* whose Info.plist names the kit's bundle id."""
    bundle = home / "Applications" / "Tool.app"
    (bundle / "Contents").mkdir(parents=True)
    plist = plistlib.dumps({"CFBundleIdentifier": KIT_BUNDLE_ID})
    (bundle / "Contents" / "Info.plist").write_bytes(plist)
    return bundle


class AppCase(StateCase):
    """A state folder with an installed app: the kit's bundle and both of its files."""

    def setUp(self) -> None:
        super().setUp()
        self.state.mkdir(parents=True, exist_ok=True)
        self.manifest = app_manifest(self.home / "tool" / "dock")
        self.bundle = make_kit_bundle(self.home)
        self.write_app({"bundle": str(self.bundle), "scheme": SCHEME})
        self.write_allowed({"allowed": True})

    def write_app(self, document: object) -> None:
        """Write *document* as the state folder's app.json."""
        self.write_json(dk_handoff.APP_FILE, document)

    def write_allowed(self, document: object) -> None:
        """Write *document* as the state folder's app-notifications.json."""
        self.write_json(dk_handoff.NOTIFICATIONS_FILE, document)

    def write_json(self, name: str, document: object) -> None:
        """Write *document* as JSON to *name* in the state folder."""
        (self.state / name).write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )

    def announce(self, run: Recorder, job_id: str = JOB_ID) -> str:
        """Announce the standard result through *run*; what announce answers."""
        return dk_handoff.announce(
            self.manifest, self.state, TITLE, MESSAGE, job_id, run
        )


class HandOffTest(AppCase):
    """An installed app allowed to notify gets the result, and nothing else is posted."""

    def test_the_app_gets_the_url_and_nothing_else_is_posted(self) -> None:
        run = Recorder()
        self.assertEqual(self.announce(run), dk_handoff.APP)
        self.assertEqual(run.calls, [open_argv()])

    def test_extra_keys_in_either_file_are_ignored(self) -> None:
        self.write_app({"bundle": str(self.bundle), "scheme": SCHEME, "more": 1})
        self.write_allowed({"allowed": True, "asked": "2026-12-08"})
        run = Recorder()
        self.assertEqual(self.announce(run), dk_handoff.APP)


class NoAppTest(AppCase):
    """Without a usable app, or with one not allowed to notify, osascript posts it."""

    def assert_runner_posts(self) -> None:
        """Announce, and check osascript alone posted it."""
        run = Recorder()
        self.assertEqual(self.announce(run), dk_handoff.RUNNER)
        self.assertEqual(run.calls, [osascript_argv()])

    def test_no_app_file_posts_by_osascript(self) -> None:
        (self.state / dk_handoff.APP_FILE).unlink()
        self.assert_runner_posts()

    def test_no_notifications_file_posts_by_osascript(self) -> None:
        (self.state / dk_handoff.NOTIFICATIONS_FILE).unlink()
        self.assert_runner_posts()

    def test_notifications_not_allowed_posts_by_osascript(self) -> None:
        self.write_allowed({"allowed": False})
        self.assert_runner_posts()

    def test_allowed_must_be_exactly_true(self) -> None:
        for document in ({"allowed": 1}, {"allowed": "true"}, {}, [True], True):
            with self.subTest(document=document):
                self.write_allowed(document)
                self.assert_runner_posts()

    def test_a_malformed_notifications_file_posts_by_osascript(self) -> None:
        (self.state / dk_handoff.NOTIFICATIONS_FILE).write_bytes(b"{not json")
        self.assert_runner_posts()

    def test_a_malformed_app_file_posts_by_osascript(self) -> None:
        for raw in (b"{not json", b"\xff\xfe", b"[" * 100_000):
            with self.subTest(raw=raw[:8]):
                (self.state / dk_handoff.APP_FILE).write_bytes(raw)
                self.assert_runner_posts()

    def test_an_app_file_of_the_wrong_shape_posts_by_osascript(self) -> None:
        bundle = str(self.bundle)
        for document in (
            [bundle, SCHEME],
            {"scheme": SCHEME},
            {"bundle": bundle},
            {"bundle": 1, "scheme": SCHEME},
            {"bundle": bundle, "scheme": 1},
            {"bundle": bundle, "scheme": "bad scheme"},
        ):
            with self.subTest(document=document):
                self.write_app(document)
                self.assert_runner_posts()

    def test_an_app_file_over_the_cap_posts_by_osascript(self) -> None:
        padding = "x" * dk_handoff.MAX_FILE_BYTES
        self.write_app({"bundle": str(self.bundle), "scheme": SCHEME, "pad": padding})
        self.assert_runner_posts()

    def test_an_app_file_that_is_a_link_posts_by_osascript(self) -> None:
        real = self.home / "elsewhere.json"
        app_file = self.state / dk_handoff.APP_FILE
        real.write_bytes(app_file.read_bytes())
        app_file.unlink()
        try:
            app_file.symlink_to(real)
        except OSError as error:  # pragma: no cover - a host that cannot make links
            self.skipTest(f"cannot make a link here: {error}")
        self.assert_runner_posts()

    def test_a_bundle_that_is_a_file_posts_by_osascript(self) -> None:
        shutil.rmtree(self.bundle)
        self.bundle.write_text("", encoding="utf-8", newline="\n")
        self.assert_runner_posts()

    def test_a_missing_bundle_posts_by_osascript(self) -> None:
        shutil.rmtree(self.bundle)
        self.assert_runner_posts()

    def test_a_relative_bundle_posts_by_osascript(self) -> None:
        self.write_app({"bundle": "Tool.app", "scheme": SCHEME})
        self.assert_runner_posts()

    def test_a_bundle_folder_not_named_app_posts_by_osascript(self) -> None:
        folder = self.home / "Applications" / "Tool"
        folder.mkdir()
        self.write_app({"bundle": str(folder), "scheme": SCHEME})
        self.assert_runner_posts()

    def test_a_bundle_path_holding_nul_posts_by_osascript(self) -> None:
        self.write_app({"bundle": f"{self.bundle}\u0000", "scheme": SCHEME})
        self.assert_runner_posts()

    def test_a_bundle_that_cannot_be_checked_posts_by_osascript(self) -> None:
        with mock.patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
            self.assert_runner_posts()

    def test_a_scheme_not_the_manifests_posts_by_osascript(self) -> None:
        # A planted app.json naming `https` would make each finished job run
        # `open -g https://finished/<id>` and silence the runner's own post.
        for scheme in ("https", "other-tool-dock"):
            with self.subTest(scheme=scheme):
                self.write_app({"bundle": str(self.bundle), "scheme": scheme})
                self.assert_runner_posts()

    def test_another_apps_bundle_posts_by_osascript(self) -> None:
        contents = self.bundle / "Contents"
        contents.mkdir(exist_ok=True)
        plist = plistlib.dumps({"CFBundleIdentifier": "local.other.app"})
        (contents / "Info.plist").write_bytes(plist)
        self.assert_runner_posts()

    def test_a_linked_bundle_posts_by_osascript(self) -> None:
        real = self.home / "Applications" / "Real.app"
        (real / "Contents").mkdir(parents=True)
        plist = plistlib.dumps({"CFBundleIdentifier": KIT_BUNDLE_ID})
        (real / "Contents" / "Info.plist").write_bytes(plist)
        link = self.home / "Applications" / "Link.app"
        link.symlink_to(real, target_is_directory=True)
        self.write_app({"bundle": str(link), "scheme": SCHEME})
        self.assert_runner_posts()

    def test_a_bad_job_id_never_reaches_open(self) -> None:
        run = Recorder()
        self.assertEqual(self.announce(run, job_id="../escape"), dk_handoff.RUNNER)
        self.assertEqual(run.calls, [osascript_argv()])


class FallbackTest(AppCase):
    """A hand-off that fails falls back to osascript, and nothing is ever raised."""

    def assert_falls_back(self, failure: int | BaseException) -> None:
        """A first `open` answering *failure* is followed by osascript's post."""
        run = Recorder(failure)
        self.assertEqual(self.announce(run), dk_handoff.RUNNER)
        self.assertEqual(run.calls, [open_argv(), osascript_argv()])

    def test_open_exiting_one_falls_back(self) -> None:
        self.assert_falls_back(1)

    def test_open_missing_falls_back(self) -> None:
        self.assert_falls_back(OSError("no such program"))

    def test_open_timing_out_falls_back(self) -> None:
        self.assert_falls_back(
            subprocess.TimeoutExpired(open_argv(), dk_notify.TIMEOUT_S)
        )

    def test_an_argv_the_os_refuses_falls_back(self) -> None:
        self.assert_falls_back(ValueError("embedded null byte"))

    def test_both_failing_answers_none(self) -> None:
        run = Recorder(1, 1)
        self.assertEqual(self.announce(run), dk_handoff.NONE)
        self.assertEqual(run.calls, [open_argv(), osascript_argv()])

    def test_osascript_failing_without_an_app_answers_none(self) -> None:
        (self.state / dk_handoff.APP_FILE).unlink()
        run = Recorder(OSError("no osascript"))
        self.assertEqual(self.announce(run), dk_handoff.NONE)


class DrainHandOffTest(DrainCase):
    """The drainer announces each finished item and each stranded job through the hand-off."""

    def setUp(self) -> None:
        super().setUp()
        # The hand-off checks the app against the manifest's own `app` section.
        self.manifest = app_manifest(self.home / "tool" / "dock")

    def install_app(self, scheme: str = SCHEME) -> None:
        """Install an app allowed to notify: the kit's bundle and both of its files."""
        self.state.mkdir(parents=True, exist_ok=True)
        bundle = make_kit_bundle(self.home)
        app = {"bundle": str(bundle), "scheme": scheme}
        (self.state / dk_handoff.APP_FILE).write_text(
            json.dumps(app), encoding="utf-8", newline="\n"
        )
        allowed = json.dumps({"allowed": True})
        (self.state / dk_handoff.NOTIFICATIONS_FILE).write_text(
            allowed, encoding="utf-8", newline="\n"
        )

    def strand(self, name: str) -> dk_spool.Job:
        """Queue one job and claim it, leaving it in running/ as a stopped drainer would."""
        self.queue(name)
        (job,) = dk_spool.pending(self.state)
        return dk_spool.claim(job)

    def test_a_finished_item_is_handed_to_an_allowed_app(self) -> None:
        self.install_app()
        self.queue("Album One")
        (record,) = self.drain()
        # FakeNotifier keeps each argv's last two items: here open's -g and the URL.
        self.assertEqual(
            self.notifier.posted, [("-g", f"{SCHEME}://finished/{record.job_id}")]
        )

    def test_an_app_recorded_under_another_scheme_leaves_the_runners_post(self) -> None:
        # A planted `https` scheme must never become `open -g https://finished/<id>`.
        self.install_app(scheme="https")
        self.queue("Album One")
        self.drain()
        self.assertEqual(self.notifier.posted, [("Album One", COUNTS_SUMMARY)])

    def test_without_an_app_the_drainer_posts_by_osascript(self) -> None:
        self.queue("Album One")
        self.drain()
        self.assertEqual(self.notifier.posted, [("Album One", COUNTS_SUMMARY)])

    def test_a_stranded_job_is_handed_to_an_allowed_app(self) -> None:
        self.install_app()
        job = self.strand("Stopped")
        self.drain()
        self.assertEqual(
            self.notifier.posted, [("-g", f"{SCHEME}://finished/{job.job_id}")]
        )

    def test_a_stranded_job_without_an_app_posts_by_osascript(self) -> None:
        self.strand("Stopped")
        self.drain()
        self.assertEqual(self.notifier.posted, [("Stopped", STOPPED_SUMMARY)])

    def test_a_stranded_job_the_app_may_not_take_posts_by_osascript(self) -> None:
        self.install_app()
        allowed = json.dumps({"allowed": False})
        (self.state / dk_handoff.NOTIFICATIONS_FILE).write_text(
            allowed, encoding="utf-8", newline="\n"
        )
        self.strand("Stopped")
        self.drain()
        self.assertEqual(self.notifier.posted, [("Stopped", STOPPED_SUMMARY)])


if __name__ == "__main__":
    unittest.main()
