"""The hand run in samples/clean.md: its command lines, and the output it shows.

The lines are checked as text, and the `clean` lines are parsed by camsplit's own parser,
but none is run here: the run needs the README's split first, and the live clean suite
already runs `clean` over aged synthetic clips. Each output block must name every
demo clip the README's split cuts, in order: the second run, with `--audio`, writes the
next free folder.
"""

from __future__ import annotations

import re
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import camsplit  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cut  # noqa: E402 - same bootstrap

SAMPLE = ROOT / "samples" / "clean.md"
#: The sample's command lines, in order.
MKDIR = 'mkdir -p "$DEMO/work/demo_aged/run-01/clips"'
AGE = (
    'for clip in "$DEMO"/work/demo/run-01/clips/*.mp4; do ffmpeg -v error -nostdin -n '
    '-i "$clip" -vf "noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,'
    'chromashift=cbh=3:crh=3,drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill" '
    "-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a copy "
    '"$DEMO/work/demo_aged/run-01/clips/$(basename "$clip")"; done'
)
CLEAN = '"$PY" camsplit.py clean --clips-dir "$DEMO/work/demo_aged/run-01/clips"'
CLEAN_NO_AUDIO = (
    '"$PY" camsplit.py clean --clips-dir "$DEMO/work/demo_aged/run-01/clips" --no-audio'
)
#: How many clips the README's split cuts from the demo tape.
DEMO_CLIPS = 4


def _sample() -> str:
    """The sample's text."""
    return SAMPLE.read_text(encoding="utf-8")


def _blocks(kind: str) -> list[str]:
    """The contents of every fenced block of `kind` in the sample, in order."""
    return re.findall(rf"```{kind}\n(.*?)```", _sample(), re.DOTALL)


class CleanSampleTests(unittest.TestCase):
    def test_the_sample_holds_the_four_lines_in_order(self) -> None:
        lines = [line for block in _blocks("bash") for line in block.splitlines()]
        self.assertEqual(lines, [MKDIR, AGE, CLEAN, CLEAN_NO_AUDIO])

    def test_the_clean_line_is_one_camsplit_accepts(self) -> None:
        argv = shlex.split(CLEAN.replace("$DEMO", "demo"))[2:]
        args = camsplit.build_parser().parse_args(argv)
        self.assertEqual(args.clips_dir, Path("demo/work/demo_aged/run-01/clips"))
        self.assertTrue(args.audio)

    def test_the_no_audio_line_is_the_clean_line_without_audio(self) -> None:
        argv = shlex.split(CLEAN_NO_AUDIO.replace("$DEMO", "demo"))[2:]
        args = camsplit.build_parser().parse_args(argv)
        self.assertEqual(args.clips_dir, Path("demo/work/demo_aged/run-01/clips"))
        self.assertFalse(args.audio)

    def test_each_output_names_every_demo_clip_then_its_folder(self) -> None:
        names = [cs_cut.clip_name("demo", i) for i in range(1, DEMO_CLIPS + 1)]
        clips = [
            f"OK {name} (not deinterlaced: idet read it undetermined)" for name in names
        ]
        self.assertEqual(
            [block.splitlines() for block in _blocks("text")],
            [
                [*clips, "-> $DEMO/work/demo_aged/run-01/clean"],
                [*clips, "-> $DEMO/work/demo_aged/run-01/clean-2"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
