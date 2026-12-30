"""dk_app_open: the Quick Action brings the installed app forward on the run it queued.

No test here runs ``/usr/bin/open``: every `show_in_app` call gets a recording runner. The
installed app is a fake ``.app`` folder under a temporary home, holding only the
Info.plist whose bundle id the check reads, and ``app.json`` is written beside it.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import plistlib
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import APP, write_icons  # noqa: E402 - shared Phase 2 sections
from _dk_seams import load_manifest  # noqa: E402 - puts the kit and its siblings on sys.path
from _dk_state import StateCase  # noqa: E402 - a temporary home
from test_dk_handoff import Recorder  # noqa: E402 - the recording runner
import dk_app_open  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

#: A job id as the spool makes them.
JOB_ID = "00000000000000001000-0123abcd"
#: The sample manifest's name, its app's bundle id and its URL scheme.
SCHEME = "lyricstool-dock"
KIT_BUNDLE_ID = "local.dockkit.lyricstool"
SHOW_URL = f"{SCHEME}://show/{JOB_ID}"


def app_manifest(folder: Path) -> dk_manifest.Manifest:
    """The sample manifest with an `app` section, its icon files written beside it."""
    write_icons(folder)
    return load_manifest(folder, app=APP)


def write_bundle(home: Path, bundle_id: str) -> Path:
    """A fake ``.app`` folder under *home* whose Info.plist names *bundle_id*."""
    bundle = home / "Applications" / "Lyricstool.app"
    contents = bundle / "Contents"
    contents.mkdir(parents=True)
    plist = plistlib.dumps({"CFBundleIdentifier": bundle_id})
    (contents / "Info.plist").write_bytes(plist)
    return bundle


def write_app_json(state: Path, bundle: Path | str, scheme: str = SCHEME) -> None:
    """Record *bundle* and *scheme* in *state*'s ``app.json``, as install-app does."""
    state.mkdir(parents=True, exist_ok=True)
    document = {"bundle": str(bundle), "scheme": scheme}
    (state / dk_handoff.APP_FILE).write_text(
        json.dumps(document), encoding="utf-8", newline="\n"
    )


def install_fake_app(home: Path, state: Path, bundle_id: str = KIT_BUNDLE_ID) -> Path:
    """A fake installed app: its bundle under *home*, recorded in *state*."""
    bundle = write_bundle(home, bundle_id)
    write_app_json(state, bundle)
    return bundle


@contextlib.contextmanager
def link_check_fails(bundle: Path) -> Iterator[None]:
    """Make the link check on *bundle* raise ENAMETOOLONG, as Python 3.12's does.

    Python 3.12's ``Path.is_symlink`` raises for an overlong part or a folder it may
    not search, where newer versions answer False; this makes every interpreter raise,
    and only for *bundle*, so nothing else the run touches is affected.
    """
    real = Path.is_symlink

    def is_symlink(path: Path) -> bool:
        if path == bundle:
            raise OSError(errno.ENAMETOOLONG, "File name too long", str(path))
        return real(path)

    with mock.patch.object(Path, "is_symlink", is_symlink):
        yield


class BundleIdTest(StateCase):
    """bundle_id reads the bundle's Info.plist, and answers None for anything else."""

    def test_the_info_plist_s_bundle_id_is_read(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        self.assertEqual(dk_app_open.bundle_id(bundle), KIT_BUNDLE_ID)

    def test_no_info_plist_is_none(self) -> None:
        self.assertIsNone(dk_app_open.bundle_id(self.home / "Missing.app"))

    def test_a_file_that_is_not_a_plist_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        (bundle / "Contents" / "Info.plist").write_bytes(b"<plist><dict>")
        self.assertIsNone(dk_app_open.bundle_id(bundle))

    def test_a_plist_that_is_not_a_dictionary_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps(["x"]))
        self.assertIsNone(dk_app_open.bundle_id(bundle))

    def test_a_bundle_id_that_is_not_a_string_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        plist = plistlib.dumps({"CFBundleIdentifier": 3})
        (bundle / "Contents" / "Info.plist").write_bytes(plist)
        self.assertIsNone(dk_app_open.bundle_id(bundle))


class InstalledSchemeTest(StateCase):
    """installed_scheme answers the scheme only for the kit's own recorded bundle."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.object(dk_spool, "is_win32", return_value=False))
        self.manifest = app_manifest(self.home / "tool")

    def scheme(self) -> str | None:
        """installed_scheme for the sample manifest and the temporary state folder."""
        return dk_app_open.installed_scheme(self.manifest, self.state)

    def test_installed_scheme_needs_the_kits_bundle_id(self) -> None:
        install_fake_app(self.home, self.state, "com.example.other")
        self.assertIsNone(self.scheme())

    def test_the_kits_bundle_gives_the_scheme(self) -> None:
        install_fake_app(self.home, self.state)
        self.assertEqual(self.scheme(), SCHEME)

    def test_installed_scheme_refuses_a_linked_info_plist(self) -> None:
        bundle = install_fake_app(self.home, self.state)
        plist = bundle / "Contents" / "Info.plist"
        real = self.home / "elsewhere.plist"
        plist.rename(real)
        plist.symlink_to(real)
        self.assertIsNone(self.scheme())

    def test_installed_scheme_is_none_without_app_json(self) -> None:
        write_bundle(self.home, KIT_BUNDLE_ID)
        self.assertIsNone(self.scheme())

    def test_a_relative_bundle_is_none(self) -> None:
        write_bundle(self.home, KIT_BUNDLE_ID)
        write_app_json(self.state, "Applications/Lyricstool.app")
        self.assertIsNone(self.scheme())

    def test_a_bundle_without_the_app_ending_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        renamed = bundle.with_name("Lyricstool")
        bundle.rename(renamed)
        write_app_json(self.state, renamed)
        self.assertIsNone(self.scheme())

    def test_a_linked_bundle_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        link = self.home / "Linked.app"
        link.symlink_to(bundle)
        write_app_json(self.state, link)
        self.assertIsNone(self.scheme())

    def test_a_scheme_that_is_not_the_manifest_s_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        write_app_json(self.state, bundle, scheme="other-dock")
        self.assertIsNone(self.scheme())

    def test_a_scheme_that_is_not_a_string_is_none(self) -> None:
        bundle = write_bundle(self.home, KIT_BUNDLE_ID)
        document = {"bundle": str(bundle), "scheme": 3}
        (self.state / dk_handoff.APP_FILE).parent.mkdir(parents=True)
        (self.state / dk_handoff.APP_FILE).write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )
        self.assertIsNone(self.scheme())

    def test_a_manifest_without_an_app_is_none(self) -> None:
        install_fake_app(self.home, self.state)
        bare = load_manifest(self.home / "bare")
        self.assertIsNone(dk_app_open.installed_scheme(bare, self.state))

    def test_a_link_check_that_raises_is_none(self) -> None:
        bundle = install_fake_app(self.home, self.state)
        with link_check_fails(bundle):
            self.assertIsNone(self.scheme())

    def test_an_overlong_bundle_path_is_none(self) -> None:
        write_app_json(self.state, self.home / f"{'a' * 300}.app")
        self.assertIsNone(self.scheme())


class ShowInAppTest(StateCase):
    """show_in_app runs ``open`` on the show URL, and never raises."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.object(dk_spool, "is_win32", return_value=False))
        self.manifest = app_manifest(self.home / "tool")
        self.err = ""

    def show(self, run: Recorder, job_id: str = JOB_ID) -> bool:
        """show_in_app for *job_id*, keeping its stderr in self.err."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            shown = dk_app_open.show_in_app(self.manifest, self.state, job_id, run)
        self.err = err.getvalue()
        return shown

    def test_show_argv_brings_the_app_forward(self) -> None:
        self.assertEqual(dk_app_open.show_argv(SHOW_URL), ["/usr/bin/open", SHOW_URL])

    def test_the_installed_app_is_opened_on_the_job(self) -> None:
        install_fake_app(self.home, self.state)
        run = Recorder(0)
        self.assertTrue(self.show(run))
        self.assertEqual(run.calls, [["/usr/bin/open", SHOW_URL]])
        self.assertEqual(self.err, "")

    def test_without_the_app_nothing_runs_or_is_logged(self) -> None:
        run = Recorder()
        self.assertFalse(self.show(run))
        self.assertEqual((run.calls, self.err), ([], ""))

    def test_an_open_that_fails_is_logged(self) -> None:
        install_fake_app(self.home, self.state)
        self.assertFalse(self.show(Recorder(1)))
        self.assertIn(f"could not open the app on '{JOB_ID}': open exited 1", self.err)

    def test_an_open_that_cannot_run_is_logged(self) -> None:
        install_fake_app(self.home, self.state)
        timeout = subprocess.TimeoutExpired(["/usr/bin/open"], 10.0)
        self.assertFalse(self.show(Recorder(timeout)))
        self.assertIn(f"could not open the app on '{JOB_ID}':", self.err)

    def test_a_bad_job_id_is_logged_and_opens_nothing(self) -> None:
        install_fake_app(self.home, self.state)
        run = Recorder()
        self.assertFalse(self.show(run, job_id="../x"))
        self.assertEqual(run.calls, [])
        self.assertIn("could not open the app on '../x'", self.err)
