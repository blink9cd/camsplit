"""compare --audio's two reports: compare.json, and compare.html to choose filters by ear.

The page keeps the picture page's contract (cs_compare_page): a local file opened from
disk, with inline CSS, no script, no external URL, links relative to its folder, and
every value HTML-escaped, since a clip name and a filter string are whatever the user
gave. Each passing variant gets two players side by side, the original (or the baseline,
when the run has one) on the left and the filtered file on the right, each captioned
with the levels volumedetect measured: a louder player tends to win a listening test
whatever the filter did, so the page says so once and shows the levels under each. No
player autoplays or loops. The record shares the picture record's SCHEMA, with `mode`
set to "audio".
"""

from __future__ import annotations

import json

from cs_compare_audio import AudioResult, AudioRun, Levels
from cs_compare_page import CSS, SCHEMA, escape

#: The style the audio page adds to the picture page's: each player fills its figure.
_AUDIO_CSS = "audio { display: block; }\n"
#: The page's one warning about judging by loudness.
_LEVEL_NOTE = (
    "A louder player tends to sound better whatever the filter did, so compare the "
    "levels under each player before trusting your ear."
)


def _levels_doc(levels: Levels | None) -> dict[str, float | None]:
    """A file's mean and peak, in dB, each null when volumedetect reported none."""
    return {
        "mean_db": None if levels is None else levels.mean_db,
        "peak_db": None if levels is None else levels.peak_db,
    }


def _variant_doc(result: AudioResult) -> dict[str, object]:
    """One variant's entry: its filter, status, reason, speed, file, and levels."""
    return {
        "name": result.variant.name,
        "filter": result.variant.filter,
        "status": "OK" if result.ok else "FAIL",
        "reason": result.reason,
        "filter_seconds": result.filter_seconds,
        "realtime": result.realtime,
        "audio": result.audio,
        **_levels_doc(result.levels),
    }


def audio_doc(run: AudioRun) -> dict[str, object]:
    """compare.json's content for an audio run: the excerpt, the original, every variant."""
    ex = run.excerpt
    return {
        "schema": SCHEMA,
        "mode": "audio",
        "tool_version": run.tool_version,
        "clip": run.clip,
        "start": ex.start,
        "seconds": ex.seconds,
        "sample_rate": ex.sample_rate,
        "channels": ex.channels,
        "streams": run.streams,
        "baseline": ex.baseline,
        "original": {
            "audio": run.original_audio,
            "seconds": run.original_seconds,
            **_levels_doc(run.original_levels),
        },
        "variants": [_variant_doc(r) for r in run.results],
    }


def audio_json(run: AudioRun) -> bytes:
    """compare.json's bytes for an audio run: the doc indented, with a final newline."""
    return (json.dumps(audio_doc(run), indent=2) + "\n").encode("utf-8")


def audio_html(run: AudioRun) -> bytes:
    """compare.html's bytes for an audio run, in UTF-8, whatever the clip's name holds.

    A lone surrogate is written as its backslash escape, as cs_compare_page's is.
    """
    return render_audio_html(run).encode("utf-8", errors="backslashreplace")


def _levels_text(levels: Levels | None) -> str:
    """A file's levels as the page shows them, or that none were read."""
    if levels is None:
        return "levels not read"
    return f"mean {levels.mean_db:.1f} dB, peak {levels.peak_db:.1f} dB"


def _player(label: str, path: str | None, levels: Levels | None) -> str:
    """One player: the file's controls, then its label, a link to it, and its levels.

    `path` is typed as AudioResult.audio is; a passing variant always has its file.
    """
    return (
        f'<figure><audio controls preload="metadata" src="{escape(path)}"></audio>'
        f'<figcaption>{escape(label)}: <a href="{escape(path)}">{escape(path)}</a>, '
        f"{escape(_levels_text(levels))}</figcaption></figure>"
    )


def _left_name(run: AudioRun) -> str:
    """What the left player plays: the original, or the baseline when there is one."""
    return "original" if run.excerpt.baseline is None else "baseline"


def _variant_section(run: AudioRun, result: AudioResult) -> str:
    """One variant: its name and filter, then its failure, or its speed and players."""
    head = (
        f"<section><h2>{escape(result.variant.name)}</h2>"
        f"<p><code>{escape(result.variant.filter)}</code></p>"
    )
    if not result.ok:
        return head + f'<p class="fail">FAIL: {escape(result.reason)}</p></section>'
    left = _player(_left_name(run), run.original_audio, run.original_levels)
    right = _player("filtered", result.audio, result.levels)
    return (
        head
        + f"<p>{result.realtime:.2f}x real time</p>"
        + f'<div class="pair">{left}\n{right}</div></section>'
    )


def _stream_line(run: AudioRun) -> str:
    """The stream's rate and channels, and a word when the clip has more than one."""
    ex = run.excerpt
    extra = (
        f" The clip has {run.streams} audio streams; only the first is compared."
        if run.streams > 1
        else ""
    )
    return f"<p>{ex.sample_rate} Hz, {ex.channels} channel(s).{extra}</p>"


def _baseline_line(run: AudioRun) -> str:
    """The baseline both sides start from; "" with none."""
    if run.excerpt.baseline is None:
        return ""
    return (
        "<p>Baseline, under both sides of every comparison: "
        f"<code>{escape(run.excerpt.baseline)}</code>. Each variant's speed includes "
        "the baseline.</p>"
    )


def render_audio_html(run: AudioRun) -> str:
    """The whole compare page for the audio run `run`."""
    ex = run.excerpt
    title = escape(f"camsplit compare (audio): {run.clip}")
    # The original's measured length: a sound ending inside the excerpt is shorter.
    span = (
        f"{run.original_seconds:.3f} s from {ex.start:.3f} s, "
        f"camsplit {run.tool_version}"
    )
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{CSS}{_AUDIO_CSS}</style></head><body>"
        f"<h1>{title}</h1>"
        + _stream_line(run)
        + _baseline_line(run)
        + f'<p class="dim">{escape(span)}</p>'
        + f"<p>{_LEVEL_NOTE}</p>"
        + "".join(_variant_section(run, r) for r in run.results)
        + "</body></html>\n"
    )
