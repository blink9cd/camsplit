"""dk_quick_action_icon: the installed Quick Action wears its app's icon in Finder.

System Settings' Quick Actions list (Finder's Quick Actions > Customize…) shows a
workflow bundle by its Finder icon, which is Automator's robot unless the bundle carries
a custom one. The kit draws the
app's icon with signed_app's renderer (the one install-app uses) and sets it on the
bundle through one ``osascript`` call. Every test but the live one runs on signed_app's
scripted host and a recording runner, under a temporary home; the live one sets a real
icon on a bundle in a temporary folder and is skipped off macOS.
"""

from __future__ import annotations

import contextlib
import io
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import AppKit, make_app_kit  # noqa: E402
import app_host  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_notify  # noqa: E402 - on sys.path once _dk_app_fixtures is imported
import dk_quick_action_icon  # noqa: E402 - on sys.path once _dk_app_fixtures is imported

#: The file a custom Finder icon is kept in, inside the folder it decorates.
_ICON_FILE = "Icon\r"
_INVENTED_IMAGE = Path("/invented/AppIcon.icns")
_INVENTED_BUNDLE = Path("/invented/Library/Services/Example.workflow")


class IconRunner:
    """The runner seam: records each argv and the image it names; exits or raises."""

    def __init__(self, code: int = 0, error: Exception | None = None) -> None:
        self.argvs: list[list[str]] = []
        #: The image's bytes as they were when the call was made.
        self.images: list[bytes] = []
        self.code = code
        self.error = error

    def __call__(self, argv: Sequence[str]) -> int:
        self.argvs.append(list(argv))
        self.images.append(Path(argv[-2]).read_bytes())
        if self.error is not None:
            raise self.error
        return self.code


class SetIconArgvTest(unittest.TestCase):
    """The argv: osascript running the JavaScript, the two paths as its arguments."""

    def test_the_paths_are_arguments_never_script_text(self) -> None:
        argv = dk_quick_action_icon.set_icon_argv(_INVENTED_IMAGE, _INVENTED_BUNDLE)
        self.assertEqual(
            argv[:4],
            ["/usr/bin/osascript", "-l", "JavaScript", "-e"],
        )
        self.assertEqual(argv[4], dk_quick_action_icon.SET_ICON_SCRIPT)
        self.assertEqual(argv[5], "--")
        self.assertEqual(argv[6:], [str(_INVENTED_IMAGE), str(_INVENTED_BUNDLE)])
        self.assertNotIn("invented", argv[4])

    def test_the_script_sets_the_icon_through_nsworkspace(self) -> None:
        script = dk_quick_action_icon.SET_ICON_SCRIPT
        self.assertIn("setIconForFileOptions", script)
        self.assertIn("ObjC.import('AppKit')", script)


class SetBundleIconTest(unittest.TestCase):
    """set_bundle_icon: None when osascript accepts, the reason when it does not."""

    def call(self, run: dk_notify.Runner) -> str | None:
        """set_bundle_icon on the invented paths through *run*."""
        return dk_quick_action_icon.set_bundle_icon(
            _INVENTED_IMAGE, _INVENTED_BUNDLE, run
        )

    def test_accepted(self) -> None:
        self.assertIsNone(self.call(lambda _argv: 0))

    def test_a_nonzero_exit_is_the_reason(self) -> None:
        self.assertEqual(self.call(lambda _argv: 1), "osascript exited 1")

    def test_a_runner_error_is_the_reason_never_raised(self) -> None:
        for error in (
            OSError("invented"),
            ValueError("invented"),
            subprocess.TimeoutExpired("osascript", 10),
        ):
            with self.subTest(error=type(error).__name__):

                def raising(_argv: Sequence[str], error: Exception = error) -> int:
                    raise error

                self.assertEqual(
                    self.call(raising),
                    f"osascript could not run ({type(error).__name__})",
                )


class GiveAppIconTest(unittest.TestCase):
    """give_app_icon on the scripted host: draws the app's icon and sets it, or warns."""

    def setUp(self) -> None:
        self.kit: AppKit = make_app_kit(self)
        self.runner = IconRunner()
        self.bundle = self.kit.base.home / "Library" / "Services" / "Example.workflow"
        self.err = ""

    def give(self, manifest: dk_manifest.Manifest | None = None) -> bool:
        """give_app_icon for *manifest* (the kit's sample) on the scripted host."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            given = dk_quick_action_icon.give_app_icon(
                manifest or self.kit.manifest,
                self.bundle,
                entry=self.kit.entry,
                run=self.runner,
                host_factory=lambda _entry: self.kit.host,
            )
        self.err = err.getvalue()
        return given

    def test_the_app_icon_is_drawn_and_set_on_the_bundle(self) -> None:
        self.assertTrue(self.give())
        tools = [Path(call[0]).name for call in self.kit.icons.calls]
        self.assertEqual(tools[0], "inkscape")
        self.assertEqual(tools[-1], "iconutil")
        (argv,) = self.runner.argvs
        self.assertEqual(argv[-1], str(self.bundle))
        self.assertEqual(Path(argv[-2]).name, "AppIcon.icns")
        self.assertEqual(self.runner.images, [b"iconutil output\n"])
        self.assertEqual(self.err, "")

    def test_the_drawn_icon_is_removed_once_set(self) -> None:
        self.give()
        (argv,) = self.runner.argvs
        self.assertFalse(Path(argv[-2]).parent.exists())

    def test_both_drawings_are_rendered(self) -> None:
        self.give()
        rendered = [
            Path(call[1]).name
            for call in self.kit.icons.calls
            if Path(call[0]).name == "inkscape"
        ]
        self.assertEqual(rendered, ["app-icon.svg", "app-icon-small.svg"])

    def test_a_manifest_without_an_app_sets_nothing(self) -> None:
        bare = mock.Mock(spec=dk_manifest.Manifest, app=None)

        def no_host(_entry: Path) -> app_host.Host:
            raise AssertionError("no host is made without an app section")

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            given = dk_quick_action_icon.give_app_icon(
                bare,
                self.bundle,
                entry=self.kit.entry,
                run=self.runner,
                host_factory=no_host,
            )
        self.assertFalse(given)
        self.assertEqual(self.runner.argvs, [])
        self.assertEqual(err.getvalue(), "")

    def assert_warned(self, reason: str) -> None:
        """One warning line on stderr naming *reason*, and the set reported false."""
        self.assertEqual(
            self.err,
            f"Quick Action icon not set ({reason}); the Quick Actions list shows"
            " Automator's icon\n",
        )

    def test_a_failed_draw_warns_and_sets_nothing(self) -> None:
        self.kit.icons.fail("iconutil")
        self.assertFalse(self.give())
        self.assertEqual(self.runner.argvs, [])
        self.assertIn("Quick Action icon not set (iconutil failed", self.err)

    def test_a_refused_set_warns(self) -> None:
        self.runner.code = 1
        self.assertFalse(self.give())
        self.assert_warned("osascript exited 1")

    def test_a_set_that_cannot_run_warns(self) -> None:
        self.runner.error = OSError("invented")
        self.assertFalse(self.give())
        self.assert_warned("osascript could not run (OSError)")

    def test_an_unreadable_drawing_warns(self) -> None:
        failing = mock.patch("app_icon.build_icns", side_effect=OSError("invented"))
        with failing:
            self.assertFalse(self.give())
        self.assert_warned("invented")

    def test_without_signed_app_it_warns(self) -> None:
        with mock.patch.dict(sys.modules, {"app_icon": None}):
            self.assertFalse(self.give())
        self.assertIn("Quick Action icon not set (", self.err)
        self.assertEqual(self.runner.argvs, [])

    def test_the_real_host_is_made_when_none_is_given(self) -> None:
        import dk_app_install

        made: list[Path] = []

        def real(entry: Path) -> app_host.Host:
            made.append(entry)
            return self.kit.host

        with mock.patch.object(dk_app_install, "real_host_for", real):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                given = dk_quick_action_icon.give_app_icon(
                    self.kit.manifest,
                    self.bundle,
                    entry=self.kit.entry,
                    run=self.runner,
                )
        self.assertTrue(given)
        self.assertEqual(made, [self.kit.entry])


def _png(side: int) -> bytes:
    """A solid *side*-pixel square RGB PNG, built here so the test needs no image file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    rows = b"".join(b"\x00" + b"\x30\x60\x90" * side for _ in range(side))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


@unittest.skipUnless(sys.platform == "darwin", "sets a Finder icon through AppKit")
class LiveSetIconTest(unittest.TestCase):
    """The real osascript call writes the bundle's ``Icon\\r`` file, in a temp folder."""

    def test_the_real_call_writes_the_icon_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "AppIcon.png"
            image.write_bytes(_png(64))
            bundle = Path(folder) / "Example.workflow"
            (bundle / "Contents").mkdir(parents=True)
            reason = dk_quick_action_icon.set_bundle_icon(
                image, bundle, dk_notify.real_run
            )
            self.assertIsNone(reason)
            self.assertTrue((bundle / _ICON_FILE).is_file())

    def test_the_real_call_reports_an_unreadable_image(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "Example.workflow"
            bundle.mkdir()
            reason = dk_quick_action_icon.set_bundle_icon(
                Path(folder) / "missing.png", bundle, dk_notify.real_run
            )
            self.assertEqual(reason, "osascript exited 1")
            self.assertFalse((bundle / _ICON_FILE).exists())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
