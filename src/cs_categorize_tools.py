"""What categorize needs before its first clip: the programs' paths, and the transcript rule.

`require_tools` finds ffmpeg and tesseract, which every run needs, and decides the
transcript under its setting. `off` makes none. `require` needs whisper-cli and both model
files, and raises MissingToolError (exit 2) naming the first one missing. `auto` makes a
transcript when all three are installed, and otherwise has every clip record a skipped
transcript saying what is missing and where it goes. Only "not installed" is a skip: a
transcript that is attempted and fails still fails its clip.

`scene_service` holds a private Ollama server open for the run when the scene caption is
not off, and under `auto` yields the skip every clip records when Ollama, its models
folder, or the model is missing.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cs_ollama_server
import cs_proc
import cs_transcribe
from cs_categorize_record import Settings
from cs_categorize_types import Scene, Transcript
from cs_errors import MissingToolError, ServiceError

#: The names categorize looks programs up by.
FFMPEG, TESSERACT, WHISPER = "ffmpeg", "tesseract", "whisper-cli"
#: The transcript of every clip when --no-transcript is given.
TRANSCRIPT_OFF = Transcript("", "skipped", "--no-transcript")
#: The scene caption of every clip when --no-scene is given.
SCENE_OFF = Scene("", "skipped", "--no-scene")
#: The prefix of the temporary folder holding the server's log for one run.
LOG_PREFIX = "camsplit-ollama-"
#: The error of a clean run whose server could not be stopped; `kind` is the failure's type.
STOP_FAILED = "the Ollama server could not be stopped: {kind}"


@dataclass(frozen=True)
class Tools:
    """The programs' absolute paths, and the transcript every clip records instead of one.

    `whisper` is empty, and `transcript_skip` set, when this run makes no transcript.
    """

    ffmpeg: str
    tesseract: str
    whisper: str
    transcript_skip: Transcript | None


def require_tools(settings: Settings) -> Tools:
    """Every program's path and the transcript decision; MissingToolError if one is refused."""
    ffmpeg = cs_proc.require_tool(FFMPEG)
    tesseract = cs_proc.require_tool(TESSERACT)
    whisper, skip = whisper_or_skip(settings)
    return Tools(ffmpeg, tesseract, whisper, skip)


def whisper_or_skip(settings: Settings) -> tuple[str, Transcript | None]:
    """whisper-cli's path and None when a transcript is made; else "" and the skip recorded.

    Under `require` a missing program or model raises MissingToolError, naming the file
    and the option that sets it, as categorize did before the transcript was optional.
    """
    if settings.transcript == "off":
        return "", TRANSCRIPT_OFF
    if settings.transcript == "require":
        whisper = cs_proc.require_tool(WHISPER)
        cs_transcribe.check_models(settings.whisper_model, settings.vad_model)
        return whisper, None
    found = shutil.which(WHISPER)
    if found is None:
        return "", Transcript("", "skipped", cs_transcribe.NO_WHISPER)
    reason = cs_transcribe.missing_model(settings.whisper_model, settings.vad_model)
    if reason is not None:
        return "", Transcript("", "skipped", reason)
    return found, None


@dataclass(frozen=True)
class SceneJob:
    """The run's caption service: its server's port and model, or every clip's skip.

    `hidden` holds the folders no caption's reason may name: the models folder, as
    named and as resolved.
    """

    port: int
    model: str
    skip: Scene | None
    hidden: tuple[Path, ...] = ()


@contextmanager
def scene_service(settings: Settings) -> Iterator[SceneJob]:
    """The run's caption service, its private server stopped when the run ends.

    A hosted model raises UsageError before anything starts. Under `require` a missing
    Ollama, models folder, or model raises MissingToolError; under `auto` it becomes the
    skip every clip records; under `off` nothing is started.

    A server that cannot be stopped never hides the run's own outcome: a run that raised
    keeps its error, the failed stop added as a note, and a run that ended cleanly gets
    ServiceError only once it is done, so its record is already written.
    """
    model = settings.caption_model
    if settings.scene == "off":
        yield SceneJob(0, model, SCENE_OFF)
        return
    cs_ollama_server.refuse_cloud(model)
    hidden = cs_ollama_server.models_hidden(settings.ollama_models)
    with tempfile.TemporaryDirectory(prefix=LOG_PREFIX) as logs:
        # The server goes into `held` as `start` returns it, inside the try that stops
        # it, so no interrupt can land between its start and the code that stops it.
        held: list[cs_ollama_server.Server] = []
        try:
            skip = _open_server(settings, Path(logs), held, hidden)
            yield SceneJob(held[0].port if held else 0, model, skip, hidden)
        except BaseException as exc:
            for server in held:
                cs_ollama_server.stop_keeping(server, exc)
            held.clear()
            raise
        finally:
            # Only a run that ended cleanly still holds its server here.
            _stop_held(held)


def _open_server(
    settings: Settings,
    log_dir: Path,
    held: list[cs_ollama_server.Server],
    hidden: Sequence[Path],
) -> Scene | None:
    """Start a server into `held` and return None, or return the skip under `auto`.

    A refusal's reason names no folder of `hidden`.

    A server that started but lacks the model is stopped, and `held` emptied, before
    the skip is returned. Under `require` the refusal is raised with the server still
    in `held`, for the caller to stop.
    """
    try:
        held.append(cs_ollama_server.start(settings.ollama_models, log_dir=log_dir))
    except MissingToolError as exc:
        return _skipped(settings, exc)
    try:
        cs_ollama_server.require_model(held[0].port, settings.caption_model, hidden)
    except MissingToolError as exc:
        skip = _skipped(settings, exc)
        _stop_held(held)
        return skip
    return None


def _stop_held(held: list[cs_ollama_server.Server]) -> None:
    """Stop every server in `held` and empty it; ServiceError naming a stop that fails.

    The error names only the failure's type, since its text may name a folder of the
    machine. `held` is emptied before it is raised, so the server is not stopped twice.
    """
    for server in held:
        try:
            server.stop()
        # Any failure to stop (a wait past its bound, a tree kill refused) is reported.
        except Exception as failed:
            held.clear()
            raise ServiceError(
                STOP_FAILED.format(kind=type(failed).__name__)
            ) from failed
    held.clear()


def _skipped(settings: Settings, exc: MissingToolError) -> Scene:
    """The skip every clip records under `auto`; under `require`, `exc` raised again."""
    if settings.scene == "require":
        raise exc
    return Scene("", "skipped", str(exc), settings.caption_model)
