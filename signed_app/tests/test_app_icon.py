"""app_icon: one SVG rendered once, resized to every iconset size, packed as .icns.

The three tools are `_app_fixtures`' `IconTools` fake, which records each call and writes the
output it names; nothing else may be called. Inkscape is found through inkscape_locate (render_svg's
lookup too), pointed at an invented path by its ``INKSCAPE`` variable. One live test renders a
two-line SVG with the real tools, into a temporary folder only, when all three are found.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_icon  # noqa: E402 - on sys.path once _app_fixtures is imported
import bounded_run  # noqa: E402 - on sys.path once _app_fixtures is imported

#: An invented Inkscape, as its override variable would name it.
_INKSCAPE = "/opt/example/bin/inkscape"
#: A two-line tile: enough for every tool to have something real to draw.
_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">\n'
    '<rect width="24" height="24" rx="5.4" fill="#008080"/></svg>\n'
)
#: The two macOS tools the live test needs beside Inkscape.
_LIVE_TOOLS = ("sips", "iconutil")


def _no_other_tool(
    argv: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    """Fail the test: the icon step runs only its three tools."""
    raise AssertionError(f"unexpected call {list(argv)} in {cwd} ({timeout} s)")


class IconCase(unittest.TestCase):
    """An SVG and an output folder in a temporary root, and a fresh fake."""

    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        self.svg = root / "tile.svg"
        self.svg.write_text(_SVG, encoding="utf-8", newline="\n")
        self.out = root / "out"
        self.out.mkdir()
        self.fake = fx.IconTools(_no_other_tool)
        patched = mock.patch.dict(os.environ, {"INKSCAPE": _INKSCAPE})
        patched.start()
        self.addCleanup(patched.stop)

    def failure(self) -> str:
        """The BuildFailed message `build_icns` raises."""
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            app_icon.build_icns(self.svg, self.out, run=self.fake.run)
        return str(caught.exception)


class IconsetTest(unittest.TestCase):
    """The names and sizes are Apple's, and the two keys the bundle uses are fixed."""

    def test_the_iconset_holds_every_apple_size(self) -> None:
        double = app_icon.DOUBLE_SUFFIX
        want = {}
        for side in (16, 32, 128, 256, 512):
            want[f"icon_{side}x{side}.png"] = side
            want[f"icon_{side}x{side}{double}.png"] = side * 2
        self.assertEqual(want, dict(app_icon.ICONSET))
        self.assertEqual("@" + "2x", double)

    def test_the_bundle_names(self) -> None:
        self.assertEqual(app_icon.ICNS_NAME, "AppIcon.icns")
        self.assertEqual(app_icon.ICON_FILE_KEY, "AppIcon")


class BuildIcnsTest(IconCase):
    """One render, ten resizes, one pack, each step's output confirmed."""

    def test_one_render_then_resizes_then_iconutil(self) -> None:
        out = app_icon.build_icns(self.svg, self.out, run=self.fake.run)
        tools = [argv[0] for argv in self.fake.calls]
        self.assertEqual("inkscape", Path(tools[0]).name)
        # By absolute path: never whichever sips or iconutil is first on PATH.
        self.assertEqual(["/usr/bin/sips"] * 10, tools[1:11])
        self.assertEqual("/usr/bin/iconutil", tools[11])
        self.assertEqual(self.out / "AppIcon.icns", out)

    def test_inkscape_is_inkscape_locate_s_and_renders_at_1024(self) -> None:
        app_icon.build_icns(self.svg, self.out, run=self.fake.run)
        render = self.fake.calls[0]
        self.assertEqual(render[:3], [_INKSCAPE, str(self.svg), "--export-type=png"])
        self.assertIn("--export-width=1024", render)
        self.assertIn("--export-height=1024", render)

    def test_each_resize_names_its_size_and_file(self) -> None:
        app_icon.build_icns(self.svg, self.out, run=self.fake.run)
        resizes = self.fake.calls[1:11]
        for (name, px), argv in zip(app_icon.ICONSET, resizes, strict=True):
            with self.subTest(name=name):
                self.assertEqual(argv[1:4], ["-z", str(px), str(px)])
                self.assertEqual(Path(argv[-1]).name, name)

    def test_only_the_icns_is_left_in_the_folder(self) -> None:
        app_icon.build_icns(self.svg, self.out, run=self.fake.run)
        self.assertEqual([p.name for p in self.out.iterdir()], ["AppIcon.icns"])

    def test_a_failed_step_raises_build_failed_naming_the_tool(self) -> None:
        self.fake.fail("sips")
        with self.assertRaisesRegex(app_bundle.BuildFailed, "sips"):
            app_icon.build_icns(self.svg, self.out, run=self.fake.run)

    def test_a_failure_names_the_exit_and_the_tool_s_last_line(self) -> None:
        self.fake.fail("iconutil")
        self.assertEqual(
            self.failure(), "iconutil failed: exit 1: iconutil: invented failure"
        )

    def test_a_silent_failure_says_so(self) -> None:
        def mute(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout  # a tool that fails and writes nothing
            return fx.done(list(argv), 3)

        self.fake.run = mute  # type: ignore[method-assign]
        self.assertEqual(self.failure(), "inkscape failed: exit 3: no output")

    def test_a_tool_that_cannot_run_fails_naming_it(self) -> None:
        for error, reason in (
            (FileNotFoundError(2, "absent"), "could not run (FileNotFoundError)"),
            (
                subprocess.TimeoutExpired("x", 1),
                f"timed out after {app_icon.STEP_TIMEOUT_S}s",
            ),
        ):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch.object(self.fake, "run", side_effect=error),
            ):
                self.assertEqual(self.failure(), f"inkscape failed: {reason}")

    def test_a_step_that_writes_nothing_fails(self) -> None:
        def silent(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout  # a tool that exits 0 and writes nothing
            return fx.done(list(argv), 0)

        self.fake.run = silent  # type: ignore[method-assign]
        self.assertRegex(
            self.failure(), r"^inkscape failed: it wrote no .*master\.png$"
        )

    def test_a_stale_icns_cannot_pass_for_this_run_s(self) -> None:
        stale = self.out / app_icon.ICNS_NAME
        stale.write_bytes(b"an earlier build\n")
        self.fake.fail("iconutil")
        self.failure()
        self.assertFalse(stale.exists())


class RenderPngTest(IconCase):
    """render_png: one SVG drawn once at a side the caller names, through the seam."""

    def test_render_png_asks_for_the_side(self) -> None:
        png = self.out / "menu.png"
        answered = app_icon.render_png(self.svg, png, side=36, run=self.fake.run)
        self.assertEqual(answered, png)
        (render,) = self.fake.calls
        self.assertEqual(render[:3], [_INKSCAPE, str(self.svg), "--export-type=png"])
        self.assertIn("--export-width=36", render)
        self.assertIn("--export-height=36", render)
        self.assertIn(f"--export-filename={png}", render)
        self.assertTrue(png.is_file())

    def test_a_failed_render_raises_build_failed(self) -> None:
        self.fake.fail("inkscape")
        with self.assertRaisesRegex(app_bundle.BuildFailed, "^inkscape failed"):
            app_icon.render_png(
                self.svg, self.out / "menu.png", side=36, run=self.fake.run
            )


class SmallDrawingTest(IconCase):
    """A second SVG supplies the images of 32 pixels or fewer."""

    def run_build(self, *, small: bool) -> list[list[str]]:
        """Every argv `build_icns` ran, with or without the small SVG."""
        small_svg = self.svg.with_name("small.svg")
        small_svg.write_text(_SVG, encoding="utf-8", newline="\n")
        app_icon.build_icns(
            self.svg,
            self.out,
            run=self.fake.run,
            small_svg=small_svg if small else None,
        )
        return self.fake.calls

    def test_without_small_svg_one_render_feeds_every_size(self) -> None:
        calls = self.run_build(small=False)
        renders = [argv for argv in calls if argv[0].endswith("inkscape")]
        self.assertEqual(1, len(renders))

    def test_small_svg_renders_a_second_master(self) -> None:
        calls = self.run_build(small=True)
        renders = [argv for argv in calls if argv[0].endswith("inkscape")]
        self.assertEqual(2, len(renders))
        self.assertTrue(renders[1][1].endswith("small.svg"))

    def test_small_sizes_resize_from_the_small_master(self) -> None:
        calls = self.run_build(small=True)
        sources = {
            Path(argv[-1]).name: Path(argv[-3]).name
            for argv in calls
            if Path(argv[0]).name == "sips"
        }
        for name, px in app_icon.ICONSET:
            expected = "small.png" if px <= app_icon.SMALL_MAX_PX else "master.png"
            self.assertEqual(expected, sources[name], name)

    def test_the_small_master_is_rendered_at_1024_too(self) -> None:
        renders = [c for c in self.run_build(small=True) if c[0].endswith("inkscape")]
        self.assertIn("--export-width=1024", renders[1])
        self.assertIn("--export-height=1024", renders[1])


def _real_run(
    argv: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run one real tool, bounded, as the launcher's real host runs swift and codesign."""
    return bounded_run.run_bounded(
        argv, timeout=timeout, cwd=cwd, env=app_host.tool_environment(os.environ)
    )


def _live_tools_found() -> bool:
    """Whether Inkscape, found as the build finds it, and sips and iconutil all run here.

    Inkscape is judged by the locator's answer, so one reached only through its app
    bundle or the INKSCAPE override still counts; `which` accepts that absolute path.
    """
    tools = (app_icon.inkscape(), *_LIVE_TOOLS)
    return all(shutil.which(tool) for tool in tools)


def _pixel_width(png: Path) -> int:
    """`png`'s width in pixels, as sips reports it."""
    argv = ["sips", "-g", "pixelWidth", str(png)]
    done = _real_run(argv, cwd=png.parent, timeout=app_icon.STEP_TIMEOUT_S)
    return int(done.stdout.split("pixelWidth:")[1].split()[0])


@unittest.skipUnless(
    _live_tools_found(),
    "needs Inkscape (as inkscape_locate finds it), sips and iconutil",
)
class LiveIconTest(unittest.TestCase):
    """The real tools turn a two-line SVG into an .icns that unpacks to ten PNGs."""

    def assert_round_trip(self, root: Path, *, small: bool) -> None:
        """Build from the tile (and a small one if `small`) and unpack the result."""
        svg = root / "tile.svg"
        svg.write_text(_SVG, encoding="utf-8", newline="\n")
        small_svg = root / "small.svg" if small else None
        if small_svg is not None:
            small_svg.write_text(_SVG, encoding="utf-8", newline="\n")
        icns = app_icon.build_icns(svg, root, run=_real_run, small_svg=small_svg)
        unpacked = root / "check.iconset"
        argv = ["iconutil", "-c", "iconset", str(icns), "-o", str(unpacked)]
        done = _real_run(argv, cwd=root, timeout=app_icon.STEP_TIMEOUT_S)
        self.assertEqual(done.returncode, 0, done.stderr)
        names = sorted(p.name for p in unpacked.glob("*.png"))
        self.assertEqual(names, sorted(dict(app_icon.ICONSET)))
        for name in (
            "icon_16x16.png",
            f"icon_512x512{app_icon.DOUBLE_SUFFIX}.png",
        ):
            with self.subTest(png=name):
                want = dict(app_icon.ICONSET)[name]
                self.assertEqual(_pixel_width(unpacked / name), want)

    def test_a_real_icns_round_trips_to_ten_pngs(self) -> None:
        for small in (False, True):
            with self.subTest(small=small), tempfile.TemporaryDirectory() as folder:
                self.assert_round_trip(Path(folder), small=small)


class PrebuiltIcnsTest(IconCase):
    """A sibling AppIcon.icns is copied directly unless use_prebuilt=False."""

    def test_copies_sibling_prebuilt_icns_without_running_tools(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"icns-prebuilt-bytes")
        out = app_icon.build_icns(self.svg, self.out, run=_no_other_tool)
        self.assertEqual(out, self.out / app_icon.ICNS_NAME)
        self.assertEqual(out.read_bytes(), b"icns-prebuilt-bytes")

    def test_keeps_sibling_prebuilt_icns_in_place_when_out_dir_matches(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"icns-in-place")
        out = app_icon.build_icns(self.svg, self.svg.parent, run=_no_other_tool)
        self.assertEqual(out, prebuilt)
        self.assertEqual(out.read_bytes(), b"icns-in-place")

    def test_use_prebuilt_false_ignores_sibling_and_runs_tools(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"icns-stale-bytes")
        out = app_icon.build_icns(
            self.svg, self.out, run=self.fake.run, use_prebuilt=False
        )
        self.assertEqual(out, self.out / app_icon.ICNS_NAME)
        self.assertNotEqual(out.read_bytes(), b"icns-stale-bytes")
        self.assertTrue(any(_INKSCAPE in call for call in self.fake.calls))

    def test_prebuilt_icns_without_magic_header_raises_build_failed(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"not-an-icns-file")
        with self.assertRaisesRegex(app_bundle.BuildFailed, "icns"):
            app_icon.build_icns(self.svg, self.out, run=_no_other_tool)

    @unittest.skipIf(sys.platform == "win32", "symlinks require elevated rights")
    def test_symlink_prebuilt_icns_raises_build_failed(self) -> None:
        target = self.svg.with_name("elsewhere.icns")
        target.write_bytes(b"icns-elsewhere")
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.symlink_to(target)
        with self.assertRaisesRegex(app_bundle.BuildFailed, "symbolic link|symlink"):
            app_icon.build_icns(self.svg, self.out, run=_no_other_tool)

    def test_prebuilt_copy_oserror_raises_build_failed(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"icns-prebuilt-bytes")
        with (
            mock.patch.object(
                app_icon.atomic_write,
                "replace_bytes",
                side_effect=PermissionError("nope"),
            ),
            self.assertRaisesRegex(app_bundle.BuildFailed, "copy AppIcon.icns failed"),
        ):
            app_icon.build_icns(self.svg, self.out, run=_no_other_tool)

    def test_app_icon_imports_without_inkscape_locate(self) -> None:
        probe = "_app_icon_no_inkscape_probe"
        src = Path(__file__).resolve().parent.parent / "src" / "app_icon.py"
        mod_spec = importlib.util.spec_from_file_location(probe, src)
        assert mod_spec is not None and mod_spec.loader is not None
        module = importlib.util.module_from_spec(mod_spec)
        sys.modules[probe] = module
        try:
            with mock.patch.dict(sys.modules, {"inkscape_locate": None}):
                mod_spec.loader.exec_module(module)
        finally:
            sys.modules.pop(probe, None)
        self.assertTrue(hasattr(module, "build_icns"))

    def test_prebuilt_icns_does_not_import_inkscape_locate(self) -> None:
        prebuilt = self.svg.with_name(app_icon.ICNS_NAME)
        prebuilt.write_bytes(b"icns-prebuilt-bytes")
        with mock.patch.dict(sys.modules, {"inkscape_locate": None}):
            out = app_icon.build_icns(self.svg, self.out, run=_no_other_tool)
        self.assertEqual(out.read_bytes(), b"icns-prebuilt-bytes")

    def test_svg_fallback_imports_inkscape_locate(self) -> None:
        with (
            mock.patch.dict(sys.modules, {"inkscape_locate": None}),
            self.assertRaises(ModuleNotFoundError),
        ):
            app_icon.build_icns(self.svg, self.out, run=self.fake.run)


if __name__ == "__main__":
    unittest.main()
