"""What the categorize suites share: a work area holding cut tapes, and fake programs.

`CategorizeCase` holds no tests. It builds `area/work/<slug>/run-01/` per tape, each with
plan.json, signals.json, a clips folder of two clips, and its splits.csv, as split leaves
them, and fakes ffmpeg, tesseract, and whisper-cli on a PATH holding nothing else.
"""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_area  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from _plan_fixtures import sample_plan  # noqa: E402 - same bootstrap
from cs_types import ClockReading, Signals  # noqa: E402 - same bootstrap

#: The programs categorize looks up, each faked by CategorizeCase.
TOOLS = ("ffmpeg", "tesseract", "whisper-cli")
fake_tool_path = _fakes.fake_tool_path
#: The year every test judges a vote against, so none depends on the calendar.
THIS_YEAR = 2026


def reading(t: float, moment: datetime | None) -> ClockReading:
    """A stamp reading at `t`: dated and timed from `moment`, or an unread stamp."""
    if moment is None:
        return ClockReading(t, None, "", None)
    text = f"{moment:%I:%M%p}\n{moment:%b %d %Y}".upper()
    return ClockReading(t, moment, text, moment.date())


def dated(day: date, hour: int, minute: int, *times: float) -> list[ClockReading]:
    """One reading of `day` at `hour:minute` at each of `times`."""
    moment = datetime(day.year, day.month, day.day, hour, minute)
    return [reading(t, moment) for t in times]


#: The sample plan's clips span 0 to 10 s and 11.5 to 30 s: clip 1 reads three stamps of
#: one day, clip 2 none, so clip 1 is dated and clip 2 is not.
JUNE_14 = date(1997, 6, 14)
READINGS = (*dated(JUNE_14, 15, 41, 1.0, 2.0, 3.0), reading(20.0, None))


@dataclasses.dataclass(frozen=True)
class Tape:
    """One cut tape in the area: its run folder, clips folder, and every input file."""

    run: Path
    clips: Path
    plan: Path
    signals: Path
    splits: Path

    def files(self) -> list[Path]:
        """Every file categorize reads for this tape: the clips, plan, signals, splits."""
        return [*sorted(self.clips.iterdir()), self.plan, self.signals, self.splits]


class CategorizeCase(_fakes.FakeToolsCase):
    """An area whose work folder holds one cut tape, `family`, and two model files."""

    def setUp(self) -> None:
        super().setUp()
        for tool in TOOLS:
            self._fake(tool, "pass\n")
        # Resolved, as categorize resolves its paths: a temporary folder may sit behind a link.
        self.work = self.tmp.resolve() / "area" / "work"
        self.tape = self.add_tape("family", READINGS)
        self.models = self.tmp.resolve() / "models"
        self.models.mkdir()
        self.model, self.vad = self.models / "model.bin", self.models / "vad.bin"
        for path in (self.model, self.vad):
            path.write_bytes(b"model")

    def add_tape(
        self, slug: str, readings: Sequence[ClockReading], *, folder: str = "clips"
    ) -> Tape:
        """Write a cut tape `slug` whose clips span the sample plan's, with `readings`."""
        plan = dataclasses.replace(sample_plan(), slug=slug)
        run = self.work / slug / "run-01"
        run.mkdir(parents=True)
        cs_plan.save_plan(run / "plan.json", plan)
        signals = Signals(
            duration=plan.tape.duration,
            step=0.5,
            junk=(),
            cuts=(),
            clock=tuple(readings),
        )
        saved = cs_signals.SignalsFile(
            tape=plan.tape, slug=slug, stamp_box=plan.stamp_box, settings={},
            tool_version="0.1.0", signals=signals,
        )  # fmt: skip
        (run / "signals.json").write_text(
            cs_signals.signals_to_text(saved), encoding="utf-8", newline="\n"
        )
        clips = run / folder
        clips.mkdir()
        rows = []
        for clip in plan.clips:
            name = cs_cut.clip_name(slug, clip.index)
            (clips / name).write_bytes(f"video of {name}".encode())
            rows.append((clip, f"{folder}/{name}"))
        (run / "splits.csv").write_bytes(cs_cut.splits_csv(rows))
        return Tape(
            run, clips, run / "plan.json", run / "signals.json", run / "splits.csv"
        )

    def prints(self, tapes: Sequence[Tape]) -> dict[Path, cs_area.InputPrint]:
        """Every input file of `tapes` and its fingerprint now."""
        return {p: cs_area.fingerprint(p) for t in tapes for p in t.files()}

    def assert_unchanged(self, before: dict[Path, cs_area.InputPrint]) -> None:
        """Every file fingerprinted in `before` is still there, byte for byte."""
        self.assertEqual({p: cs_area.fingerprint(p) for p in before}, before)

    def listing(self) -> list[str]:
        """Every path under the test's temporary folder, so a refusal can show none added."""
        return sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*"))

    def categorized(self) -> Path:
        """The folder categorize makes its run folders in."""
        return self.work / "categorized"
