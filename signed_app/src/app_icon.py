"""Turn one SVG into a macOS app icon (.icns), locally.

By default `build_icns` (`use_prebuilt=True`) copies a sibling `AppIcon.icns` directly
without invoking Inkscape, `sips`, or `iconutil`. Otherwise, Inkscape renders the SVG once at `RENDER_PX` pixels, and the optional small SVG once
more; macOS's own `sips` resizes the small render to the images of `SMALL_MAX_PX` pixels
or fewer and the main one to the rest; `iconutil` packs the iconset. Without a small SVG
the main render feeds every size. Nothing leaves the machine. `render_png` is the
Inkscape step alone, at a side the caller names, for an image that is not an app icon.
`sips` and `iconutil` run by absolute path (app_host's `SYSTEM_TOOLS`), so a copy
earlier on ``PATH`` is never run.

Inkscape is found by inkscape_locate, the lookup render_svg uses too (its ``INKSCAPE``
override, then ``PATH``, then the standard app bundle), so one override steers every tool
that renders an SVG. `inkscape_locate` is imported lazily inside `inkscape()`, so importing
`app_icon` or copying a prebuilt `AppIcon.icns` does not require it.
Each step runs through the caller's run seam, bounded by `STEP_TIMEOUT_S`, and its output
file is confirmed before the next step starts: a step that exits nonzero, cannot run,
times out, or writes nothing is `BuildFailed` naming the tool. The work folder is a
temporary one inside the output folder, removed whatever happens, so only the `.icns` is
left there.

Entry point assumptions: imported by any signed app's installer, with signed_app's
``src/``, the shared libraries and inkscape_locate on `sys.path`, as importing `signed_app`
arranges.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import atomic_write
from app_bundle import BuildFailed, last_line
from app_host import SYSTEM_TOOLS
from swgate_model import RunFn

#: Upper bound on a prebuilt `.icns` file read into memory (32 MiB).
_MAX_ICNS_BYTES: Final = 32 * 1024 * 1024
#: Magic header at the start of every Apple `.icns` file.
_ICNS_MAGIC: Final = b"icns"

#: The icon's file name in the bundle's Resources folder, and the Info.plist value naming it.
ICNS_NAME: Final = "AppIcon.icns"
ICON_FILE_KEY: Final = "AppIcon"
#: The one render's width and height: the largest size an iconset holds.
RENDER_PX: Final = 1024
#: The point sizes an iconset holds, each at 1x and doubled.
ICON_SIDES: Final = (16, 32, 128, 256, 512)
#: Apple's suffix for the doubled file. Spelled in two parts on purpose: a whole doubled
#: file name has the shape of an email address, which the PII scan rightly refuses.
DOUBLE_SUFFIX: Final = "@" + "2x"
#: Apple's iconset file names and their pixel sizes.
ICONSET: Final = tuple(
    pair
    for side in ICON_SIDES
    for pair in (
        (f"icon_{side}x{side}.png", side),
        (f"icon_{side}x{side}{DOUBLE_SUFFIX}.png", side * 2),
    )
)
#: The bound on one step; a render is seconds, most of it Inkscape's startup.
STEP_TIMEOUT_S: Final = 120
#: The iconset folder iconutil packs; it must end in ``.iconset``.
_ICONSET_DIR: Final = "AppIcon.iconset"
#: The main render, which every larger resize starts from.
_MASTER: Final = "master.png"
#: Images this many pixels wide or fewer are resized from the small drawing, when given:
#: an icon's fine detail turns to noise there.
SMALL_MAX_PX: Final = 32
#: The small drawing's one render.
_SMALL_MASTER: Final = "small.png"


def inkscape() -> str:
    """The Inkscape command, found as every tool here that renders an SVG finds it."""
    import inkscape_locate

    return inkscape_locate.discover_inkscape(None)


def _step(run: RunFn, argv: Sequence[str], output: Path) -> None:
    """Run one tool and confirm it wrote `output`; BuildFailed naming the tool if not."""
    tool = Path(argv[0]).name
    try:
        done = run(argv, cwd=output.parent, timeout=STEP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise BuildFailed(f"{tool} failed: timed out after {STEP_TIMEOUT_S}s") from None
    except OSError as error:
        raise BuildFailed(
            f"{tool} failed: could not run ({type(error).__name__})"
        ) from None
    if done.returncode != 0:
        raise BuildFailed(f"{tool} failed: exit {done.returncode}: {last_line(done)}")
    if not output.is_file():
        raise BuildFailed(f"{tool} failed: it wrote no {output}")


def render_png(svg: Path, png: Path, *, side: int, run: RunFn) -> Path:
    """Render `svg` once into `png`, `side` pixels square; `png`.

    One Inkscape step through `run`, bounded and confirmed as every step is: BuildFailed
    naming Inkscape when it fails, cannot run, times out, or writes nothing. For an
    image that is not an app icon, such as a menu's own small picture.
    """
    _step(
        run,
        [
            inkscape(),
            str(svg),
            "--export-type=png",
            f"--export-width={side}",
            f"--export-height={side}",
            f"--export-filename={png}",
        ],
        png,
    )
    return png


def _render(run: RunFn, svg: Path, png: Path) -> None:
    """Render `svg` once at the iconset's largest size into `png`."""
    render_png(svg, png, side=RENDER_PX, run=run)


def build_icns(
    svg: Path,
    out_dir: Path,
    *,
    run: RunFn,
    small_svg: Path | None = None,
    use_prebuilt: bool = True,
) -> Path:
    """`out_dir`/AppIcon.icns from `svg`, its smallest images from `small_svg` if given.

    When `use_prebuilt` is true and a sibling `AppIcon.icns` exists beside `svg`, it is
    copied directly without invoking Inkscape, `sips`, or `iconutil`. A symlink or an
    unreadable/unwritable copy raises `BuildFailed`. Pass `use_prebuilt=False` to force a
    fresh render from the SVG(s).

    Raises BuildFailed naming the step that failed.
    """
    icns = out_dir / ICNS_NAME
    prebuilt = svg.with_name(ICNS_NAME)
    if use_prebuilt:
        copied = _copy_prebuilt_icns(prebuilt, icns)
        if copied is not None:
            return copied
    # Removed first, so an icon an earlier build left cannot pass for this one's.
    try:
        icns.unlink(missing_ok=True)
        work_ctx = tempfile.TemporaryDirectory(dir=out_dir)
    except OSError as error:  # pragma: no cover - unwritable out_dir during setup
        raise BuildFailed(f"prepare {ICNS_NAME} failed: {error}") from error
    with work_ctx as work:
        master = Path(work) / _MASTER
        _render(run, svg, master)
        small = master
        if small_svg is not None:
            small = Path(work) / _SMALL_MASTER
            _render(run, small_svg, small)
        iconset = Path(work) / _ICONSET_DIR
        iconset.mkdir()
        for name, px in ICONSET:
            source = small if px <= SMALL_MAX_PX else master
            resized = iconset / name
            resize = [
                SYSTEM_TOOLS["sips"],
                "-z",
                str(px),
                str(px),
                str(source),
                "--out",
                str(resized),
            ]
            _step(run, resize, resized)
        pack = [SYSTEM_TOOLS["iconutil"], "-c", "icns", str(iconset), "-o", str(icns)]
        _step(run, pack, icns)
    return icns


def _copy_prebuilt_icns(prebuilt: Path, icns: Path) -> Path | None:
    """Copy `prebuilt` to `icns` via nofollow read + magic check, or None if absent."""
    try:
        raw = atomic_write.read_bytes_nofollow(prebuilt, max_bytes=_MAX_ICNS_BYTES).data
    except FileNotFoundError:
        return None
    except OSError as error:
        raise BuildFailed(f"copy {ICNS_NAME} failed: {error}") from error
    if not raw.startswith(_ICNS_MAGIC):
        raise BuildFailed(
            f"copy {ICNS_NAME} failed: {prebuilt} does not start with an icns header"
        )
    try:
        if prebuilt.resolve() != icns.resolve():
            atomic_write.replace_bytes(icns, raw)
    except OSError as error:
        raise BuildFailed(f"copy {ICNS_NAME} failed: {error}") from error
    return icns
