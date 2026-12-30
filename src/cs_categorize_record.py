"""What categorize records: its settings, each clip's outcome, and categorize.json.

`Settings` holds the command line's choices and `ClipRecord` one clip's outcome; both are
written into the run's record by `record_doc`, which is pure. `tape_files` names every file
a clips folder's run reads, which is what the record fingerprints.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import cs_area
import cs_transcribe
from cs_categorize_types import (
    ClipSource,
    DateVote,
    Flag,
    Need,
    Scene,
    TapeInputs,
    TitleRead,
    Transcript,
)

#: The share of a clip's readings its winning day needs, by default, to be trusted.
DEFAULT_MIN_CONFIDENCE = 0.8
#: The spoken language Whisper is told, by default.
DEFAULT_LANGUAGE = "en"
#: The local vision model the scene caption asks, by default.
DEFAULT_CAPTION_MODEL = "qwen2.5vl:3b"
#: The folder of Ollama models inside camsplit's models folder, by default.
OLLAMA_FOLDER = "ollama"
#: The record's layout version, raised when a key changes meaning.
SCHEMA_VERSION = 2


def default_model() -> Path:
    """The Whisper model categorize uses when no option names one."""
    return cs_transcribe.models_folder() / cs_transcribe.MODEL_NAME


def default_vad_model() -> Path:
    """The voice activity model categorize uses when no option names one."""
    return cs_transcribe.models_folder() / cs_transcribe.VAD_MODEL_NAME


def default_ollama_models() -> Path:
    """The Ollama models folder categorize's server reads when no option names one."""
    return cs_transcribe.models_folder() / OLLAMA_FOLDER


@dataclass(frozen=True)
class Settings:
    """How clips are judged and described: the command line's choices."""

    min_confidence: float = DEFAULT_MIN_CONFIDENCE
    link: bool = False
    transcript: Need = "auto"
    whisper_model: Path = field(default_factory=default_model)
    vad_model: Path = field(default_factory=default_vad_model)
    language: str = DEFAULT_LANGUAGE
    scene: Need = "auto"
    caption_model: str = DEFAULT_CAPTION_MODEL
    ollama_models: Path = field(default_factory=default_ollama_models)
    clean_names: bool = False
    separate_notes: bool = False
    reset_years: tuple[int, ...] = ()


@dataclass(frozen=True)
class ClipRecord:
    """One clip's outcome: where its copy went, its vote, its reads, and why it failed.

    A clip no splits row names has no source span, so no vote, destination, or reads.
    `reason` is None when the clip passed. `scene` is the clip's caption, None for an
    unmatched clip.
    """

    source: Path
    clip: ClipSource | None
    destination: PurePosixPath | None
    vote: DateVote | None
    flags: tuple[Flag, ...]
    title: TitleRead | None
    transcript: Transcript | None
    reason: str | None
    scene: Scene | None = None

    @property
    def ok(self) -> bool:
        """True when the clip passed: its copy and text record were published.

        A clip fails when its copy or text record failed, a read failed, a read's scratch
        folder was left behind, or no splits row names it (an unmatched clip).
        """
        return self.reason is None


def tape_files(tape: TapeInputs) -> list[Path]:
    """Every file categorize reads for `tape`: its clips, plan, signals, and splits.

    The splits files are those the inputs were loaded from, never a fresh look beside the
    plan, so a file that appears there during the run is no input.
    """
    clips = [clip.path for clip in tape.clips]
    return [*clips, tape.plan_path, tape.signals_path, *tape.splits_read]


#: A JSON object as the record holds it.
type Doc = dict[str, object]


def _print_doc(path: Path, before: cs_area.InputPrint, changed: bool) -> Doc:
    """One input file, its fingerprint before the run, and whether it changed since."""
    return {
        "path": str(path),
        "size": before.size,
        "mtime_ns": before.mtime_ns,
        "sha256": before.sha256,
        "changed": changed,
    }


def tape_doc(
    tape: TapeInputs,
    prints: dict[Path, cs_area.InputPrint],
    changed: Collection[Path],
) -> Doc:
    """One clips folder's inputs, each file's fingerprint, and whether it changed."""
    splits = None if tape.splits_path is None else str(tape.splits_path)
    return {
        "clips_dir": str(tape.clips_dir),
        "plan": str(tape.plan_path),
        "signals": str(tape.signals_path),
        "splits": splits,
        "files": [_print_doc(p, prints[p], p in changed) for p in tape_files(tape)],
    }


def _vote_doc(vote: DateVote | None) -> Doc | None:
    """A clip's vote, without the raw stamp text, which its text record holds."""
    if vote is None:
        return None
    day = None if vote.day is None else vote.day.isoformat()
    doc: Doc = {
        "day": day,
        "time": vote.hhmm,
        "share": vote.share,
        "voters": vote.voters,
        "winners": vote.winners,
    }
    if vote.override:
        doc["override"] = True
    return doc


def _read_doc(read: TitleRead | Scene | Transcript | None) -> Doc | None:
    """A read's status and detail; its text is in the clip's text record."""
    return None if read is None else {"status": read.status, "detail": read.detail}


def clip_doc(record: ClipRecord) -> Doc:
    """One clip's row in the record."""
    clip = record.clip
    destination = None if record.destination is None else str(record.destination)
    return {
        "source": str(record.source),
        "tape": None if clip is None else clip.tape_slug,
        "index": None if clip is None else clip.index,
        "start": None if clip is None else clip.start,
        "end": None if clip is None else clip.end,
        "destination": destination,
        "vote": _vote_doc(record.vote),
        "flags": [flag.value for flag in record.flags],
        "title": _read_doc(record.title),
        "scene": _read_doc(record.scene),
        "transcript": _read_doc(record.transcript),
        "ok": record.ok,
        "reason": record.reason,
    }


def record_doc(
    tool_version: str,
    settings: Settings,
    this_year: int,
    inputs: Sequence[Doc],
    records: Sequence[ClipRecord],
) -> Doc:
    """The whole categorize.json document."""
    passed = sum(record.ok for record in records)
    return {
        "schema": SCHEMA_VERSION,
        "tool_version": tool_version,
        "settings": {
            "min_confidence": settings.min_confidence,
            "link": settings.link,
            "transcript": settings.transcript,
            "whisper_model": str(settings.whisper_model),
            "vad_model": str(settings.vad_model),
            "language": settings.language,
            "scene": settings.scene,
            "caption_model": settings.caption_model,
            "ollama_models": str(settings.ollama_models),
            "clean_names": settings.clean_names,
            "separate_notes": settings.separate_notes,
            "reset_years": list(settings.reset_years),
            "this_year": this_year,
        },
        "inputs": list(inputs),
        "clips": [clip_doc(record) for record in records],
        "passed": passed,
        "failed": len(records) - passed,
    }
