"""Static CLI help text, epilogs, and command metadata for `camsplit.py`.

Kept separate from `cs_commands` so the command runners stay concise while every
help constant and `COMMAND_TEXT` entry remains importable from either module.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

import cs_recipe
import cs_synth_write

#: The help epilog: what must be in place before any command runs.
EPILOG = (
    "Run `%(prog)s COMMAND --help` for a command's own options. Prerequisites: the "
    "Python release that requires-python names and the pinned [project].dependencies, "
    "both in the pyproject.toml beside this file, and ffmpeg, ffprobe, and tesseract on PATH."
)
#: The synth help epilog: the one program synth runs.
SYNTH_EPILOG = (
    "Prerequisites: ffmpeg on PATH, built with libx264 and the aac encoder; synth "
    "exits 2 naming it when it is missing."
)
#: synth's option help, beside the seed type; each names its option's limit.
RECIPE_HELP = (
    "a JSON list of segments, each {kind, seconds, epoch, pattern}, at most "
    f"{cs_recipe.MAX_RECIPE_S} s in all; omitted, the built-in demo recipe"
)
WIDTH_HELP = f"frame width, even, at most {cs_synth_write.MAX_SIDE_PX}"
HEIGHT_HELP = f"frame height, even, at most {cs_synth_write.MAX_SIDE_PX}"
SEED_HELP = "seed for snow and noise, a whole number of 0 or more"
#: The analyze help epilog: the programs it runs and where it writes.
ANALYZE_EPILOG = (
    "Prerequisites: ffmpeg, ffprobe, and tesseract on PATH; analyze exits 2 naming a "
    "missing one before any tape is read. Each tape's results go to a new "
    "WORK/<slug>/run-NN folder: signals.json (for replan), plan.json, and report.html "
    "with its thumbs."
)
#: The replan help epilog: what it reads, and where it writes.
REPLAN_EPILOG = (
    "Prerequisites: none beyond Python; replan reads only the signals.json an analyze "
    "run wrote, never the tape. The plan goes to a new WORK/<slug>/run-NN folder, with "
    "no report.html: the report's thumbnails need the tape."
)
#: The cut help epilog: the programs it runs and where it writes.
CUT_EPILOG = (
    "Prerequisites: ffmpeg, built with libx264 and the aac encoder, and ffprobe on "
    "PATH; cut exits 2 naming a missing one. The clips go to a new clips folder beside "
    "the plan (clips-2 when clips is taken), listed in a new splits.csv beside it."
)
#: The split help epilog: analyze's programs, and the split outputs.
SPLIT_EPILOG = (
    "Prerequisites: ffmpeg (with libx264 and aac), ffprobe, and tesseract on PATH; split "
    "exits 2 naming a missing one before any tape is read. Each tape's results go to a "
    "new WORK/<slug>/run-NN folder: analyze's signals.json, plan.json, and report.html, "
    "then cut's clips folder and splits.csv, and clean's clean folder (unless --no-clean)."
)
#: The evaluate help epilog: the programs it runs and where it writes.
EVALUATE_EPILOG = (
    "Give --hand-dir, --truth, or both. Prerequisites: ffmpeg and ffprobe on PATH; "
    "evaluate exits 2 naming a missing one. The result goes to a new evaluate.json "
    "beside the plan (evaluate-2.json when evaluate.json is taken). Exits 1 when the "
    "recall is below --min-recall: the list's with --truth, else the hand cuts'."
)


@dataclasses.dataclass(frozen=True)
class CommandText:
    """A command's one-line help, its --help description, and its epilog."""

    help: str
    description: str
    epilog: str


#: Each command's one-line help, its --help description, and its epilog, by name.
COMMAND_TEXT: Mapping[str, CommandText] = {
    "synth": CommandText(
        help="write a synthetic test tape and its .truth.json",
        description=(
            "Write a synthetic tape with a burned-in date stamp, and beside it the "
            "ground truth (OUT with the suffix .truth.json). Refuses an existing file."
        ),
        epilog=SYNTH_EPILOG,
    ),
    "analyze": CommandText(
        help="find each tape's recordings; write its plan.json and report.html",
        description=(
            "Find every recording boundary on each tape and write the plan to cut it "
            "by, with a review page. Tapes are only read; a tape that fails is "
            "reported and the rest still run."
        ),
        epilog=ANALYZE_EPILOG,
    ),
    "replan": CommandText(
        help="decide again from a run's signals.json; write a new plan.json",
        description=(
            "Run only the decision step again, on the signals an analyze run saved, "
            "and write the plan to a new run folder. The tape is never read."
        ),
        epilog=REPLAN_EPILOG,
    ),
    "cut": CommandText(
        help="encode one clip per planned recording; write splits.csv",
        description=(
            "Encode each clip a plan.json names from its tape, confirm each lasts its "
            "planned span and has audio, and list them in splits.csv. The tape is only "
            "read; a plan made for another tape is refused, and nothing is overwritten."
        ),
        epilog=CUT_EPILOG,
    ),
    "split": CommandText(
        help="analyze each tape, cut it into clips, and clean them",
        description=(
            "Run analyze, cut by the plan it writes, and clean the clips (video and "
            "audio, unless --no-clean) on each tape. Tapes are only read; a tape that "
            "fails is reported and the rest still run."
        ),
        epilog=SPLIT_EPILOG,
    ),
    "evaluate": CommandText(
        help="score a plan against hand-split clips, a reviewed list, or both",
        description=(
            "Score the plan's boundaries against your hand-made clips of the "
            "tape (each located by its picture; the junctions between them are the "
            "reference cuts), a reviewed boundary list for the tape, or both. Every "
            "input is only read."
        ),
        epilog=EVALUATE_EPILOG,
    ),
}
