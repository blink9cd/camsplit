"""Stage backend handlers for Camsplit Review: clean, categorize, replan, compare, keep."""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import cd_doctor
import cd_job
import cd_record
import cd_review_tape
import cd_stages
import cs_categorize
import cs_categorize_record
import cs_clean
import cs_clean_run
import cs_compare
import cs_compare_audio_cli
import cs_compare_cli
import cs_compare_variants
import cs_decide
import cs_keep
import cs_replan
import csa_record
from cs_errors import CamsplitError

#: Tool version recorded by stage outputs created from Review.
TOOL_VERSION = "0.6.1"

type CheckKeys = Callable[[Mapping[str, object], frozenset[str]], None]
type RequirePath = Callable[[Mapping[str, object], str], Path]
type OptionalPath = Callable[[Mapping[str, object], str], Path | None]
type ErrorReply = Callable[[int, str], dict[str, object]]

_CLEAN_KEYS: Final = frozenset({
    "run_dir", "tape", "work", "clean_mode", "deinterlace",
    "band_lines", "chroma_shift", "denoise", "crf", "preset",
})  # fmt: skip
_CATEGORIZE_KEYS: Final = frozenset({
    "run_dir", "tape", "work", "resume", "whisper_model", "vad_model",
    "ollama_models", "caption_model", "language", "transcript", "scene",
    "link", "min_confidence",
})  # fmt: skip
_REPLAN_KEYS: Final = frozenset({"run_dir", "work", "min_clip"})
_COMPARE_KEYS: Final = frozenset({"run_dir", "tape", "work", "audio"})
_KEEP_KEYS: Final = frozenset({"run_dir", "tape", "work", "dest", "retire"})


_opt_bool = csa_record.opt_bool


@dataclass(frozen=True)
class PostCutResult:
    """Outcome of optional post-cut clean, categorize, and record updates."""

    output_dir: Path
    warnings: list[str]
    failed_stage: str | None = None
    summary: str | None = None


class OkReply(Protocol):
    """Signature matching ``csa_actions._ok_reply``."""

    def __call__(
        self,
        result: dict[str, object],
        report: str = "",
        exit_code: int = 0,
        warnings: list[str] | None = None,
    ) -> dict[str, object]:
        """Build a schema-1 success/status envelope."""
        ...  # pragma: no cover - protocol signature only


_find_work_root = csa_record.find_work_root
_clip_rows_placeholder = csa_record.clip_rows_placeholder
maybe_update_dock_record = csa_record.maybe_update_dock_record


def parse_clean_settings(
    body: Mapping[str, object], mode: str
) -> cs_clean.CleanSettings:
    """Build validated ``CleanSettings`` from request *body* and *mode*."""
    defaults = cs_clean.CleanSettings()
    deint = body.get("deinterlace", defaults.deinterlace)
    denoise = body.get("denoise", defaults.denoise)
    band = body.get("band_lines", defaults.band_lines)
    shift = body.get("chroma_shift", defaults.chroma_shift)
    crf = body.get("crf", defaults.crf)
    preset = body.get("preset", defaults.preset)
    if (
        not isinstance(deint, str)
        or not isinstance(denoise, str)
        or not isinstance(preset, str)
    ):
        raise ValueError("clean string settings must be strings")
    if (
        isinstance(band, bool)
        or not isinstance(band, int)
        or isinstance(shift, bool)
        or not isinstance(shift, int)
        or isinstance(crf, bool)
        or not isinstance(crf, int)
    ):
        raise ValueError("clean numeric settings must be integers")
    return cs_clean.CleanSettings(
        deinterlace=deint,
        band_lines=band,
        chroma_shift=shift,
        denoise=denoise,
        crf=crf,
        preset=preset,
        audio=mode == "video+audio",
    )


def _make_categorize_settings(
    body: Mapping[str, object], *, optional_path: OptionalPath
) -> cs_categorize_record.Settings:
    """Build validated categorize ``Settings`` from optional request keys."""
    base = cs_categorize_record.Settings()
    w_path = optional_path(body, "whisper_model")
    v_path = optional_path(body, "vad_model")
    o_path = optional_path(body, "ollama_models")
    c_raw = body.get("caption_model", base.caption_model)
    lang = body.get("language", base.language)
    tx = body.get("transcript", base.transcript)
    sc = body.get("scene", base.scene)
    link = _opt_bool(body, "link", False)
    conf = body.get("min_confidence", base.min_confidence)
    if not isinstance(c_raw, str) or not isinstance(lang, str):
        raise ValueError("caption_model and language must be strings")
    cd_doctor.validate_local_caption_model(c_raw)
    if tx not in ("auto", "require", "off") or sc not in ("auto", "require", "off"):
        raise ValueError("transcript and scene must be auto, require, or off")
    if (
        isinstance(conf, bool)
        or not isinstance(conf, (int, float))
        or not math.isfinite(conf)
        or not (0.0 < conf <= 1.0)
    ):
        raise ValueError("min_confidence must be a finite number above 0 and at most 1")
    return cs_categorize_record.Settings(
        min_confidence=float(conf),
        link=link,
        transcript=tx,
        whisper_model=w_path if w_path is not None else base.whisper_model,
        vad_model=v_path if v_path is not None else base.vad_model,
        language=lang,
        scene=sc,
        caption_model=c_raw,
        ollama_models=o_path if o_path is not None else base.ollama_models,
    )


def handle_clean_clips(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    optional_path: OptionalPath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Run `camsplit clean` on the latest clips folder inside `run_dir`."""
    check_keys(body, _CLEAN_KEYS)
    run_dir = require_path(body, "run_dir")
    tape = optional_path(body, "tape")
    work = _find_work_root(run_dir, optional_path(body, "work"))
    mode = body.get("clean_mode", "video+audio")
    if mode not in ("video", "video+audio"):
        return error_reply(2, "clean_mode must be video or video+audio")
    clips_dir = cd_stages.latest_clips_in_run(run_dir)
    if clips_dir is None:
        return error_reply(2, f"no clips folder in {run_dir}")
    try:
        settings = parse_clean_settings(body, str(mode))
        folder, run = cs_clean_run.clean_clips(
            clips_dir, settings, tool_version=TOOL_VERSION
        )
    except (CamsplitError, ValueError) as exc:
        return error_reply(1, str(exc))
    warnings: list[str] = []
    if tape is not None and (
        warn := maybe_update_dock_record(
            work, tape, run_dir, folder, _clip_rows_placeholder(folder)
        )
    ):
        warnings.append(warn)
    failed = [r for r in run.results if not r.ok]
    if failed:
        passed = len(run.results) - len(failed)
        return ok_reply(
            {"ok": False, "clean_dir": str(folder), "passed": passed, "failed": len(failed)},
            f"Cleaned clips into {folder.name} ({passed} passed, {len(failed)} failed)\n",
            exit_code=1, warnings=warnings or None,
        )  # fmt: skip
    return ok_reply(
        {"ok": True, "clean_dir": str(folder)},
        f"Cleaned clips into {folder.name}\n",
        warnings=warnings or None,
    )


def handle_categorize_clips(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    optional_path: OptionalPath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Run `camsplit categorize` on the latest clean/clips folder in `run_dir`."""
    check_keys(body, _CATEGORIZE_KEYS)
    run_dir = require_path(body, "run_dir")
    tape = optional_path(body, "tape")
    work = _find_work_root(run_dir, optional_path(body, "work"))
    clips_dir = cd_stages.latest_clips_in_run(run_dir)
    if clips_dir is None:
        return error_reply(2, f"no clips folder in {run_dir}")
    try:
        sort_dir = cd_stages.cd_clean_step.resolve_sort_dir(clips_dir, cd_job.JobFailed)
        splits_path = cd_job.splits_for(clips_dir)
        settings = _make_categorize_settings(body, optional_path=optional_path)
        req = cs_categorize.Request(
            clips_dirs=(sort_dir,),
            plan=run_dir / "plan.json",
            splits=splits_path,
            work=work,
            settings=settings,
            resume=_opt_bool(body, "resume", False),
        )
        outcome = cs_categorize.categorize(req, tool_version=TOOL_VERSION)
    except (CamsplitError, ValueError, cd_job.JobFailed) as exc:
        return error_reply(1, str(exc))
    passed = sum(r.ok for r in outcome.records)
    failed = len(outcome.records) - passed
    warnings: list[str] = []
    if work is not None and tape is not None:
        try:
            rows = cd_record.clip_rows(cd_job.categorize_doc(outcome.run_dir))
        except (ValueError, cd_job.JobFailed) as exc:
            rows = []
            warnings.append(f"record clips unavailable: {exc}")
        if warn := maybe_update_dock_record(work, tape, run_dir, outcome.run_dir, rows):
            warnings.append(warn)
    return ok_reply(
        {
            "ok": failed == 0,
            "run_dir": str(outcome.run_dir),
            "passed": passed,
            "failed": failed,
        },
        f"Categorized {len(outcome.records)} clips ({passed} passed, {failed} failed)\n",
        exit_code=0 if failed == 0 else 1,
        warnings=warnings or None,
    )


def handle_replan_run(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    optional_path: OptionalPath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Re-run decision logic from `run_dir/signals.json` into a new run folder."""
    check_keys(body, _REPLAN_KEYS)
    run_dir = require_path(body, "run_dir")
    work = _find_work_root(run_dir, optional_path(body, "work"))
    if work is None:
        return error_reply(2, "work folder is required for replan")
    signals = run_dir / "signals.json"
    if not signals.is_file():
        return error_reply(2, f"no signals.json in {run_dir}")
    decide = cs_decide.DecideConfig()
    if body.get("min_clip") is not None:
        raw_min = body["min_clip"]
        if (
            isinstance(raw_min, bool)
            or not isinstance(raw_min, (int, float))
            or not math.isfinite(raw_min)
            or raw_min < 0
        ):
            return error_reply(2, "min_clip must be a finite non-negative number")
        decide = cs_decide.DecideConfig(min_clip_s=float(raw_min))
    try:
        new_run = cs_replan.replan(signals, work, decide, tool_version=TOOL_VERSION)
    except CamsplitError as exc:
        return error_reply(1, str(exc))
    return ok_reply(
        {"ok": True, "run_dir": str(new_run)},
        f"Replanned into {new_run.name}\n",
    )


def handle_compare_clip(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    optional_path: OptionalPath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Run `camsplit compare` (video or audio) on the first clip or source tape."""
    check_keys(body, _COMPARE_KEYS)
    run_dir = require_path(body, "run_dir")
    tape = optional_path(body, "tape")
    work = _find_work_root(run_dir, optional_path(body, "work"))
    try:
        audio = _opt_bool(body, "audio", False)
    except ValueError as exc:
        return error_reply(2, str(exc))
    target: Path | None = None
    clips_dir = cd_stages.latest_clips_in_run(run_dir)
    if clips_dir is not None:
        mp4s = cd_stages._count_mp4s(clips_dir)
        if mp4s:
            target = mp4s[0]
    if target is None and tape is not None:
        target = cd_review_tape.validate_picked_tape(tape)
    if target is None:
        return error_reply(2, "no clip or source tape available to compare")
    rules = (
        cs_compare_variants.AUDIO_RULES if audio else cs_compare_variants.PICTURE_RULES
    )
    settings = cs_compare.CompareSettings(
        cs_compare.DEFAULT_START_S,
        cs_compare.DEFAULT_SECONDS,
        cs_compare.DEFAULT_STILLS,
        rules.defaults,
        None,
    )
    try:
        if audio:
            folder, _sounds = cs_compare_audio_cli.compare_audio_clip(
                target, work, settings, tool_version=TOOL_VERSION
            )
        else:
            folder, _results = cs_compare_cli.compare_clip(
                target, work, settings, tool_version=TOOL_VERSION
            )
    except CamsplitError as exc:
        return error_reply(1, str(exc))
    page = folder / "compare.html"
    return ok_reply(
        {"ok": True, "compare_dir": str(folder), "compare_html": str(page)},
        f"Compared {'audio' if audio else 'video'} into {folder.name}\n",
    )


def handle_keep_outputs(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    optional_path: OptionalPath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Copy run outputs from *work* to *dest* and optionally write `.scratch-done`."""
    check_keys(body, _KEEP_KEYS)
    run_dir = require_path(body, "run_dir")
    tape = optional_path(body, "tape")
    dest = require_path(body, "dest")
    work = _find_work_root(run_dir, optional_path(body, "work"))
    if work is None:
        return error_reply(2, "work folder is required for keep")
    try:
        retire = _opt_bool(body, "retire", True)
    except ValueError as exc:
        return error_reply(2, str(exc))
    sources: list[Path] = [run_dir]
    cat_dir = csa_record.latest_categorize_run(work, run_dir, tape)
    if cat_dir is not None and cat_dir.resolve() != run_dir.resolve():
        sources.append(cat_dir)
    try:
        outcome = cs_keep.keep(work, sources, dest, retire=retire)
    except CamsplitError as exc:
        return error_reply(1, str(exc))
    buf = io.StringIO()
    retired = outcome.marker is not None
    buf.write(f"Kept {len(outcome.copied)} files in {outcome.dest.name}")
    if retired:
        buf.write(" and marked work area retired")
    buf.write("\n")
    return ok_reply(
        {
            "ok": True,
            "dest": str(outcome.dest),
            "copied": len(outcome.copied),
            "retired": retired,
        },
        buf.getvalue(),
    )


def validate_post_cut_options(
    body: Mapping[str, object], *, optional_path: OptionalPath
) -> None:
    """Preflight-validate post-cut clean and categorize options before cutting."""
    clean_mode = body.get("clean_mode", "video+audio")
    if clean_mode not in ("off", "video", "video+audio"):
        raise ValueError("clean_mode must be off, video, or video+audio")
    do_cat = _opt_bool(body, "categorize", False)
    _opt_bool(body, "resume", False)
    if clean_mode in ("video", "video+audio"):
        parse_clean_settings(body, str(clean_mode))
    if do_cat:
        _make_categorize_settings(body, optional_path=optional_path)


def post_cut_pipeline(
    body: Mapping[str, object],
    run_dir: Path,
    tape: Path,
    clips_dir: Path,
    *,
    optional_path: OptionalPath,
) -> PostCutResult:
    """Optionally clean, categorize, and update Dock's record incrementally after cutting."""
    warnings: list[str] = []
    work = _find_work_root(run_dir, optional_path(body, "work"))
    clean_mode = body.get("clean_mode", "video+audio")
    do_clean = clean_mode in ("video", "video+audio")
    do_cat = _opt_bool(body, "categorize", False)
    sort_dir = clips_dir
    if do_clean or do_cat:
        if warn := maybe_update_dock_record(
            work, tape, run_dir, clips_dir, _clip_rows_placeholder(clips_dir)
        ):
            warnings.append(warn)
    if do_clean:
        try:
            settings = parse_clean_settings(body, str(clean_mode))
            sort_dir, clean_run = cs_clean_run.clean_clips(
                clips_dir, settings, tool_version=TOOL_VERSION
            )
        except (CamsplitError, ValueError) as exc:
            msg = f"clean failed after cut: {exc}"
            warnings.append(msg)
            return PostCutResult(sort_dir, warnings, "clean", msg)
        if warn := maybe_update_dock_record(
            work, tape, run_dir, sort_dir, _clip_rows_placeholder(sort_dir)
        ):
            warnings.append(warn)
        failed_clean = [r for r in clean_run.results if not r.ok]
        if failed_clean:
            passed_clean = len(clean_run.results) - len(failed_clean)
            msg = (
                f"clean had {len(failed_clean)} failed clip(s) ({passed_clean} passed)"
            )
            warnings.append(msg)
            return PostCutResult(sort_dir, warnings, "clean", msg)
    if do_cat:
        try:
            splits_path = cd_job.splits_for(clips_dir)
            cat_settings = _make_categorize_settings(body, optional_path=optional_path)
            req = cs_categorize.Request(
                clips_dirs=(sort_dir,), plan=run_dir / "plan.json", splits=splits_path,
                work=work, settings=cat_settings, resume=_opt_bool(body, "resume", False),
            )  # fmt: skip
            outcome = cs_categorize.categorize(req, tool_version=TOOL_VERSION)
        except (CamsplitError, ValueError, cd_job.JobFailed) as exc:
            msg = f"categorize failed after cut: {exc}"
            warnings.append(msg)
            return PostCutResult(sort_dir, warnings, "categorize", msg)
        try:
            doc = cd_job.categorize_doc(outcome.run_dir)
            rows = cd_record.clip_rows(doc)
        except (ValueError, cd_job.JobFailed) as exc:
            rows = []
            warnings.append(f"record clips unavailable: {exc}")
        if warn := maybe_update_dock_record(work, tape, run_dir, outcome.run_dir, rows):
            warnings.append(warn)
        passed = sum(r.ok for r in outcome.records)
        failed = len(outcome.records) - passed
        if failed > 0:
            msg = f"categorize had {failed} failed clip(s) ({passed} passed)"
            warnings.append(msg)
            return PostCutResult(outcome.run_dir, warnings, "categorize", msg)
        return PostCutResult(outcome.run_dir, warnings)
    if not do_clean:
        if warn := maybe_update_dock_record(
            work, tape, run_dir, sort_dir, _clip_rows_placeholder(sort_dir)
        ):  # fmt: skip
            warnings.append(warn)
    return PostCutResult(sort_dir, warnings)
