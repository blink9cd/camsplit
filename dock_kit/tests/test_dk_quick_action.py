"""dk_quick_action: the Finder Quick Action bundle built from a manifest, and installed.

Every bundle is written under a temporary home, never under the real one. The script
line itself, and its behavioral run through a real ``/bin/zsh``, are in
``test_dk_script_line``.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import sys
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _dk_state  # noqa: E402, F401 - puts src/ and atomic_write on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402 - shared fixture
import dk_quick_action  # noqa: E402 - on sys.path once _dk_state is imported


def info_of(files: dict[str, bytes]) -> dict[str, Any]:
    """The parsed Info.plist of a built bundle."""
    parsed: dict[str, Any] = plistlib.loads(files["Contents/Info.plist"])
    return parsed


def document_of(files: dict[str, bytes]) -> dict[str, Any]:
    """The parsed document.wflow of a built bundle."""
    parsed: dict[str, Any] = plistlib.loads(files["Contents/document.wflow"])
    return parsed


def service_of(files: dict[str, bytes]) -> dict[str, Any]:
    """The one NSServices entry of a built bundle."""
    (service,) = info_of(files)["NSServices"]
    entry: dict[str, Any] = service
    return entry


def shell_action_of(files: dict[str, bytes]) -> dict[str, Any]:
    """The one action of a built bundle's workflow document."""
    (step,) = document_of(files)["actions"]
    action: dict[str, Any] = step["action"]
    return action


class QuickActionCase(ManifestCase):
    """A ManifestCase with a temporary home and a fake entry argv."""

    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.manifest = self.load(sample_document())
        self.entry_argv = ["/usr/bin/python3", str(self.root / "tool" / "entry.py")]
        self.services = self.home / "Library" / "Services"

    def bundle(self) -> Path:
        """Where the sample manifest's bundle goes under the temporary home."""
        return self.services / "Find lyrics.workflow"

    def foreign_bundle(self, info: dict[str, Any] | bytes) -> Path:
        """A bundle at the target whose Info.plist holds *info* (bytes kept as is)."""
        target = self.bundle()
        (target / "Contents").mkdir(parents=True)
        data = info if isinstance(info, bytes) else plistlib.dumps(info)
        (target / "Contents" / "Info.plist").write_bytes(data)
        return target

    def leftovers(self) -> list[str]:
        """Every name in the Services folder other than the bundle itself."""
        return sorted(p.name for p in self.services.iterdir() if p != self.bundle())


class WorkflowPathTests(QuickActionCase):
    """The bundle lives in the home's Services folder, named for the menu title."""

    def test_workflow_path(self) -> None:
        self.assertEqual(
            dk_quick_action.workflow_path(self.manifest, self.home), self.bundle()
        )

    def test_a_title_holding_a_slash_is_refused(self) -> None:
        manifest = self.load(sample_document(action_title="../escape"))
        with self.assertRaisesRegex(dk_quick_action.QuickActionError, "title"):
            dk_quick_action.workflow_path(manifest, self.home)

    def test_a_title_holding_a_control_character_is_refused(self) -> None:
        manifest = self.load(sample_document(action_title="Find\nlyrics"))
        with self.assertRaisesRegex(dk_quick_action.QuickActionError, "title"):
            dk_quick_action.workflow_path(manifest, self.home)


class SendFileTypesTests(QuickActionCase):
    """The send types come from what the manifest accepts."""

    def accepting(self, folders: bool, extensions: list[str]) -> list[str]:
        """The send types of the sample manifest accepting *folders* and *extensions*."""
        accepts = {"folders": folders, "extensions": extensions}
        manifest = self.load(sample_document(accepts=accepts))
        files = dk_quick_action.build_workflow(manifest, self.entry_argv)
        types: list[str] = service_of(files)["NSSendFileTypes"]
        self.assertEqual(types, dk_quick_action.send_file_types(manifest.accepts))
        return types

    def test_folders_only(self) -> None:
        self.assertEqual(self.accepting(True, []), ["public.folder"])

    def test_mp3_only(self) -> None:
        self.assertEqual(self.accepting(False, [".mp3"]), ["public.mp3"])

    def test_folders_and_mp3(self) -> None:
        self.assertEqual(
            self.accepting(True, [".mp3", ".flac", ".ogg", ".opus"]),
            [
                "public.folder",
                "public.mp3",
                "org.xiph.flac",
                "org.xiph.ogg",
                "org.xiph.opus",
            ],
        )

    def test_unknown_extensions_fall_back_to_data_once(self) -> None:
        self.assertEqual(
            self.accepting(False, [".tar.gz", ".mp3", ".xyz"]),
            ["public.data", "public.mp3"],
        )


class InfoPlistTests(QuickActionCase):
    """Info.plist registers one Finder-only service under the menu title."""

    def test_the_two_files(self) -> None:
        files = dk_quick_action.build_workflow(self.manifest, self.entry_argv)
        self.assertEqual(
            sorted(files), ["Contents/Info.plist", "Contents/document.wflow"]
        )

    def test_the_service(self) -> None:
        files = dk_quick_action.build_workflow(self.manifest, self.entry_argv)
        service = service_of(files)
        self.assertEqual(service["NSMenuItem"], {"default": "Find lyrics"})
        self.assertEqual(service["NSMessage"], "runWorkflowAsService")
        self.assertEqual(
            service["NSRequiredContext"],
            {"NSApplicationIdentifier": "com.apple.finder"},
        )

    def test_the_marker_and_name(self) -> None:
        info = info_of(dk_quick_action.build_workflow(self.manifest, self.entry_argv))
        self.assertIs(info[dk_quick_action.MARKER_KEY], True)
        self.assertEqual(info["CFBundleName"], "Find lyrics")
        self.assertNotIn("lyricstool", dk_quick_action.MARKER_KEY.lower())

    def test_build_is_deterministic(self) -> None:
        self.assertEqual(
            dk_quick_action.build_workflow(self.manifest, self.entry_argv),
            dk_quick_action.build_workflow(self.manifest, self.entry_argv),
        )


class DocumentTests(QuickActionCase):
    """document.wflow holds one Run Shell Script action taking input as arguments."""

    def test_the_shell_action(self) -> None:
        files = dk_quick_action.build_workflow(self.manifest, self.entry_argv)
        action = shell_action_of(files)
        self.assertEqual(action["BundleIdentifier"], "com.apple.RunShellScript")
        parameters = action["ActionParameters"]
        self.assertEqual(parameters["inputMethod"], 1)
        self.assertEqual(parameters["shell"], "/bin/zsh")
        self.assertEqual(
            parameters["COMMAND_STRING"], dk_quick_action.script_line(self.entry_argv)
        )
        names = sorted(arg["name"] for arg in action["arguments"].values())
        self.assertEqual(names, sorted(parameters))

    def test_the_workflow_is_a_finder_quick_action(self) -> None:
        document = document_of(
            dk_quick_action.build_workflow(self.manifest, self.entry_argv)
        )
        metadata = document["workflowMetaData"]
        self.assertEqual(
            metadata["workflowTypeIdentifier"], "com.apple.Automator.servicesMenu"
        )
        self.assertEqual(metadata["serviceApplicationBundleID"], "com.apple.finder")
        self.assertEqual(document["connectors"], {})

    def test_an_empty_entry_is_refused(self) -> None:
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.build_workflow(self.manifest, [])


class InstallTests(QuickActionCase):
    """install writes the bundle whole, over nothing or over its own earlier copy."""

    def test_install_writes_the_bundle(self) -> None:
        path = dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(path, self.bundle())
        for relative, data in dk_quick_action.build_workflow(
            self.manifest, self.entry_argv
        ).items():
            self.assertEqual((path / relative).read_bytes(), data)
        self.assertEqual(self.leftovers(), [])

    def test_install_replaces_its_own_earlier_bundle(self) -> None:
        dk_quick_action.install(self.manifest, ["/old/python", "/old/entry"], self.home)
        (self.bundle() / "Contents" / "stray").write_bytes(b"old")
        dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        action = shell_action_of(
            {
                "Contents/document.wflow": (
                    self.bundle() / "Contents" / "document.wflow"
                ).read_bytes()
            }
        )
        self.assertIn(self.entry_argv[1], action["ActionParameters"]["COMMAND_STRING"])
        self.assertFalse((self.bundle() / "Contents" / "stray").exists())
        self.assertEqual(self.leftovers(), [])

    def test_install_refuses_a_plain_file(self) -> None:
        self.services.mkdir(parents=True)
        self.bundle().write_bytes(b"mine")
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(self.bundle().read_bytes(), b"mine")
        self.assertEqual(self.leftovers(), [])

    def test_install_refuses_a_symlink(self) -> None:
        self.services.mkdir(parents=True)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.bundle().symlink_to(elsewhere)
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertTrue(self.bundle().is_symlink())

    def test_install_refuses_a_bundle_it_did_not_write(self) -> None:
        target = self.foreign_bundle({"CFBundleName": "Find lyrics"})
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(
            sorted(p.name for p in (target / "Contents").iterdir()), ["Info.plist"]
        )

    def test_a_failed_write_leaves_nothing(self) -> None:
        with (
            mock.patch.object(
                dk_quick_action.atomic_write,
                "create_bytes",
                side_effect=OSError("full"),
            ),
            self.assertRaises(OSError),
        ):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(list(self.services.iterdir()), [])

    def test_a_failed_swap_restores_the_earlier_bundle(self) -> None:
        dk_quick_action.install(self.manifest, ["/old/python", "/old/entry"], self.home)
        before = (self.bundle() / "Contents" / "document.wflow").read_bytes()
        real_rename = os.rename

        def refuse_the_new_bundle(source: str | Path, target: str | Path) -> None:
            if Path(source).name.endswith(".partial"):
                raise OSError("refused")
            real_rename(source, target)

        with (
            mock.patch.object(dk_quick_action.os, "rename", refuse_the_new_bundle),
            self.assertRaises(OSError),
        ):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(
            (self.bundle() / "Contents" / "document.wflow").read_bytes(), before
        )
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_swap_into_an_empty_target_leaves_nothing(self) -> None:
        with (
            mock.patch.object(dk_quick_action.os, "rename", side_effect=OSError("no")),
            self.assertRaises(OSError),
        ):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertEqual(list(self.services.iterdir()), [])

    def plant_after_staging(self, plant: Callable[[], object]) -> None:
        """Run install with *plant* called once the bundle is staged, before the swap."""
        real_stage = dk_quick_action._stage_bundle

        def stage_then_plant(target: Path, files: Mapping[str, bytes]) -> Path:
            staging = real_stage(target, files)
            plant()
            return staging

        with (
            mock.patch.object(dk_quick_action, "_stage_bundle", stage_then_plant),
            self.assertRaises(dk_quick_action.QuickActionError),
        ):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)

    def test_a_foreign_bundle_planted_before_the_swap_survives(self) -> None:
        self.plant_after_staging(
            lambda: self.foreign_bundle({"CFBundleName": "Find lyrics"})
        )
        info = plistlib.loads((self.bundle() / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(info, {"CFBundleName": "Find lyrics"})
        self.assertEqual(self.leftovers(), [])

    def test_a_kit_bundle_swapped_for_a_foreign_one_survives(self) -> None:
        dk_quick_action.install(self.manifest, ["/old/python", "/old/entry"], self.home)

        def swap_for_foreign() -> None:
            shutil.rmtree(self.bundle())
            self.foreign_bundle({"CFBundleName": "someone's own"})

        self.plant_after_staging(swap_for_foreign)
        info = plistlib.loads((self.bundle() / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(info, {"CFBundleName": "someone's own"})
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_cleanup_of_the_old_bundle_raises_its_own_error(self) -> None:
        dk_quick_action.install(self.manifest, ["/old/python", "/old/entry"], self.home)
        real_rmtree = shutil.rmtree

        def refuse_the_old_bundle(path: str | Path) -> None:
            if Path(path).name.endswith(".retired"):
                raise PermissionError("old bundle is busy")
            real_rmtree(path)

        with (
            mock.patch.object(dk_quick_action.shutil, "rmtree", refuse_the_old_bundle),
            self.assertRaisesRegex(PermissionError, "old bundle is busy"),
        ):
            dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertTrue(dk_quick_action.is_kit_bundle(self.bundle()))
        action = shell_action_of(
            {
                "Contents/document.wflow": (
                    self.bundle() / "Contents" / "document.wflow"
                ).read_bytes()
            }
        )
        self.assertIn(self.entry_argv[1], action["ActionParameters"]["COMMAND_STRING"])
        self.assertEqual(
            [name for name in self.leftovers() if not name.endswith(".retired")], []
        )


class UninstallTests(QuickActionCase):
    """uninstall removes only a bundle this kit wrote."""

    def test_nothing_installed(self) -> None:
        self.assertFalse(dk_quick_action.uninstall(self.manifest, self.home))

    def test_removes_its_own_bundle(self) -> None:
        dk_quick_action.install(self.manifest, self.entry_argv, self.home)
        self.assertTrue(dk_quick_action.uninstall(self.manifest, self.home))
        self.assertFalse(os.path.lexists(self.bundle()))

    def test_refuses_a_bundle_without_the_marker(self) -> None:
        target = self.foreign_bundle({"CFBundleName": "Find lyrics"})
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.uninstall(self.manifest, self.home)
        self.assertTrue((target / "Contents" / "Info.plist").exists())

    def test_refuses_a_false_marker(self) -> None:
        self.foreign_bundle({dk_quick_action.MARKER_KEY: False})
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.uninstall(self.manifest, self.home)

    def test_refuses_a_bundle_with_no_info_plist(self) -> None:
        (self.bundle() / "Contents").mkdir(parents=True)
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.uninstall(self.manifest, self.home)

    def test_refuses_a_plain_file(self) -> None:
        self.services.mkdir(parents=True)
        self.bundle().write_bytes(b"mine")
        with self.assertRaises(dk_quick_action.QuickActionError):
            dk_quick_action.uninstall(self.manifest, self.home)
        self.assertEqual(self.bundle().read_bytes(), b"mine")


class CarriesMarkerTests(unittest.TestCase):
    """carries_marker reads the marker from Info.plist bytes, refusing anything else."""

    def test_the_marker(self) -> None:
        marked = plistlib.dumps({dk_quick_action.MARKER_KEY: True})
        self.assertTrue(dk_quick_action.carries_marker(marked))

    def test_not_a_plist(self) -> None:
        self.assertFalse(dk_quick_action.carries_marker(b"not a plist"))

    def test_not_a_dictionary(self) -> None:
        marked_list = plistlib.dumps([dk_quick_action.MARKER_KEY])
        self.assertFalse(dk_quick_action.carries_marker(marked_list))

    def test_a_truthy_marker_that_is_not_true(self) -> None:
        self.assertFalse(
            dk_quick_action.carries_marker(
                plistlib.dumps({dk_quick_action.MARKER_KEY: 1})
            )
        )

    def test_an_oversized_info_plist_is_not_read(self) -> None:
        with TemporaryDirectory() as scratch:
            bundle = Path(scratch) / "big.workflow"
            (bundle / "Contents").mkdir(parents=True)
            padding = "x" * dk_quick_action.MAX_INFO_PLIST_BYTES
            (bundle / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps({dk_quick_action.MARKER_KEY: True, "pad": padding})
            )
            self.assertFalse(dk_quick_action.is_kit_bundle(bundle))

    @given(st.binary(max_size=512))
    def test_fuzz_carries_marker(self, raw: bytes) -> None:
        self.assertIsInstance(dk_quick_action.carries_marker(raw), bool)

    @given(st.binary(max_size=64))
    def test_binary_plist_bodies_never_raise(self, tail: bytes) -> None:
        # A binary-plist header steers the parser past its first refusal into the body.
        self.assertIsInstance(dk_quick_action.carries_marker(b"bplist00" + tail), bool)
