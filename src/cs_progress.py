"""The `--progress-lines` option of `split` and `categorize`, and the lines it prints.

With the option, `split` prints `tape: step <n> of 8` as each of a tape's steps starts,
then `cut: clip <n> of <total>` before each clip is encoded, and `categorize` prints
`clips: clip <n> of <total>` before each clip, each on stdout and flushed at once, so a
caller reading the output as it comes can drive a progress bar. A reader matches them as
`^(tape|cut|clips): (step|clip) <n> of <total>$`, so the forms are a contract. Without
the option nothing here prints: every announce is `silent`.
"""

from __future__ import annotations

import argparse
import itertools
import sys
from collections.abc import Callable
from typing import Final

#: split's steps per tape: audio, features, cuts, stamp, clock, plan, report, cut.
SPLIT_STEPS: Final = 8
#: What a step calls as it starts; it prints a line, or nothing.
Announce = Callable[[], None]
#: categorize's per-clip hook: the clip's number across the run, and the run's total.
OnClip = Callable[[int, int], None]
#: The option's help, the same for both commands.
OPTION_HELP = "prints one line per step as it starts, for a progress bar"


def silent() -> None:
    """The announce that prints nothing: every command without --progress-lines."""


def step_counter(
    label: str, noun: str, total: int, out: Callable[[str], None]
) -> Announce:
    """An announce that prints `<label>: <noun> <n> of <total>` for n = 1, 2, ..."""
    numbers = itertools.count(1)

    def announce() -> None:
        """Print the next step's line through `out`."""
        out(f"{label}: {noun} {next(numbers)} of {total}")

    return announce


def cut_line(n: int, total: int) -> str:
    """The line split prints before encoding a clip: `cut: clip <n> of <total>`."""
    return f"cut: clip {n} of {total}"


def print_cut_progress(n: int, total: int) -> None:
    """Print `cut: clip <n> of <total>` before a clip encodes, flushed."""
    print_flushed(cut_line(n, total))


def clip_line(n: int, total: int) -> str:
    """The line categorize prints: `clips: clip <n> of <total>`."""
    return f"clips: clip {n} of {total}"


def clip_counter(on_clip: OnClip | None, total: int) -> Announce:
    """An announce telling `on_clip` each clip's number and `total`; silent without one."""
    if on_clip is None:
        return silent
    hook = on_clip
    numbers = itertools.count(1)

    def announce() -> None:
        """Hand the next clip's number and the total to the hook."""
        hook(next(numbers), total)

    return announce


def print_flushed(line: str) -> None:
    """Print a progress line to stdout and flush it, so a reader sees it as it starts."""
    print(line, file=sys.stdout, flush=True)


def add_option(parser: argparse.ArgumentParser) -> None:
    """Add `--progress-lines`, off unless given, to a command's parser."""
    parser.add_argument("--progress-lines", action="store_true", help=OPTION_HELP)
