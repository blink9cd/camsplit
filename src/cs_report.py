"""The review page: report.html and its thumbnails, for checking a plan before `cut`.

`write_report` grabs two frames around every boundary and every rejected candidate, and
one at each edge of every dropped span, into a new `thumbs/` folder of the run, then
publishes `report.html` beside it. The page is a generated local file opened from disk,
never served: its CSS is inline, it names no external URL, and every value from the plan
is HTML-escaped, since you may have hand-edited plan.json. Nothing is ever overwritten: an
existing
`thumbs/` or `report.html` is refused, and ffmpeg runs with `-n` so it refuses an
existing JPEG. Each grab opens the tape through cs_probe.input_args, so only as a
container camsplit accepts.
"""

from __future__ import annotations

import html
import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import cs_probe
import cs_proc
from cs_errors import UsageError
from cs_plan import Plan, PlanClip
from cs_publish import publish_bytes
from cs_types import Boundary, Dropped, Rejected

#: Thumbnail width in pixels; ffmpeg keeps the aspect ratio for the height.
THUMB_WIDTH = 240
#: How far outside a boundary (or either side of a rejection) each thumbnail is taken,
#: so the two frames show the scene before the split and the one after it.
THUMB_OFFSET_S = 0.5
#: One ffmpeg seek and one decoded frame; a minute leaves room for a slow disk.
THUMB_TIMEOUT_S = 60.0
#: Memory bound for one single-frame JPEG thumbnail grab (measured ~84 MiB peak RSS on
#: macOS; 2 GiB gives >20x headroom).
THUMB_MEMORY_LIMIT = 2 << 30
REPORT_NAME = "report.html"
THUMBS_DIR = "thumbs"
_MS_PER_S = 1000
_MS_PER_MIN = 60 * _MS_PER_S
_MS_PER_H = 60 * _MS_PER_MIN
_NONE = "-"
# What a figure needs besides its stem: each stem's relative path, and its tape time.
type _Context = tuple[Mapping[str, str], Mapping[str, float]]
CLOCK_CAVEAT = (
    "The first stamp shows what the camera's clock was set to, which may be wrong."
)

_CSS = """
:root { color-scheme: light dark; --bg: #fff; --fg: #111; --rule: #ccc; --dim: #555; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111; --fg: #eee; --rule: #444; --dim: #aaa; }
}
body { background: var(--bg); color: var(--fg); font: 16px/1.4 system-ui, sans-serif;
  margin: 0 auto; padding: 1em; max-width: 60em; }
table { border-collapse: collapse; width: 100%; display: block; overflow-x: auto; }
th, td { border-bottom: 1px solid var(--rule); padding: 0.3em 0.5em; text-align: left; }
section { border-top: 1px solid var(--rule); margin-top: 1em; }
figure { margin: 0.5em 0; }
img { max-width: 100%; height: auto; display: block; }
.dim { color: var(--dim); }
"""


def clock(seconds: float) -> str:
    """`seconds` as HH:MM:SS.mmm, rounded to the nearest millisecond."""
    ms = round(seconds * _MS_PER_S)
    hours, ms = divmod(ms, _MS_PER_H)
    minutes, ms = divmod(ms, _MS_PER_MIN)
    secs, ms = divmod(ms, _MS_PER_S)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def _clamp(t: float, plan: Plan) -> float:
    """`t` held inside the tape, `[0, duration]`."""
    return min(max(t, 0.0), plan.tape.duration)


def thumb_times(plan: Plan) -> list[tuple[str, float]]:
    """Every thumbnail as (file stem, tape time): two per boundary, rejection, and dropped span.

    Boundary `n` gives `bNN_before` just before its start and `bNN_after` just after its
    end; rejection `n` gives `rNN_before` and `rNN_after` either side of its time; dropped
    span `n` gives `dNN_start` and `dNN_end` at its own two edges.
    """
    out: list[tuple[str, float]] = []
    for n, b in enumerate(plan.boundaries, start=1):
        out.append((f"b{n:02d}_before", _clamp(b.start - THUMB_OFFSET_S, plan)))
        out.append((f"b{n:02d}_after", _clamp(b.end + THUMB_OFFSET_S, plan)))
    for n, r in enumerate(plan.rejected, start=1):
        out.append((f"r{n:02d}_before", _clamp(r.t - THUMB_OFFSET_S, plan)))
        out.append((f"r{n:02d}_after", _clamp(r.t + THUMB_OFFSET_S, plan)))
    for n, d in enumerate(plan.dropped, start=1):
        out.append((f"d{n:02d}_start", _clamp(d.start, plan)))
        out.append((f"d{n:02d}_end", _clamp(d.end, plan)))
    return out


def _e(value: object) -> str:
    """`value` as text escaped for HTML, quotes included, so it is safe in an attribute."""
    return html.escape(str(value), quote=True)


def _cells(values: tuple[object, ...], tag: str = "td") -> str:
    """One escaped table cell per value."""
    return "".join(f"<{tag}>{_e(v)}</{tag}>" for v in values)


def _clip_row(clip: PlanClip) -> str:
    """One clip's table row: index, times, duration, trims, flags, and first stamp."""
    trims = f"head {clip.trim_head:.3f} s, tail {clip.trim_tail:.3f} s"
    values = (
        clip.index,
        clock(clip.start),
        clock(clip.end),
        clock(clip.end - clip.start),
        trims,
        ", ".join(clip.flags) or _NONE,
        clip.first_stamp or _NONE,
    )
    return f'<tr class="clip">{_cells(values)}</tr>'


def _clips_table(plan: Plan) -> str:
    """The clips section: a table, or "None." when the plan has no clips."""
    caveat = f'<p class="dim">{_e(CLOCK_CAVEAT)}</p>'
    if not plan.clips:
        return f"<h2>Clips</h2><p>None.</p>{caveat}"
    head = _cells(
        ("#", "start", "end", "duration", "trims", "flags", "first stamp"), "th"
    )
    rows = "".join(_clip_row(c) for c in plan.clips)
    return (
        f"<h2>Clips</h2><table><thead><tr>{head}</tr></thead>"
        f"<tbody>{rows}</tbody></table>{caveat}"
    )


def _figure(stem: str, label: str, ctx: _Context) -> str:
    """A thumbnail captioned with its tape time, or a note naming the missing one."""
    thumbs, times = ctx
    path = thumbs.get(stem)
    body = (
        f'<p class="dim">no thumbnail ({_e(stem)})</p>'
        if path is None
        else f'<img src="{_e(path)}" alt="{_e(stem)}">'
    )
    caption = f"{label}, {clock(times[stem])}"
    return f"<figure>{body}<figcaption>{_e(caption)}</figcaption></figure>"


def _boundary_section(n: int, b: Boundary, ctx: _Context) -> str:
    """One boundary: its span, kind, confidence, and reason, and the frames either side."""
    stem = f"b{n:02d}"
    return (
        f"<section><h3>Boundary {n}: {_e(clock(b.start))} to {_e(clock(b.end))}</h3>"
        f"<p>kind {_e(b.kind)}, confidence {_e(b.confidence)}: {_e(b.reason)}</p>"
        + _figure(f"{stem}_before", "before", ctx)
        + _figure(f"{stem}_after", "after", ctx)
        + "</section>"
    )


def _rejected_section(n: int, r: Rejected, ctx: _Context) -> str:
    """One rejected candidate: its time and reason, and the frames either side."""
    stem = f"r{n:02d}"
    return (
        f"<section><h3>Rejected {n}: {_e(clock(r.t))}</h3><p>{_e(r.reason)}</p>"
        + _figure(f"{stem}_before", "before", ctx)
        + _figure(f"{stem}_after", "after", ctx)
        + "</section>"
    )


def _dropped_section(n: int, d: Dropped, ctx: _Context) -> str:
    """One dropped span: its times and reason, and its first and last frames."""
    stem = f"d{n:02d}"
    return (
        f"<section><h3>Dropped {n}: {_e(clock(d.start))} to {_e(clock(d.end))}</h3>"
        f"<p>{_e(d.reason)}</p>"
        + _figure(f"{stem}_start", "start", ctx)
        + _figure(f"{stem}_end", "end", ctx)
        + "</section>"
    )


def _dropped_sections(plan: Plan, ctx: _Context) -> str:
    """The dropped-spans part of the page, with how to keep them when there are any."""
    parts = [_dropped_section(n, d, ctx) for n, d in enumerate(plan.dropped, start=1)]
    keep = (
        "<p>These spans were too short to be clips. Set Min clip to 0 in Settings "
        "(Cut detection) and run again to keep them.</p>"
        if parts
        else ""
    )
    return _sections("Dropped spans", parts) + keep


def _sections(title: str, parts: list[str]) -> str:
    """A titled run of sections, or "None." under the title when there are none."""
    return f"<h2>{_e(title)}</h2>" + ("".join(parts) or "<p>None.</p>")


def render_html(plan: Plan, thumbs: Mapping[str, str]) -> str:
    """The whole report page for `plan`; `thumbs` maps each stem to its relative path."""
    ctx: _Context = (thumbs, dict(thumb_times(plan)))
    boundaries = [
        _boundary_section(n, b, ctx) for n, b in enumerate(plan.boundaries, start=1)
    ]
    rejected = [
        _rejected_section(n, r, ctx) for n, r in enumerate(plan.rejected, start=1)
    ]
    title = _e(f"camsplit report: {plan.tape.name}")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{_CSS}</style></head><body>"
        f"<h1>{title}</h1>"
        f"<p>slug {_e(plan.slug)}, length {_e(clock(plan.tape.duration))}, "
        f"camsplit {_e(plan.tool_version)}</p>"
        + _clips_table(plan)
        + _sections("Boundaries", boundaries)
        + _sections("Rejected candidates", rejected)
        + _dropped_sections(plan, ctx)
        + "</body></html>\n"
    )


def _thumb_argv(ffmpeg: str, tape: Path, t: float, out: Path) -> list[str]:
    """The ffmpeg call grabbing one frame at `t`; `-n` refuses an existing output."""
    return [
        ffmpeg, "-v", "error", "-ss", f"{t:.3f}",
        *cs_probe.input_args(tape), "-i", cs_proc.ffmpeg_file(tape),
        "-frames:v", "1", "-vf", f"scale={THUMB_WIDTH}:-1",
        "-n", cs_proc.ffmpeg_file(out),
    ]  # fmt: skip


def _check_free(run_dir: Path) -> None:
    """Raise UsageError unless `run_dir` is a folder holding neither output yet.

    Checked before any folder is made or ffmpeg runs, so a refused run leaves nothing.
    """
    if not run_dir.is_dir():
        raise UsageError(f"{run_dir} is not a folder")
    for name in (REPORT_NAME, THUMBS_DIR):
        taken = run_dir / name
        if os.path.lexists(taken):
            raise UsageError(f"{taken} already exists; a report is never overwritten")


def _make_thumbs_dir(run_dir: Path) -> Path:
    """Create `run_dir/thumbs/`, refusing with UsageError when it already exists."""
    folder = run_dir / THUMBS_DIR
    try:
        folder.mkdir(exist_ok=False)
    except FileExistsError as exc:
        raise UsageError(
            f"{folder} already exists; thumbnails are never overwritten"
        ) from exc
    return folder


def run_thumb(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run one report thumbnail ffmpeg call under THUMB_MEMORY_LIMIT."""
    # native-input: ffmpeg report_thumb
    return cs_proc.run_bounded(argv, timeout, memory_limit=THUMB_MEMORY_LIMIT)


#: Runners that invoke the real ffmpeg binary on PATH.
_REAL_RUNNERS: tuple[cs_proc.Runner, ...] = (cs_proc.run, run_thumb)


def write_report(
    run_dir: Path, plan: Plan, tape: Path, *, runner: cs_proc.Runner = run_thumb
) -> Path:
    """Write the thumbnails and report.html into `run_dir`; return the report's path.

    The ffmpeg executable is looked up on PATH only when the default runner is used, so
    a test passing its own runner needs no ffmpeg installed. An ffmpeg failure surfaces
    as cs_proc raised it.
    """
    _check_free(run_dir)
    # Still refused here, and at publish: a name another program claims after the check.
    folder = _make_thumbs_dir(run_dir)
    ffmpeg = cs_proc.require_tool("ffmpeg") if runner in _REAL_RUNNERS else "ffmpeg"
    thumbs: dict[str, str] = {}
    for stem, t in thumb_times(plan):
        out = folder / f"{stem}.jpg"
        runner(_thumb_argv(ffmpeg, tape, t, out), THUMB_TIMEOUT_S)
        # A seek at the tape's very end exits 0 and writes nothing: list only what exists.
        if out.is_file():
            thumbs[stem] = f"{THUMBS_DIR}/{out.name}"
    target = run_dir / REPORT_NAME
    try:
        publish_bytes(target, render_html(plan, thumbs).encode("utf-8"))
    except FileExistsError as exc:
        raise UsageError(
            f"{target} already exists; a report is never overwritten"
        ) from exc
    return target
