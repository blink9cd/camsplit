"""compare's two reports: compare.json, and compare.html to choose cleanup filters by eye.

The page is a generated local file opened from disk, like report.html: its CSS is inline,
it runs no script and names no external URL, its links are relative to its folder, and
every value is HTML-escaped, since a filter string is whatever --variants held. Stills
are shown at their native pixel size, never smoothed, so grain and chroma bleed stay
visible. A run with a --baseline names it under the source's idet line, with idet's
verdict on the picture after it, and calls the left side the baseline, not the original.
The record's `mode` is "picture"; cs_compare_audio_page writes an audio run's two reports,
under the same SCHEMA and with this page's style sheet and escaping.
"""

from __future__ import annotations

import html
import json

from cs_compare import CompareRun, Excerpt, IdetCounts, VariantResult, idet_verdict

#: compare.json's layout version, for a picture run's record and an audio run's alike.
SCHEMA = 2

#: The page's inline style sheet, which cs_compare_audio_page's page shares.
CSS = """
:root { color-scheme: light dark; --bg: #fff; --fg: #111; --rule: #ccc; --dim: #555; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111; --fg: #eee; --rule: #444; --dim: #aaa; }
}
body { background: var(--bg); color: var(--fg); font: 16px/1.4 system-ui, sans-serif;
  margin: 0; padding: 1em; }
section { border-top: 1px solid var(--rule); margin-top: 1em; }
.pair { display: flex; gap: 0.5em; overflow-x: auto; }
img { image-rendering: pixelated; display: block; max-width: none; }
video { display: block; max-width: 100%; height: auto; }
.fail { font-weight: bold; }
.dim { color: var(--dim); }
"""


def _idet_doc(counts: IdetCounts | None) -> dict[str, object]:
    """The idet block: each count (null when unread) and the verdict."""
    return {
        "tff": None if counts is None else counts.tff,
        "bff": None if counts is None else counts.bff,
        "progressive": None if counts is None else counts.progressive,
        "undetermined": None if counts is None else counts.undetermined,
        "verdict": idet_verdict(counts),
    }


def _variant_doc(result: VariantResult) -> dict[str, object]:
    """One variant's entry: its filter, status, reason, speed, and files."""
    return {
        "name": result.variant.name,
        "filter": result.variant.filter,
        "status": "OK" if result.ok else "FAIL",
        "reason": result.reason,
        "filter_seconds": result.filter_seconds,
        "realtime": result.realtime,
        "stills": list(result.stills),
        "video": result.video,
    }


def _baseline_doc(run: CompareRun) -> dict[str, object] | None:
    """The baseline block: its filter and idet's counts after it; None with no baseline."""
    if run.excerpt.baseline is None:
        return None
    return {"filter": run.excerpt.baseline, "idet": _idet_doc(run.baseline_idet)}


def compare_doc(run: CompareRun) -> dict[str, object]:
    """compare.json's content: the excerpt, idet, the baseline, and every variant."""
    ex = run.excerpt
    return {
        "schema": SCHEMA,
        "mode": "picture",
        "tool_version": run.tool_version,
        "clip": run.clip,
        "start": ex.start,
        "seconds": ex.seconds,
        "fps": ex.fps,
        "width": ex.width,
        "height": ex.height,
        "frames": ex.frames,
        "picks": list(run.picks),
        "idet": _idet_doc(run.idet),
        "baseline": _baseline_doc(run),
        "original_stills": list(run.original_stills),
        "variants": [_variant_doc(r) for r in run.results],
    }


def compare_json(run: CompareRun) -> bytes:
    """compare.json's bytes: the doc indented, with a final newline."""
    return (json.dumps(compare_doc(run), indent=2) + "\n").encode("utf-8")


def compare_html(run: CompareRun) -> bytes:
    """compare.html's bytes, in UTF-8, written whatever the clip's name holds.

    A lone surrogate (a name read from bytes that are not UTF-8) is written as its
    backslash escape rather than failing the encode after compare.json is published.
    """
    return render_html(run).encode("utf-8", errors="backslashreplace")


def escape(value: object) -> str:
    """`value` as text escaped for HTML, quotes included, so it is safe in an attribute."""
    return html.escape(str(value), quote=True)


def _verdict(counts: IdetCounts | None) -> str:
    """An idet verdict in bold, then its counts, or that no summary was read."""
    verdict = f"<strong>{escape(idet_verdict(counts))}</strong>"
    if counts is None:
        return f"{verdict}, no summary was read"
    detail = (
        f"TFF {counts.tff}, BFF {counts.bff}, progressive {counts.progressive}, "
        f"undetermined {counts.undetermined}"
    )
    return f"{verdict} ({escape(detail)})"


def _idet_line(counts: IdetCounts | None) -> str:
    """The page's first fact: the source's interlace verdict, and the counts behind it."""
    return f"<p>Interlace (idet): {_verdict(counts)}.</p>"


def _baseline_line(run: CompareRun) -> str:
    """The baseline every picture starts from, and idet after it; "" with none."""
    if run.excerpt.baseline is None:
        return ""
    return (
        "<p>Baseline, under both sides of every comparison: "
        f"<code>{escape(run.excerpt.baseline)}</code>; interlace after it (idet): "
        f"{_verdict(run.baseline_idet)}. Each variant's speed includes the baseline.</p>"
    )


def _left_name(run: CompareRun) -> str:
    """What the left side and the unfiltered stills show: the original or the baseline."""
    return "original" if run.excerpt.baseline is None else "baseline"


def _still(path: str, ex: Excerpt, alt: str) -> str:
    """One still at its native size, linked to its PNG."""
    return (
        f'<a href="{escape(path)}"><img src="{escape(path)}" alt="{escape(alt)}" '
        f'width="{ex.width}" height="{ex.height}"></a>'
    )


def _pairs(run: CompareRun, result: VariantResult) -> str:
    """Each of a variant's stills beside the unfiltered one at the same pick."""
    left = _left_name(run)
    parts: list[str] = []
    for pick, original, still in zip(
        run.picks, run.original_stills, result.stills, strict=True
    ):
        parts.append(
            f'<figure><div class="pair">{_still(original, run.excerpt, left)}\n'
            f"{_still(still, run.excerpt, result.variant.name)}</div>"
            f"<figcaption>frame {pick}: {left}, then filtered</figcaption></figure>"
        )
    return "".join(parts)


def _left(result: VariantResult) -> str:
    """A failed variant's stills published before it failed, linked; "" when none were.

    Its video is published last, so only stills can be left by a collision partway.
    """
    if not result.stills:
        return ""
    links = ", ".join(f'<a href="{escape(p)}">{escape(p)}</a>' for p in result.stills)
    return f'<p class="dim">published before it failed: {links}</p>'


def _variant_section(run: CompareRun, result: VariantResult) -> str:
    """One variant: its name, filter, speed or failure, stills, and video."""
    head = (
        f"<section><h2>{escape(result.variant.name)}</h2>"
        f"<p><code>{escape(result.variant.filter)}</code></p>"
    )
    if not result.ok:
        return (
            head
            + f'<p class="fail">FAIL: {escape(result.reason)}</p>{_left(result)}</section>'
        )
    video = (
        f'<video controls loop muted src="{escape(result.video)}" '
        f'width="{2 * run.excerpt.width}"></video>'
    )
    return (
        head
        + f"<p>{result.realtime:.2f}x real time</p>"
        + _pairs(run, result)
        + f'<p class="dim">{_left_name(run)} on the left, filtered on the right</p>'
        + video
        + "</section>"
    )


def render_html(run: CompareRun) -> str:
    """The whole compare page for `run`."""
    ex = run.excerpt
    title = escape(f"camsplit compare: {run.clip}")
    span = f"{ex.seconds:.3f} s from {ex.start:.3f} s, {ex.width}x{ex.height}"
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{CSS}</style></head><body>"
        f"<h1>{title}</h1>"
        + _idet_line(run.idet)
        + _baseline_line(run)
        + f'<p class="dim">{escape(span)}, camsplit {escape(run.tool_version)}</p>'
        + "".join(_variant_section(run, r) for r in run.results)
        + "</body></html>\n"
    )
