"""The orchestrator suites' shared case: categorize run with its reads replaced.

`FakeReads` stands in for read_titles, describe, transcribe, and the scene service,
noting each read's scratch folder;
`OrchestratorCase` runs categorize over `_categorize_fixtures`' area with them. Neither
holds tests.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
import cs_stamp  # noqa: E402 - same bootstrap
from cs_categorize import Request, Seams  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    Scene,
    TitleRead,
    Transcript,
)
from cs_types import ClockReading  # noqa: E402 - same bootstrap

DATED = PurePosixPath("by_year/1997/1997-06-14_1541_family_clip01.mp4")
UNDATED = PurePosixPath("undated/no_date/family_clip02.mp4")
TITLE = TitleRead(("HAPPY BIRTHDAY",), "read")
SPEECH = Transcript("blow out the candles", "made")
SCENE = Scene("A child blows out candles on a cake.", "made", model="qwen2.5vl:3b")


class FakeReads:
    """Stand-ins for the reads and the scene service that note each read's scratch folder."""

    def __init__(self) -> None:
        self.title: TitleRead = TITLE
        self.speech: Transcript = SPEECH
        self.scene: Scene = SCENE
        self.scene_job = SceneJob(4242, "qwen2.5vl:3b", None)
        self.refuse: Exception | None = None
        self.stop_error: Exception | None = None
        self.described: list[Path] = []
        self.described_hidden: list[tuple[Path, ...]] = []
        self.opened: list[Settings] = []
        self.closed = 0
        self.scratches: list[Path] = []
        self.scratch_was_empty: list[bool] = []
        self.transcribed: list[Path] = []
        self.on_title: list[Path] = []
        self.on_call: Callable[[], object] = lambda: None
        self.reread_calls: list[Path] = []
        self.extra_readings: dict[str, tuple[ClockReading, ...]] = {}

    def _note(self, scratch: Path) -> None:
        self.on_call()
        self.scratches.append(scratch)
        self.scratch_was_empty.append(scratch.is_dir() and not any(scratch.iterdir()))
        # Left behind on purpose: a reused folder would hand the next read this file.
        (scratch / "text.txt").write_bytes(b"stale")

    def read_titles(
        self, source: ClipSource, *, ffmpeg: str, tesseract: str, scratch: Path
    ) -> TitleRead:
        """Note the call; return the canned title, touching each path in on_title."""
        self._note(scratch)
        for path in self.on_title:
            path.write_bytes(b"taken")
        return self.title

    def transcribe(
        self, clip: Path, *, duration: float, ffmpeg: str, whisper: str,
        model: Path, vad_model: Path, language: str, scratch: Path,
    ) -> Transcript:  # fmt: skip
        """Note the call; return the canned transcript."""
        self._note(scratch)
        self.transcribed.append(clip)
        return self.speech

    def describe(
        self, source: ClipSource, *, ffmpeg: str, port: int, model: str, scratch: Path,
        hidden: Sequence[Path] = (),
    ) -> Scene:  # fmt: skip
        """Note the call and the folders it hides; return the canned caption."""
        self._note(scratch)
        self.described.append(source.path)
        self.described_hidden.append(tuple(hidden))
        return self.scene

    @contextlib.contextmanager
    def open_scene(self, settings: Settings) -> Iterator[SceneJob]:
        """Note the open; raise `refuse` if set, else yield `scene_job` until the run ends.

        A run that ends cleanly then raises `stop_error` if set, as a server that cannot
        be stopped does.
        """
        self.opened.append(settings)
        if self.refuse is not None:
            raise self.refuse
        try:
            yield self.scene_job
        finally:
            self.closed += 1
        if self.stop_error is not None:
            raise self.stop_error

    def reread_stamp(
        self,
        source: ClipSource,
        *,
        ffmpeg: str,
        tesseract: str,
        scratch: Path,
        order: cs_stamp.DateOrder = "mdy",
    ) -> tuple[ClockReading, ...]:
        """Return canned supplementary readings for `source`, if any."""
        self.reread_calls.append(source.path)
        return self.extra_readings.get(source.path.name, ())

    def seams(self) -> Seams:
        return Seams(
            read_titles=self.read_titles, transcribe=self.transcribe,
            describe=self.describe, open_scene=self.open_scene,
            reread_stamp=self.reread_stamp,
        )  # fmt: skip


class OrchestratorCase(fx.CategorizeCase):
    def setUp(self) -> None:
        super().setUp()
        self.reads = FakeReads()
        self.reported: list[cs_categorize.ClipRecord] = []

    def settings(self, **kw: Any) -> Settings:
        return Settings(whisper_model=self.model, vad_model=self.vad, **kw)

    def run_on(
        self, *dirs: Path, settings: Settings | None = None, **kw: Any
    ) -> cs_categorize.Outcome:
        request = Request(
            clips_dirs=dirs or (self.tape.clips,),
            settings=settings or self.settings(),
            **kw,
        )
        return cs_categorize.categorize(
            request, tool_version="9.9.9", this_year=fx.THIS_YEAR,
            seams=self.reads.seams(), report=self.reported.append,
        )  # fmt: skip

    def record(self, outcome: cs_categorize.Outcome) -> dict[str, Any]:
        doc: dict[str, Any] = json.loads(
            (outcome.run_dir / cs_categorize.RECORD_NAME).read_text(encoding="utf-8")
        )
        return doc

    def assert_refused(self, error: type[Exception], *dirs: Path, **kw: Any) -> str:
        """The run raises `error` before any write; return its message."""
        before, listed = self.prints([self.tape]), self.listing()
        with self.assertRaises(error) as caught:
            self.run_on(*dirs, **kw)
        self.assertEqual(self.listing(), listed)
        self.assert_unchanged(before)
        return str(caught.exception)
