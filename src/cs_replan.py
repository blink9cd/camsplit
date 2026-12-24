"""`replan`: decide again from a run's saved signals.json, without reading the tape.

Only the pure decide step runs, so a change to it, or to its thresholds, is measured in
seconds instead of a whole analyze. The new plan goes to the next free run folder under
`<work>/<slug>/`, as analyze's would (nothing is ever overwritten), and
is the plan analyze would have written for the same signals and settings, but for one
more key in its settings: `replanned_from`, the signals file it was decided from, named
by its run folder and file name only (as plan.json names its tape), so no machine's
folders above it are recorded. No report is written, because its thumbnails are cut
from the tape, which replan never reads.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import cs_analyze
import cs_area
import cs_plan
import cs_signals
from cs_decide import DecideConfig

#: The plan settings key naming the signals file a replanned plan was decided from.
REPLANNED_FROM = "replanned_from"


def recorded_name(signals: Path) -> str:
    """`signals` as `replanned_from` records it: `<its folder's name>/<its name>`.

    Resolved first, so a relative path given from inside its run folder still names
    that folder.
    """
    resolved = signals.resolve()
    return f"{resolved.parent.name}/{resolved.name}"


def replan(
    signals: Path, work: Path, decide: DecideConfig, *, tool_version: str
) -> Path:
    """Decide on the signals file `signals` at `decide`; return the new run folder.

    The file is read and checked, and the work folder is checked (never inside an input
    folder, nor the signals file's own folder, nor a file), before any folder is made. The plan
    keeps analyze's other settings as the file records them; `tool_version` is this
    run's. Raises InputError for an unreadable or malformed file, UsageError for a
    refused work folder.
    """
    saved = cs_signals.load_signals(signals)
    cs_area.refuse_a_file_as_work(work)
    tape_dir = work / saved.slug
    for target in (work, tape_dir):
        cs_area.check_output_allowed(target, [signals])
    settings = {
        **saved.settings,
        "decide": asdict(decide),
        REPLANNED_FROM: recorded_name(signals),
    }
    plan = cs_signals.plan_from_signals(saved, decide, settings, tool_version)
    cs_area.mark_work_root(work)
    run = cs_area.new_run_dir(tape_dir)
    cs_plan.save_plan(run / cs_analyze.PLAN_NAME, plan)
    return run
