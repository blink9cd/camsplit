"""The `clean` command: its parser and options, and its runner, which prints each clip.

The options are one per cleanup step, each checked by its type or its list of words
before the run starts, plus cut's two x264 options and the audio switch; the run itself
is cs_clean_run's.
"""

from __future__ import annotations

import argparse
import functools
import sys
from pathlib import Path

import cs_clean
import cs_clean_run
import cs_commands
import cs_cut
import cs_proc
from cs_names import printable
from cs_clean import CleanSettings
from cs_clean_record import ClipResult

#: What clean needs on PATH, checked before any clip is read.
TOOLS = ("ffmpeg", "ffprobe")
HELP = "clean every clip of a clips folder into a new clean folder beside it"
DESCRIPTION = (
    "Clean each clip of a clips folder: deinterlace it when idet reads it interlaced, "
    "mask the head-switching band along the bottom, shift the chroma left, and take "
    "the grain down, re-encoding the video and filtering the audio through the chosen "
    "audio chain unless --no-audio copies it unchanged. The clips are only read; a clip "
    "that fails is reported and the rest still run."
)
EPILOG = (
    "Prerequisites: ffmpeg, built with libx264 and the aac encoder, and ffprobe on "
    "PATH; clean exits 2 naming a missing one. The cleaned clips keep their names, "
    "in a new clean folder beside the clips folder (clean-2 when clean is taken), "
    "with clean.json beside them. Exits 1 when any clip failed or changed during "
    "the run."
)


def register[P: argparse.ArgumentParser](
    commands: argparse._SubParsersAction[P], *, tool_version: str
) -> None:
    """Add `clean`; `tool_version` is recorded in each clean.json."""
    clean = commands.add_parser(
        "clean", help=HELP, description=DESCRIPTION, epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )  # fmt: skip
    clean.add_argument(
        "--clips-dir", type=Path, required=True, metavar="DIR",
        help=f"the folder of {cs_clean.CLIP_SUFFIX} clips to clean",
    )  # fmt: skip
    _add_step_options(clean)
    _add_encode_options(clean)
    clean.set_defaults(handler=functools.partial(run_clean, tool_version=tool_version))


def _add_step_options(parser: argparse.ArgumentParser) -> None:
    """One option per cleanup step, in the order the steps run."""
    parser.add_argument(
        "--deinterlace", choices=cs_clean.DEINTERLACE_MODES,
        default=cs_clean.DEFAULT_DEINTERLACE,
        help="bwdif per clip: auto when idet reads the clip interlaced, or on, or off",
    )  # fmt: skip
    parser.add_argument(
        "--band-lines", metavar="LINES", default=cs_clean.DEFAULT_BAND_LINES,
        type=cs_clean.whole_number_option(0, cs_clean.MAX_BAND_LINES),
        help=f"lines of head-switching band to mask in black at the bottom, 0 to "
        f"{cs_clean.MAX_BAND_LINES}; 0 masks none",
    )  # fmt: skip
    parser.add_argument(
        "--chroma-shift", metavar="PIXELS", default=cs_clean.DEFAULT_CHROMA_SHIFT,
        type=cs_clean.whole_number_option(0, cs_clean.MAX_CHROMA_SHIFT),
        help=f"pixels to shift the color left, 0 to {cs_clean.MAX_CHROMA_SHIFT}; "
        "0 shifts none",
    )  # fmt: skip
    parser.add_argument(
        "--denoise", choices=tuple(cs_clean.DENOISE_FILTERS),
        default=cs_clean.DEFAULT_DENOISE,
        help="light runs hqdn3d=2:1.5:3:2.25; none runs no denoiser",
    )  # fmt: skip


def _add_encode_options(parser: argparse.ArgumentParser) -> None:
    """The two x264 options cut takes, with its defaults, and the audio switch."""
    parser.add_argument(
        "--crf", metavar="CRF", default=cs_cut.DEFAULT_CRF,
        type=cs_clean.whole_number_option(cs_cut.CRF_MIN, cs_cut.CRF_MAX),
        help=f"x264 quality, {cs_cut.CRF_MIN} to {cs_cut.CRF_MAX}: lower is better "
        "and larger",
    )  # fmt: skip
    parser.add_argument(
        "--preset", choices=cs_cut.X264_PRESETS, metavar="PRESET", default="medium",
        help="x264 speed preset, ultrafast to placebo: slower packs smaller",
    )  # fmt: skip
    audio = parser.add_mutually_exclusive_group()
    audio.add_argument(
        "--audio", dest="audio", action="store_true", default=True,
        help="filter every audio stream through the chosen chain "
        f"({cs_clean.AUDIO_CHAIN}) into AAC at {cs_clean.AUDIO_BITRATE}",
    )  # fmt: skip
    audio.add_argument(
        "--no-audio", dest="audio", action="store_false", default=argparse.SUPPRESS,
        help="copy every audio stream unchanged instead of filtering it",
    )  # fmt: skip


def settings_from(args: argparse.Namespace) -> CleanSettings:
    """The run's settings from the parsed options, each checked again on construction."""
    return CleanSettings(
        deinterlace=args.deinterlace,
        band_lines=args.band_lines,
        chroma_shift=args.chroma_shift,
        denoise=args.denoise,
        crf=args.crf,
        preset=args.preset,
        audio=args.audio,
    )


def _print_result(result: ClipResult) -> None:
    """Print one clip's OK or FAIL line: the command's result, so stdout.

    The name and the reason are printed escaped, so no name can forge a line.
    """
    name = printable(result.name)
    if not result.ok:
        print(f"FAIL {name}: {printable(result.reason or '')}", file=sys.stdout)
        return
    choice = result.deinterlace
    assert choice is not None  # every cleaned clip had its choice made
    note = cs_clean.clip_note(choice, result.idet)
    print(f"OK {name} ({note})", file=sys.stdout)


def run_clean(args: argparse.Namespace, *, tool_version: str) -> int:
    """Handle `clean`: check the tools, run, and print each clip, then the folder.

    Returns 0 when every clip was cleaned and 1 when any failed; a clip that changed
    raises, and exits 1, after clean.json is written.
    """
    for tool in TOOLS:
        cs_proc.require_tool(tool)
    folder, run = cs_clean_run.clean_clips(
        args.clips_dir,
        settings_from(args),
        tool_version=tool_version,
        report=_print_result,
    )
    for skipped in run.skipped:
        print(f"SKIP {printable(skipped.name)}: {skipped.reason}", file=sys.stdout)
    print(f"-> {printable(str(folder))}", file=sys.stdout)
    return 0 if all(r.ok for r in run.results) else 1
