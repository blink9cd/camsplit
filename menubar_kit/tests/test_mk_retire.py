"""mk_retire: an earlier bundle folder is removed only when it is provably this app's."""

from __future__ import annotations

import plistlib
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import _mk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import mk_retire  # noqa: E402 - on sys.path once _mk_fixtures is imported

_OLD = "Example"
#: Openings that steer plistlib onto its XML and binary readers, not just its refusal.
_PLIST_HEADS = (
    b"",
    b"<?xml",
    b"<plist>",
    b"<plist><dict><key>CFBundleIdentifier</key>",
    b"bplist00",
)


class RetireCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.data = self.kit.layout.paths(self.kit.host.home).data_dir
        self.data.mkdir(parents=True, exist_ok=True)
        self.old = self.data / _OLD

    def write_old(self, document: dict[str, object] | list[str] | bytes) -> None:
        """An earlier bundle folder whose Info.plist holds `document`; bytes go in raw."""
        contents = self.old / "Contents"
        contents.mkdir(parents=True)
        raw = document if isinstance(document, bytes) else plistlib.dumps(document)
        (contents / "Info.plist").write_bytes(raw)

    def write_live(self) -> Path:
        """The installed app's bundle, holding the layout's own identifier; its path."""
        live = self.kit.layout.paths(self.kit.host.home).app_bundle
        (live / "Contents").mkdir(parents=True)
        (live / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        return live

    def retire(self, *names: str) -> None:
        mk_retire.retire_bundles(self.kit.host, self.kit.layout, names or (_OLD,))

    def err(self) -> str:
        return self.kit.err.getvalue()

    def assert_kept_with_warning(self, reason: str) -> None:
        self.assertTrue(self.old.exists() or self.old.is_symlink())
        self.assertIn("WARNING: kept", self.err())
        self.assertIn(reason, self.err())


class RemoveTest(RetireCase):
    def test_this_apps_earlier_folder_is_removed(self) -> None:
        self.write_old({"CFBundleIdentifier": self.kit.layout.bundle_id})
        self.retire()
        self.assertFalse(self.old.exists())
        self.assertIn(f"removed the earlier app {self.old}", self.kit.out.getvalue())
        self.assertEqual(self.err(), "")

    def test_an_absent_folder_is_nothing_to_do(self) -> None:
        self.retire()
        self.assertEqual((self.kit.out.getvalue(), self.err()), ("", ""))

    def test_the_current_app_name_is_never_retired(self) -> None:
        current = self.kit.layout.app_name
        bundle = self.data / current / "Contents"
        bundle.mkdir(parents=True)
        (bundle / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        self.retire(current)
        self.assertTrue(bundle.exists())

    def test_an_earlier_folder_beside_the_live_bundle_is_removed(self) -> None:
        live = self.write_live()
        self.write_old({"CFBundleIdentifier": self.kit.layout.bundle_id})
        self.retire()
        self.assertFalse(self.old.exists())
        self.assertTrue(live.is_dir())

    def test_each_name_is_judged_alone(self) -> None:
        self.write_old({"CFBundleIdentifier": self.kit.layout.bundle_id})
        self.retire("Absent", _OLD)
        self.assertFalse(self.old.exists())


class KeepTest(RetireCase):
    def test_a_link_is_kept(self) -> None:
        target = self.data / "elsewhere"
        target.mkdir()
        self.old.symlink_to(target)
        self.retire()
        self.assert_kept_with_warning("is a link")
        self.assertTrue(target.exists())

    def test_a_symlinked_contents_folder_is_kept(self) -> None:
        target = self.data / "elsewhere"
        target.mkdir()
        (target / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        self.old.mkdir()
        (self.old / "Contents").symlink_to(target)
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")
        self.assertTrue(target.is_dir())

    def test_a_file_is_kept(self) -> None:
        self.old.write_bytes(b"not a folder\n")
        self.retire()
        self.assert_kept_with_warning("is not a folder")

    def test_a_folder_without_an_info_plist_is_kept(self) -> None:
        self.old.mkdir()
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_an_oversized_info_plist_is_kept_unread(self) -> None:
        self.write_old(b" " * (mk_retire.MAX_PLIST_BYTES + 1))
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_an_info_plist_that_is_not_a_property_list_is_kept(self) -> None:
        self.write_old(b"garbage")
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_malformed_xml_is_kept(self) -> None:
        # plistlib's XML reader raises the parser's own error here, not a ValueError.
        self.write_old(b"<?xml garbage")
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_an_unclosed_dictionary_is_kept(self) -> None:
        self.write_old(b"<plist><dict><key>a</key></plist>")
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_a_malformed_date_is_kept(self) -> None:
        self.write_old(b"<plist><dict><key>a</key><date>x</date></dict></plist>")
        self.retire()
        self.assert_kept_with_warning("no readable Info.plist")

    def test_a_property_list_that_is_not_a_dictionary_is_kept(self) -> None:
        self.write_old(["a", "list"])
        self.retire()
        self.assert_kept_with_warning("another app's")

    def test_an_identifier_that_is_not_a_string_is_kept(self) -> None:
        self.write_old({"CFBundleIdentifier": 7})
        self.retire()
        self.assert_kept_with_warning("another app's")

    def test_another_apps_identifier_is_kept(self) -> None:
        self.write_old({"CFBundleIdentifier": "local.example.other"})
        self.retire()
        self.assert_kept_with_warning("another app's")

    def test_a_name_that_resolves_to_the_live_bundle_is_kept(self) -> None:
        # A volume that ignores case resolves a retired name differing from `app_name`
        # only in case to the live bundle. That fold is the host's, so this test reaches
        # the same folder under another spelling on any volume: a trailing "." part, which
        # the string compare does not equate with `app_name` but the path resolves away.
        live = self.write_live()
        self.retire(f"{self.kit.layout.app_name}/.")
        self.assertTrue((live / "Contents" / "Info.plist").is_file())
        self.assertIn(f"WARNING: kept {live}: it is the installed app", self.err())

    def test_a_case_variant_of_the_live_name_is_kept_where_case_is_ignored(
        self,
    ) -> None:
        # The real fold, where the test's own temporary folder has one: the probe asks
        # this folder, not the host's default, since the two may sit on different volumes.
        probe = self.data / "case-probe"
        probe.mkdir()
        folds_case = (self.data / "CASE-PROBE").exists()
        probe.rmdir()
        if not folds_case:
            self.skipTest("this temporary folder tells names apart by case")
        live = self.write_live()
        variant = self.kit.layout.app_name.swapcase()
        mk_retire.check_retired_names((variant,))
        self.retire(variant)
        self.assertTrue((live / "Contents" / "Info.plist").is_file())
        self.assertIn("it is the installed app's own folder", self.err())
        self.assertIn("WARNING: kept", self.err())

    def test_a_removal_that_fails_is_a_warning(self) -> None:
        self.write_old({"CFBundleIdentifier": self.kit.layout.bundle_id})
        with mock.patch.object(shutil, "rmtree", side_effect=PermissionError("denied")):
            self.retire()
        self.assert_kept_with_warning("could not remove")
        self.assertIn("PermissionError", self.err())


class IdentifierPropertyTest(RetireCase):
    """Whatever an earlier Info.plist holds, retiring never raises or removes another app's."""

    @given(
        head=st.sampled_from(_PLIST_HEADS),
        tail=st.one_of(st.binary(max_size=256), st.text(max_size=256).map(str.encode)),
    )
    def test_fuzz__identifier(self, head: bytes, tail: bytes) -> None:
        raw = head + tail
        # Random bytes cannot name the layout's identifier, so every folder must stay.
        if self.kit.layout.bundle_id.encode() in raw:
            return
        try:
            self.write_old(raw)
            self.retire()
            self.assertTrue(self.old.is_dir())
        finally:
            shutil.rmtree(self.old)


class NameTest(unittest.TestCase):
    def test_plain_names_pass(self) -> None:
        mk_retire.check_retired_names(("Fuzzwarden", "Old App"))

    def test_a_name_that_is_not_one_plain_part_is_refused(self) -> None:
        for bad in ("", ".", "..", "a/b", "/abs"):
            with self.subTest(name=bad), self.assertRaisesRegex(ValueError, "retired"):
                mk_retire.check_retired_names((bad,))
