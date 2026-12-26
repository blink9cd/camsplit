"""app_location: app-folder checks, LaunchServices registration, and legacy retirement.

Every path is under a temporary root; no real Applications folder, LaunchAgents folder,
or lsregister binary is touched.
"""

from __future__ import annotations

import os
import plistlib
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_location  # noqa: E402 - on sys.path once _app_fixtures is imported

_POSIX_INSTALL = "a macOS app is installed only through POSIX private folders"

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"
#: The invented app's bundle identifier.
_BUNDLE_ID = fx.InventedSpec.bundle_id


def write_bundle(folder: Path, bundle_id: str) -> Path:
    """An invented bundle at `folder` whose Info.plist names `bundle_id`."""
    contents = folder / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": bundle_id})
    )
    return folder


def write_agent(folder: Path, label: str, program: str, *, key: str = "args") -> Path:
    """An invented agent plist naming `program` as `ProgramArguments[0]` or `Program`."""
    body: dict[str, object] = {"Label": label}
    if key == "args":
        body["ProgramArguments"] = [program, "--run"]
    else:
        body["Program"] = program
    plist = folder / f"{label}.plist"
    plist.write_bytes(plistlib.dumps(body))
    return plist


class RequireAppFolderTest(unittest.TestCase):
    """`require_app_folder`: make if missing, never chmod, refuse unsafe or cross-volume."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.root = self.kit.home
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(mode=0o700)
        self.uid = self.data_dir.lstat().st_uid

    @unittest.skipUnless(sys.platform == "win32", "a POSIX folder can be private")
    def test_windows_refuses_every_folder(self) -> None:
        folder = self.root / "Applications"
        with self.assertRaisesRegex(app_bundle.Refused, "others can write"):
            app_location.require_app_folder(folder, self.data_dir, self.uid)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_a_missing_folder_is_made_and_returned(self) -> None:
        folder = self.root / "Applications"
        result = app_location.require_app_folder(folder, self.data_dir, self.uid)
        self.assertEqual(result, folder)
        self.assertTrue(folder.is_dir())

    @unittest.skipUnless(fx.CAN_SYMLINK, fx.NO_SYMLINKS_REASON)
    def test_a_link_is_refused(self) -> None:
        target = self.root / "target"
        target.mkdir()
        link = self.root / "Applications"
        link.symlink_to(target)
        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(link, self.data_dir, self.uid)
        self.assertIn("is not a folder", str(caught.exception))

    def test_a_file_is_refused(self) -> None:
        file_path = self.root / "Applications"
        file_path.write_bytes(b"not a folder")
        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(file_path, self.data_dir, self.uid)
        self.assertIn("is not a folder", str(caught.exception))

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_another_users_folder_is_refused(self) -> None:
        folder = self.root / "Applications"
        folder.mkdir()
        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(folder, self.data_dir, self.uid + 1)
        self.assertIn("belongs to another user", str(caught.exception))

    @unittest.skipIf(
        sys.platform == "win32", "POSIX directory modes do not exist on Windows"
    )
    def test_a_group_writable_folder_is_refused(self) -> None:
        folder = self.root / "Applications"
        folder.mkdir()
        folder.chmod(0o775)
        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(folder, self.data_dir, self.uid)
        self.assertIn("others can write", str(caught.exception))
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o775)

    @unittest.skipIf(sys.platform == "win32", _POSIX_INSTALL)
    def test_another_volume_is_refused(self) -> None:
        folder = self.root / "Applications"
        folder.mkdir()
        real_dev = folder.lstat().st_dev

        def other_volume(_path: Path) -> os.stat_result:
            return os.stat_result((0, 0, real_dev + 1, 0, 0, 0, 0, 0, 0, 0))

        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(
                folder, self.data_dir, self.uid, stat_fn=other_volume
            )
        self.assertIn("another volume", str(caught.exception))

    def test_an_unreadable_parent_is_refused(self) -> None:
        folder = self.root / "missing-parent" / "Applications"
        with self.assertRaises(app_bundle.Refused) as caught:
            app_location.require_app_folder(folder, self.data_dir, self.uid)
        self.assertIn("could not use the app folder", str(caught.exception))


class LsregisterTest(unittest.TestCase):
    """`register` and `unregister`: bounded `lsregister`, warnings on failure."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.bundle = self.kit.home / "Applications" / "Invented.app"
        self.bundle.mkdir(parents=True)

    def test_system_tool_pins_lsregister(self) -> None:
        argv = app_host.system_tool_argv(["lsregister", "-f", str(self.bundle)])
        self.assertEqual(argv[0], app_host.SYSTEM_TOOLS["lsregister"])
        self.assertTrue(
            argv[0].endswith("/LaunchServices.framework/Support/lsregister")
        )

    def test_register_runs_lsregister_f_on_the_bundle(self) -> None:
        app_location.register(self.kit.host, self.bundle)
        self.assertEqual(self.kit.log, [f"lsregister -f {self.bundle.name}"])
        self.assertEqual(
            self.kit.tools.lsregister_timeouts, [app_location.LSREGISTER_TIMEOUT_S]
        )
        self.assertEqual(self.kit.err.getvalue(), "")

    def test_unregister_runs_lsregister_u(self) -> None:
        app_location.unregister(self.kit.host, self.bundle)
        self.assertEqual(self.kit.log, [f"lsregister -u {self.bundle.name}"])
        self.assertEqual(
            self.kit.tools.lsregister_timeouts, [app_location.LSREGISTER_TIMEOUT_S]
        )
        self.assertEqual(self.kit.err.getvalue(), "")

    def test_a_failing_lsregister_is_a_warning_not_a_failure(self) -> None:
        self.kit.tools.lsregister_rc = 1
        app_location.register(self.kit.host, self.bundle)
        warning = self.kit.err.getvalue()
        self.assertIn("WARNING: could not register", warning)
        self.assertIn("exit 1", warning)

    def test_an_lsregister_that_cannot_run_is_a_warning(self) -> None:
        self.kit.tools.missing.add("lsregister")
        app_location.register(self.kit.host, self.bundle)
        warning = self.kit.err.getvalue()
        self.assertIn("WARNING: could not register", warning)
        self.assertIn("FileNotFoundError", warning)


class AgentsNamingTest(unittest.TestCase):
    """`agents_naming`: which agent plists run a program inside a bundle."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.agents = self.kit.home / "LaunchAgents"
        self.agents.mkdir()
        self.bundle = self.kit.home / "data" / "Foo.app"

    def test_an_agent_running_inside_the_bundle_is_named(self) -> None:
        program = str(self.bundle / "Contents" / "MacOS" / "foo")
        plist = write_agent(self.agents, "local.invented.one", program, key="args")
        naming, unreadable = app_location.agents_naming(self.bundle, [plist])
        self.assertEqual(naming, ["local.invented.one"])
        self.assertEqual(unreadable, [])

    def test_an_agent_whose_program_key_is_inside_is_named(self) -> None:
        program = str(self.bundle / "Contents" / "MacOS" / "foo")
        plist = write_agent(self.agents, "local.invented.prog", program, key="program")
        naming, unreadable = app_location.agents_naming(self.bundle, [plist])
        self.assertEqual(naming, ["local.invented.prog"])
        self.assertEqual(unreadable, [])

    def test_an_agent_running_elsewhere_is_not_named(self) -> None:
        other = write_agent(self.agents, "local.other", "/usr/bin/true")
        # A sibling whose text starts with the bundle's path must not match.
        sibling = write_agent(
            self.agents,
            "local.sibling",
            str(self.kit.home / "data" / "Foo.app2" / "Contents" / "MacOS" / "foo"),
        )
        naming, unreadable = app_location.agents_naming(self.bundle, [other, sibling])
        self.assertEqual(naming, [])
        self.assertEqual(unreadable, [])

    def test_an_unreadable_plist_is_reported_not_skipped(self) -> None:
        broken = self.agents / "broken.plist"
        broken.write_bytes(b"not a plist")
        naming, unreadable = app_location.agents_naming(self.bundle, [broken])
        self.assertEqual(naming, [])
        self.assertEqual(unreadable, ["broken.plist"])

    def test_a_plist_that_is_not_a_dict_is_unreadable(self) -> None:
        array = self.agents / "array.plist"
        array.write_bytes(plistlib.dumps(["x"]))
        naming, unreadable = app_location.agents_naming(self.bundle, [array])
        self.assertEqual(naming, [])
        self.assertEqual(unreadable, ["array.plist"])

    def test_an_agent_with_no_program_is_not_named(self) -> None:
        empty = self.agents / "empty.plist"
        empty.write_bytes(plistlib.dumps({"Label": "x"}))
        naming, unreadable = app_location.agents_naming(self.bundle, [empty])
        self.assertEqual(naming, [])
        self.assertEqual(unreadable, [])

    def test_a_label_missing_falls_back_to_the_file_stem(self) -> None:
        program = str(self.bundle / "Contents" / "MacOS" / "foo")
        plist = self.agents / "fallback.name.plist"
        plist.write_bytes(plistlib.dumps({"ProgramArguments": [program]}))
        naming, unreadable = app_location.agents_naming(self.bundle, [plist])
        self.assertEqual(naming, ["fallback.name"])
        self.assertEqual(unreadable, [])

    def test_unwrapped_plist_parse_errors_mark_plist_unreadable(self) -> None:
        bad = self.agents / "bad-encoding.plist"
        bad.write_bytes(b'<?xml version="1.0" encoding="nope"?><plist/>')
        naming, unreadable = app_location.agents_naming(self.bundle, [bad])
        self.assertEqual(naming, [])
        self.assertEqual(unreadable, ["bad-encoding.plist"])

    def test_agent_plists_deduplicates_own_plist(self) -> None:
        first = self.agents / "a.plist"
        first.write_bytes(b"")
        result = app_location.agent_plists(self.agents, own=[first])
        self.assertEqual(result, [first])

    @unittest.skipIf(
        sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
        "requires non-root POSIX permissions",
    )
    def test_agent_plists_propagates_permission_error_on_unreadable_dir(self) -> None:
        locked = self.kit.home / "locked_agents"
        locked.mkdir(mode=0o700)
        locked.chmod(0o000)
        self.addCleanup(locked.chmod, 0o700)
        with self.assertRaises(PermissionError):
            app_location.agent_plists(locked)

    @unittest.skipUnless(fx.CAN_SYMLINK, fx.NO_SYMLINKS_REASON)
    def test_agents_naming_matches_symlinked_bundle_path(self) -> None:
        self.bundle.mkdir(parents=True)
        alias = self.kit.home / "data-link"
        alias.symlink_to(self.bundle.parent)
        program = str(alias / self.bundle.name / "Contents" / "MacOS" / "foo")
        plist = write_agent(self.agents, "local.invented.symlink", program)
        naming, unreadable = app_location.agents_naming(self.bundle, [plist])
        self.assertEqual(naming, ["local.invented.symlink"])
        self.assertEqual(unreadable, [])


class AgentPlistsTest(unittest.TestCase):
    """`agent_plists`: every plist in LaunchAgents sorted, then existing own plists."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.root = self.kit.home

    def test_lists_every_plist_in_the_folder_then_own_existing_ones(self) -> None:
        agents = self.root / "LaunchAgents"
        agents.mkdir()
        second = agents / "b.plist"
        first = agents / "a.plist"
        second.write_bytes(b"")
        first.write_bytes(b"")
        (agents / "ignore.txt").write_bytes(b"")
        own_present = self.root / "own.plist"
        own_present.write_bytes(b"")
        own_missing = self.root / "missing.plist"
        result = app_location.agent_plists(agents, own=[own_present, own_missing])
        self.assertEqual(result, [first, second, own_present])

    def test_a_missing_folder_lists_only_own(self) -> None:
        missing = self.root / "no-such-agents"
        own_present = self.root / "own.plist"
        own_present.write_bytes(b"")
        self.assertEqual(
            app_location.agent_plists(missing, own=[own_present]), [own_present]
        )


class RetireLegacyTest(unittest.TestCase):
    """`retire_legacy`: unregister and delete only a free copy of the same app."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.data = self.kit.home / "data"
        self.data.mkdir()
        self.agents = self.kit.home / "LaunchAgents"
        self.agents.mkdir()
        self.legacy = self.data / "Invented.app"

    def test_an_absent_legacy_is_absent(self) -> None:
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result, app_location.Retirement(app_location.ABSENT))
        self.assertEqual(self.kit.log, [])

    def test_a_free_legacy_is_unregistered_and_deleted(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result, app_location.Retirement(app_location.RETIRED))
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.kit.log, [f"lsregister -u {self.legacy.name}"])
        self.assertEqual(list(self.data.glob(f".old-{fx.PID}-*")), [])

    def test_a_legacy_of_another_id_is_kept(self) -> None:
        write_bundle(self.legacy, "local.someone.else")
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn(_BUNDLE_ID, result.reason)
        self.assertIn("local.someone.else", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_a_legacy_without_an_info_plist_is_kept(self) -> None:
        self.legacy.mkdir()
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("unreadable", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_a_legacy_with_non_dict_info_plist_is_kept(self) -> None:
        contents = self.legacy / "Contents"
        contents.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps(["not-a-dict"]))
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("unreadable", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_a_link_at_the_legacy_path_is_kept(self) -> None:
        target = write_bundle(self.kit.home / "real.app", _BUNDLE_ID)
        self.legacy.symlink_to(target)
        result = app_location.retire_legacy(self.kit.host, self.legacy, _BUNDLE_ID, [])
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("is a link", result.reason)
        self.assertTrue(self.legacy.is_symlink())
        self.assertTrue(target.is_dir())

    def test_a_legacy_an_agent_names_is_kept_with_the_labels(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        plist = write_agent(
            self.agents,
            "local.consumer.agent",
            str(self.legacy / "Contents" / "MacOS" / "invented"),
        )
        result = app_location.retire_legacy(
            self.kit.host, self.legacy, _BUNDLE_ID, [plist]
        )
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("local.consumer.agent", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_an_unreadable_agent_plist_keeps_the_legacy(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        broken = self.agents / "broken.plist"
        broken.write_bytes(b"not a plist")
        result = app_location.retire_legacy(
            self.kit.host, self.legacy, _BUNDLE_ID, [broken]
        )
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("broken.plist", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_a_failed_rename_keeps_the_legacy(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)

        def fail_rename(_src: Path, _dst: Path) -> None:
            raise PermissionError("denied")

        result = app_location.retire_legacy(
            self.kit.host, self.legacy, _BUNDLE_ID, [], rename=fail_rename
        )
        self.assertEqual(result.outcome, app_location.KEPT)
        self.assertIn("PermissionError", result.reason)
        self.assertTrue(self.legacy.is_dir())

    def test_a_failed_delete_is_retired_with_a_warning(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)

        def fail_remove(_path: Path) -> None:
            raise PermissionError("busy")

        result = app_location.retire_legacy(
            self.kit.host, self.legacy, _BUNDLE_ID, [], remove=fail_remove
        )
        self.assertEqual(result, app_location.Retirement(app_location.RETIRED))
        self.assertFalse(self.legacy.exists())
        expected_doomed = f".old-{fx.PID}-{self.legacy.name}"
        self.assertIn(expected_doomed, self.kit.err.getvalue())
        self.assertTrue((self.data / expected_doomed).is_dir())


class ReportAndReasonTest(unittest.TestCase):
    """`report_retirement` and `legacy_reason`: installer lines and status reasons."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        self.data = self.kit.home / "data"
        self.data.mkdir()
        self.agents = self.kit.home / "LaunchAgents"
        self.agents.mkdir()
        self.legacy = self.data / "Invented.app"

    def test_report_says_retired(self) -> None:
        app_location.report_retirement(
            self.kit.host, self.legacy, app_location.Retirement(app_location.RETIRED)
        )
        out = self.kit.out.getvalue()
        self.assertIn("retired the earlier copy", out)
        self.assertIn(str(self.legacy), out)

    def test_report_says_kept_and_why(self) -> None:
        app_location.report_retirement(
            self.kit.host,
            self.legacy,
            app_location.Retirement(app_location.KEPT, "an agent still uses it"),
        )
        out = self.kit.out.getvalue()
        self.assertIn("kept the earlier copy", out)
        self.assertIn("an agent still uses it", out)

    def test_report_is_silent_when_absent(self) -> None:
        app_location.report_retirement(
            self.kit.host, self.legacy, app_location.Retirement(app_location.ABSENT)
        )
        self.assertEqual(self.kit.out.getvalue(), "")

    def test_reason_is_none_when_absent(self) -> None:
        self.assertIsNone(app_location.legacy_reason(self.legacy, _BUNDLE_ID, []))

    def test_reason_names_the_agents(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        plist = write_agent(
            self.agents,
            "local.consumer.agent",
            str(self.legacy / "Contents" / "MacOS" / "invented"),
        )
        reason = app_location.legacy_reason(self.legacy, _BUNDLE_ID, [plist])
        assert reason is not None
        self.assertIn("local.consumer.agent", reason)

    def test_reason_says_run_install_when_nothing_names_it(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        reason = app_location.legacy_reason(self.legacy, _BUNDLE_ID, [])
        assert reason is not None
        self.assertIn("run install again", reason)

    def test_reason_says_unreadable_plists(self) -> None:
        write_bundle(self.legacy, _BUNDLE_ID)
        broken = self.agents / "broken.plist"
        broken.write_bytes(b"not a plist")
        reason = app_location.legacy_reason(self.legacy, _BUNDLE_ID, [broken])
        assert reason is not None
        self.assertIn("broken.plist", reason)
        self.assertIn("could not be read", reason)

    def test_reason_for_another_id_names_it(self) -> None:
        write_bundle(self.legacy, "local.someone.else")
        reason = app_location.legacy_reason(self.legacy, _BUNDLE_ID, [])
        assert reason is not None
        self.assertIn("local.someone.else", reason)
        self.assertIn(_BUNDLE_ID, reason)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
