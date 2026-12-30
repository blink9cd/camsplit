"""Backend action handlers for Camsplit Review's PageAppLive app.

Implements ``load-run``, ``update-plan``, ``cut-plan``, ``doctor``, and ``setup-models``
with strict request validation, atomic ``plan.json``, thumbnail, and ``report.html``
updates, and schema-1 JSON reply envelopes for ``PageAppCore``.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import cd_doctor
import cd_setup_models
import cs_cut
import cs_report
import cs_review
import csa_library
import csa_stages
from cs_errors import CamsplitError, UsageError

#: Envelope schema version required by PageAppCore's ReplyShaper.
ENVELOPE_SCHEMA: Final = 1


class BadRequest(ValueError):
    """Raised when a backend request fails schema or path validation."""


type ActionHandler = Callable[[Mapping[str, object]], dict[str, object]]


def error_reply(exit_code: int, message: str) -> dict[str, object]:
    """Build a standard schema-1 error reply envelope."""
    return {
        "schema": ENVELOPE_SCHEMA,
        "exit": exit_code,
        "report": message + "\n",
        "warnings": [],
        "result": {"ok": False, "error": message},
    }


def _ok_reply(
    result: dict[str, object],
    report: str = "",
    exit_code: int = 0,
    warnings: list[str] | None = None,
) -> dict[str, object]:
    """Build a standard schema-1 success/status reply envelope."""
    return {
        "schema": ENVELOPE_SCHEMA,
        "exit": exit_code,
        "report": report,
        "warnings": list(warnings) if warnings else [],
        "result": result,
    }


def _check_keys(body: Mapping[str, object], allowed: frozenset[str]) -> None:
    """Refuse any unknown key in *body*."""
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BadRequest(f"unexpected field(s): {', '.join(unknown)}")


def _require_path(body: Mapping[str, object], key: str) -> Path:
    """Read a required non-empty path string from *body*."""
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise BadRequest(f"field {key!r} must be a non-empty path string")
    return Path(value)


def _optional_path(body: Mapping[str, object], key: str) -> Path | None:
    """Read an optional path string from *body*."""
    value = body.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or "\x00" in value:
        raise BadRequest(f"field {key!r} must be a path string")
    return Path(value)


def _int_list(body: Mapping[str, object], key: str) -> list[int]:
    """Read an optional list of non-bool integers from *body*."""
    value = body.get(key, [])
    if not isinstance(value, list) or any(
        isinstance(x, bool) or not isinstance(x, int) for x in value
    ):
        raise BadRequest(f"field {key!r} must be a list of integers")
    return list(value)


def _caption_model(body: Mapping[str, object]) -> str:
    """Validate optional ``caption_model`` string as a safe local Ollama model name."""
    raw = body.get("caption_model", cd_doctor.DEFAULT_CAPTION_MODEL)
    if not isinstance(raw, str) or not raw.strip():
        raise BadRequest("caption_model must be a non-empty string")
    try:
        return cd_doctor.validate_local_caption_model(raw)
    except UsageError as exc:
        raise BadRequest(str(exc)) from exc


def _load_run(body: Mapping[str, object]) -> dict[str, object]:
    """Load a run folder's ``plan.json`` and thumbnails for visual review."""
    _check_keys(body, frozenset({"run_dir"}))
    run_dir = _require_path(body, "run_dir")
    try:
        state = cs_review.load_review_state(run_dir)
    except CamsplitError as exc:
        return error_reply(2, str(exc))
    clips = state["clips"]
    clip_count = len(clips) if isinstance(clips, list) else 0
    return _ok_reply(state, f"Loaded {state['slug']} ({clip_count} clips)\n")


def _dict_list(body: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    """Read an optional list of JSON objects from *body*."""
    value = body.get(key, [])
    if not isinstance(value, list) or any(not isinstance(x, Mapping) for x in value):
        raise BadRequest(f"field {key!r} must be a list of objects")
    return list(value)


def _float_list(body: Mapping[str, object], key: str) -> list[float]:
    """Read an optional list of finite numbers (non-bool) from *body*."""
    value = body.get(key, [])
    if not isinstance(value, list) or any(
        isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
        for x in value
    ):
        raise BadRequest(f"field {key!r} must be a list of finite numbers")
    return [float(x) for x in value]


def _update_plan(body: Mapping[str, object]) -> dict[str, object]:
    """Apply boundary edits, manual cuts, trims, remap thumbnails, and save atomically."""
    _check_keys(
        body,
        frozenset(
            {
                "run_dir",
                "delete_indices",
                "toggle_indices",
                "promote_indices",
                "add_cuts",
                "boundary_edits",
                "clip_trims",
            }
        ),
    )
    run_dir = _require_path(body, "run_dir")
    delete_indices = _int_list(body, "delete_indices")
    toggle_indices = _int_list(body, "toggle_indices")
    promote_indices = _int_list(body, "promote_indices")
    add_cuts = _float_list(body, "add_cuts")
    boundary_edits = _dict_list(body, "boundary_edits")
    clip_trims = _dict_list(body, "clip_trims")
    if not run_dir.is_dir():
        return error_reply(2, f"{run_dir} is not a folder")
    if (run_dir / cs_report.REPORT_NAME).is_symlink():
        return error_reply(2, "report.html is a symlink; refusing to overwrite")
    plan_path = run_dir / "plan.json"
    warnings: list[str] = []
    try:
        plan = cs_review.load_plan_safe(plan_path)
        edited = cs_review.apply_boundary_edits(
            plan,
            delete_indices=delete_indices,
            toggle_indices=toggle_indices,
            promote_indices=promote_indices,
            add_cuts=add_cuts,
            boundary_edits=boundary_edits,
            clip_trims=clip_trims,
        )
        # Validate and atomically save plan.json before mutating or deleting thumbnails.
        cs_review.save_plan_atomic(plan_path, edited)
        try:
            cs_review.remap_thumbnails_atomic(
                run_dir,
                plan,
                edited,
                delete_indices=delete_indices,
                toggle_indices=toggle_indices,
                promote_indices=promote_indices,
                add_cuts=add_cuts,
                boundary_edits=boundary_edits,
            )
        except (CamsplitError, OSError) as exc:
            warnings.append(f"thumbnails not updated: {exc}")
        try:
            cs_review.refresh_report_atomic(run_dir, edited)
        except (CamsplitError, OSError) as exc:
            warnings.append(f"report not refreshed: {exc}")
        try:
            state = cs_review.load_review_state(run_dir)
        except (CamsplitError, OSError) as exc:
            warnings.append(f"review state reload failed: {exc}")
            state = {"ok": True, "run_dir": str(run_dir)}
    except CamsplitError as exc:
        return error_reply(2, str(exc))
    return _ok_reply(
        state, f"Saved plan ({len(edited.clips)} clips)\n", warnings=warnings
    )


def _parse_encode_settings(body: Mapping[str, object]) -> cs_cut.EncodeSettings:
    """Validate optional ``crf``, ``preset``, and ``audio_bitrate`` fields."""
    defaults = cs_cut.EncodeSettings()
    crf_raw = body.get("crf", defaults.crf)
    if (
        isinstance(crf_raw, bool)
        or not isinstance(crf_raw, int)
        or not (cs_cut.CRF_MIN <= crf_raw <= cs_cut.CRF_MAX)
    ):
        raise BadRequest(
            f"crf must be an integer between {cs_cut.CRF_MIN} and {cs_cut.CRF_MAX}"
        )
    preset_raw = body.get("preset", defaults.preset)
    if not isinstance(preset_raw, str) or preset_raw not in cs_cut.X264_PRESETS:
        raise BadRequest("preset must be a valid x264 preset")
    bitrate_raw = body.get("audio_bitrate", defaults.audio_bitrate)
    if not isinstance(bitrate_raw, str):
        raise BadRequest("audio_bitrate must be a string such as 192k")
    try:
        bitrate = cs_cut.bitrate(bitrate_raw)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    return cs_cut.EncodeSettings(crf=crf_raw, preset=preset_raw, audio_bitrate=bitrate)


def _cut_plan(body: Mapping[str, object]) -> dict[str, object]:
    """Encode clips from the reviewed ``plan.json`` and optionally clean/categorize."""
    _check_keys(
        body,
        frozenset(
            {
                "run_dir",
                "tape",
                "work",
                "crf",
                "preset",
                "audio_bitrate",
                "clean_mode",
                "deinterlace",
                "band_lines",
                "chroma_shift",
                "denoise",
                "categorize",
                "resume",
                "whisper_model",
                "vad_model",
                "ollama_models",
                "caption_model",
                "language",
                "transcript",
                "scene",
                "link",
                "min_confidence",
            }
        ),
    )
    run_dir = _require_path(body, "run_dir")
    tape = _require_path(body, "tape")
    enc = _parse_encode_settings(body)
    try:
        csa_stages.validate_post_cut_options(body, optional_path=_optional_path)
    except (CamsplitError, ValueError) as exc:
        raise BadRequest(str(exc)) from exc
    try:
        clips_dir = cs_cut.cut_tape(tape, run_dir / "plan.json", enc)
        post = csa_stages.post_cut_pipeline(
            body, run_dir, tape, clips_dir, optional_path=_optional_path
        )
    except (CamsplitError, ValueError, OSError) as exc:
        return error_reply(1, str(exc))
    warnings = list(post.warnings)
    try:
        entries = list(clips_dir.iterdir())
    except OSError as exc:
        entries = []
        warnings.append(f"could not count cut clips: {exc}")
    count = sum(
        1
        for p in entries
        if not p.is_symlink()
        and p.is_file()
        and not p.name.startswith(".")
        and p.suffix == cs_cut.CLIP_SUFFIX
        and not p.name.endswith(cs_cut.PART_SUFFIX)
    )
    report = f"Cut {count} clips into {clips_dir.name}\n"
    if post.summary is not None:
        report += f"{post.summary}\n"
    return _ok_reply(
        {
            "ok": post.failed_stage is None,
            "clips_dir": str(clips_dir),
            "output_dir": str(post.output_dir),
            "clip_count": count,
        },
        report,
        exit_code=0 if post.failed_stage is None else 1,
        warnings=warnings,
    )


def _doctor(body: Mapping[str, object]) -> dict[str, object]:
    """Run camsplit preflight diagnostics and return structured check items."""
    _check_keys(
        body,
        frozenset(
            {"work", "whisper_model", "vad_model", "ollama_models", "caption_model"}
        ),
    )
    caption = _caption_model(body)
    buf = io.StringIO()
    code, checks = cd_doctor.run_doctor(
        work=_optional_path(body, "work"),
        whisper_model=_optional_path(body, "whisper_model"),
        vad_model=_optional_path(body, "vad_model"),
        ollama_models=_optional_path(body, "ollama_models"),
        caption_model=caption,
        stream=buf,
    )
    return _ok_reply(
        {"ok": code == 0, "checks": [c.as_dict() for c in checks]},
        buf.getvalue(),
        exit_code=code,
    )


def _setup_models(body: Mapping[str, object]) -> dict[str, object]:
    """Download/verify Whisper + VAD models and pull Ollama caption model."""
    _check_keys(
        body,
        frozenset({"whisper_model", "vad_model", "ollama_models", "caption_model"}),
    )
    caption = _caption_model(body)
    buf = io.StringIO()
    code, results = cd_setup_models.run_setup_models(
        whisper_model=_optional_path(body, "whisper_model"),
        vad_model=_optional_path(body, "vad_model"),
        ollama_models=_optional_path(body, "ollama_models"),
        caption_model=caption,
        stream=buf,
    )
    ready = sum(1 for r in results if r.status in ("present", "downloaded", "pulled"))
    failed = sum(1 for r in results if r.status == "failed")
    return _ok_reply(
        {
            "ok": code == 0,
            "ready": ready,
            "failed": failed,
            "models": [r.as_dict() for r in results],
        },
        buf.getvalue(),
        exit_code=code,
    )


def _clean_clips(body: Mapping[str, object]) -> dict[str, object]:
    """Run clean on the latest clips folder of a run."""
    return csa_stages.handle_clean_clips(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        optional_path=_optional_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _categorize_clips(body: Mapping[str, object]) -> dict[str, object]:
    """Run categorize on the latest clips/clean folder of a run."""
    return csa_stages.handle_categorize_clips(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        optional_path=_optional_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _replan_run(body: Mapping[str, object]) -> dict[str, object]:
    """Run replan from a run folder's signals.json."""
    return csa_stages.handle_replan_run(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        optional_path=_optional_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _compare_clip(body: Mapping[str, object]) -> dict[str, object]:
    """Run video or audio filter comparison."""
    return csa_stages.handle_compare_clip(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        optional_path=_optional_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _keep_outputs(body: Mapping[str, object]) -> dict[str, object]:
    """Copy run outputs to a destination folder and optionally retire the work area."""
    return csa_stages.handle_keep_outputs(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        optional_path=_optional_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _load_library(body: Mapping[str, object]) -> dict[str, object]:
    """Load a categorized run folder's clips for the Library / Re-date tab."""
    return csa_library.handle_load_library(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
    )


def _preview_recategorize(body: Mapping[str, object]) -> dict[str, object]:
    """Preview old -> new paths for overrides/shifts without modifying disk."""
    return csa_library.handle_recategorize(
        body,
        dry_run=True,
        check_keys=_check_keys,
        require_path=_require_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
        bad_request=BadRequest,
    )


def _apply_recategorize(body: Mapping[str, object]) -> dict[str, object]:
    """Apply overrides/shifts in place with backup and return updated library."""
    return csa_library.handle_recategorize(
        body,
        dry_run=False,
        check_keys=_check_keys,
        require_path=_require_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
        bad_request=BadRequest,
    )


def _compile_library(body: Mapping[str, object]) -> dict[str, object]:
    """Compile dated clips in a categorized folder into day/month/year MP4s."""
    return csa_library.handle_compile_library(
        body,
        check_keys=_check_keys,
        require_path=_require_path,
        ok_reply=_ok_reply,
        error_reply=error_reply,
        bad_request=BadRequest,
    )


#: Declared backend actions, matching camsplit-review.page-app.json.
ACTIONS: Final[Mapping[str, ActionHandler]] = {
    "load-run": _load_run,
    "update-plan": _update_plan,
    "cut-plan": _cut_plan,
    "clean-clips": _clean_clips,
    "categorize-clips": _categorize_clips,
    "replan-run": _replan_run,
    "compare-clip": _compare_clip,
    "keep-outputs": _keep_outputs,
    "load-library": _load_library,
    "preview-recategorize": _preview_recategorize,
    "apply-recategorize": _apply_recategorize,
    "compile-library": _compile_library,
    "doctor": _doctor,
    "setup-models": _setup_models,
}


def dispatch(action: str, body: Mapping[str, object]) -> dict[str, object]:
    """Run the handler registered for *action* on *body*."""
    return ACTIONS[action](body)
