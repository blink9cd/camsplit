"""clean's record: each clip's result, and clean.json, the record a run leaves beside them.

clean.json names the settings every clip was cleaned with, then for each clip its idet
reading, the deinterlace choice it got and why, the exact filter chain it went through,
and its status, with a one-line reason when it failed; then every folder entry that was
not a clip, and why. It holds file names only, never a path.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from cs_clean import AUDIO_BITRATE, AUDIO_CHAIN, CleanSettings, Deinterlace
from cs_compare import IdetCounts, idet_verdict

#: clean.json's layout version.
SCHEMA = 2


@dataclass(frozen=True)
class ClipResult:
    """How one clip went: its idet reading, its choice, its chain, and its failure reason.

    `idet`, `deinterlace` and `chain` are None when the clip failed before they were
    known; `reason` is None when it was cleaned.
    """

    name: str
    idet: IdetCounts | None
    deinterlace: Deinterlace | None
    chain: str | None
    reason: str | None

    @property
    def ok(self) -> bool:
        """Whether the clip was cleaned and published."""
        return self.reason is None


@dataclass(frozen=True)
class Skipped:
    """A folder entry clean left alone, and why."""

    name: str
    reason: str


@dataclass(frozen=True)
class CleanRun:
    """Everything clean.json reports about one run."""

    tool_version: str
    source: str
    settings: CleanSettings
    results: tuple[ClipResult, ...]
    skipped: tuple[Skipped, ...]


def _settings_doc(settings: CleanSettings) -> dict[str, object]:
    """The settings block: each step's option, the encode, and the audio."""
    return {
        "deinterlace": settings.deinterlace,
        "band_lines": settings.band_lines,
        "chroma_shift": settings.chroma_shift,
        "denoise": settings.denoise,
        "crf": settings.crf,
        "preset": settings.preset,
        "audio": _audio_doc(settings),
    }


def _audio_doc(settings: CleanSettings) -> dict[str, str | None]:
    """What every clip's audio went through: copied, or filtered into AAC."""
    if not settings.audio:
        return {"codec": "copy", "filter": None, "bitrate": None}
    return {"codec": "aac", "filter": AUDIO_CHAIN, "bitrate": AUDIO_BITRATE}


def _idet_doc(counts: IdetCounts | None) -> dict[str, object] | None:
    """The idet block: each count and the verdict, or None when idet never ran."""
    if counts is None:
        return None
    return {
        "tff": counts.tff,
        "bff": counts.bff,
        "progressive": counts.progressive,
        "undetermined": counts.undetermined,
        "verdict": idet_verdict(counts),
    }


def _deinterlace_doc(choice: Deinterlace | None) -> dict[str, object] | None:
    """The deinterlace block: whether bwdif ran, its field order, and why."""
    if choice is None:
        return None
    return {"applied": choice.applied, "parity": choice.parity, "why": choice.reason}


def _clip_doc(result: ClipResult) -> dict[str, object]:
    """One clip's entry: its name, status, reason, idet reading, choice, and chain."""
    return {
        "file": result.name,
        "status": "OK" if result.ok else "FAIL",
        "reason": result.reason,
        "idet": _idet_doc(result.idet),
        "deinterlace": _deinterlace_doc(result.deinterlace),
        "filter": result.chain,
    }


def clean_doc(run: CleanRun) -> dict[str, object]:
    """clean.json's content: the settings, every clip, and every entry skipped."""
    return {
        "schema": SCHEMA,
        "tool_version": run.tool_version,
        "source": run.source,
        "settings": _settings_doc(run.settings),
        "clips": [_clip_doc(r) for r in run.results],
        "skipped": [{"file": s.name, "reason": s.reason} for s in run.skipped],
    }


def clean_json(run: CleanRun) -> bytes:
    r"""clean.json's bytes: the document indented, UTF-8, ending in a newline.

    A name undecodable as UTF-8 was read into lone surrogates, which UTF-8 cannot
    encode; each is written as JSON's own `\udXXX` escape, so the record is always
    written and reads back to the same name.
    """
    text = json.dumps(clean_doc(run), indent=2, ensure_ascii=False) + "\n"
    return text.encode("utf-8", errors="backslashreplace")
