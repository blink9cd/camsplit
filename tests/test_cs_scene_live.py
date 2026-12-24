"""A live scene caption: camsplit's own Ollama server captions a synthetic clip.

It runs only where ffmpeg and ollama are on PATH and the caption model has been pulled
into the models folder: CAMSPLIT_OLLAMA_MODELS when set, else camsplit's default Ollama
models folder. It starts camsplit's own private server on a free loopback port, never
one already running, and stops it. The first request loads the model from disk, which
takes about a minute.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_ollama_server  # noqa: E402 - import follows the sys.path bootstrap above
import cs_scene  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_categorize_record import (  # noqa: E402 - same bootstrap
    DEFAULT_CAPTION_MODEL,
    default_ollama_models,
)
from cs_categorize_types import ClipSource  # noqa: E402 - same bootstrap
from cs_synth import Segment  # noqa: E402 - same bootstrap

#: Names a models folder other than camsplit's default for this test.
MODELS_ENV = "CAMSPLIT_OLLAMA_MODELS"
#: Where Ollama keeps a pulled library model's manifest inside its models folder.
MANIFEST = ("manifests", "registry.ollama.ai", "library")
CLIP_S = 4.0
#: The synthetic clip's frame size: a DV tape's picture.
WIDTH, HEIGHT = 720, 480
#: The one recording the clip holds, its stamp starting at this moment.
RECIPE = (Segment("rec", CLIP_S, datetime(1997, 6, 14, 15, 41, 7), 0),)


def models_folder() -> Path:
    """The models folder this test serves: MODELS_ENV when set, else camsplit's default."""
    named = os.environ.get(MODELS_ENV)
    return Path(named) if named else default_ollama_models()


def pulled(folder: Path, model: str) -> bool:
    """True when `folder` holds the manifest of library model `model` (`name:tag`)."""
    name, _, tag = model.partition(":")
    return folder.joinpath(*MANIFEST, name, tag or "latest").is_file()


def _missing() -> str | None:
    """Why the live caption cannot run here, or None when it can."""
    for program in ("ffmpeg", "ollama"):
        if shutil.which(program) is None:
            return f"{program} is not on PATH"
    if not pulled(models_folder(), DEFAULT_CAPTION_MODEL):
        return (
            f"{DEFAULT_CAPTION_MODEL} is not pulled into the models folder "
            f"(set {MODELS_ENV} to name another)"
        )
    return None


SKIP_REASON = _missing()


@unittest.skipIf(SKIP_REASON is not None, SKIP_REASON or "")
class LiveSceneTests(unittest.TestCase):
    def test_a_synthetic_clip_gets_one_cleaned_line_from_the_model(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        clip = cs_synth_write.write_tape(
            tmp / "synth_clip01.mp4", RECIPE, width=WIDTH, height=HEIGHT
        )
        source = ClipSource(clip, "synth", "synth.mp4", 1, 0.0, CLIP_S, None)
        logs = tmp / "logs"
        logs.mkdir()
        scratch = tmp / "scratch"
        scratch.mkdir()
        server = cs_ollama_server.start(models_folder(), log_dir=logs)
        # A cleanup, so the server stops even when an assertion below fails; stop is
        # safe to repeat, and the finally stops it before the process is inspected.
        self.addCleanup(server.stop)
        try:
            cs_ollama_server.require_model(server.port, DEFAULT_CAPTION_MODEL)
            scene = cs_scene.describe(
                source,
                ffmpeg=shutil.which("ffmpeg") or "ffmpeg",
                port=server.port,
                model=DEFAULT_CAPTION_MODEL,
                scratch=scratch,
            )
        finally:
            server.stop()
        # Shown before it is judged, so a caption that fails an assertion below is
        # still there to read in a verbose run.
        print(f"\ncaption: {scene.text}", file=sys.stderr)
        self.assertEqual(
            (scene.status, scene.model), ("made", DEFAULT_CAPTION_MODEL), scene.detail
        )
        self.assertTrue(scene.text)
        self.assertLessEqual(len(scene.text), cs_scene.MAX_CAPTION_CHARS)
        self.assertEqual(scene.text.splitlines(), [scene.text])
        self.assertIsNotNone(server.process.poll())


if __name__ == "__main__":
    unittest.main()
