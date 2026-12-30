"""Action validation and session-scoped dispatch for the loopback review server."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import cd_review_jobs
import cd_review_media
import cd_review_tape

type Dispatcher = Callable[[str, Mapping[str, object]], dict[str, object]]

#: Actions accepted over POST /api/action (matching csa_actions.ACTIONS + loopback helpers).
ALLOWED_ACTIONS: Final = frozenset(
    {
        "load-run",
        "update-plan",
        "cut-plan",
        "clean-clips",
        "categorize-clips",
        "replan-run",
        "compare-clip",
        "keep-outputs",
        *cd_review_media.LIBRARY_ACTIONS,
        "compile-status",
        "cancel-compile",
        "choose-tape",
        "choose-folder",
        "list-categorized-dirs",
        "doctor",
        "setup-models",
    }
)
#: Actions dispatched outside `dispatch_lock` so async compile stays non-blocking.
ASYNC_COMPILE_ACTIONS: Final = frozenset(
    {"compile-library", "compile-status", "cancel-compile"}
)
#: Actions that require `request["run_dir"]` to match the session's run folder.
_RUN_SCOPED_ACTIONS: Final = frozenset(
    {
        "load-run",
        "update-plan",
        "cut-plan",
        "clean-clips",
        "categorize-clips",
        "replan-run",
        "compare-clip",
        "keep-outputs",
    }
)
#: Actions that always require `request["tape"]` to match the session's pinned tape.
_TAPE_SCOPED_ACTIONS: Final = frozenset({"cut-plan"})
#: Actions whose optional `request["tape"]`, when supplied, must match the pinned tape.
_OPTIONAL_TAPE_SCOPED_ACTIONS: Final = frozenset(
    {"compare-clip", "clean-clips", "categorize-clips", "keep-outputs"}
)
#: Keys allowed in server-pinned global defaults forwarded to doctor / setup-models.
_DOCTOR_DEFAULT_KEYS: Final = frozenset(
    {"work", "whisper_model", "vad_model", "ollama_models", "caption_model"}
)
_SETUP_DEFAULT_KEYS: Final = frozenset(
    {"whisper_model", "vad_model", "ollama_models", "caption_model"}
)


def tokens_match(given: str | None, expected: str) -> bool:
    """Constant-time token check safe against non-ASCII Latin-1 header values."""
    if given is None:
        return False
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def _pinned_global_body(
    action: str, global_defaults: Mapping[str, object] | None
) -> dict[str, object]:
    """Filter server-pinned *global_defaults* down to the keys *action* accepts."""
    if not global_defaults:
        return {}
    allowed = _DOCTOR_DEFAULT_KEYS if action == "doctor" else _SETUP_DEFAULT_KEYS
    return {k: v for k, v in global_defaults.items() if k in allowed and v is not None}


def _work_dir(global_defaults: Mapping[str, object] | None) -> Path | None:
    """Extract server-pinned work folder from *global_defaults*, or None."""
    if not global_defaults:
        return None
    raw = global_defaults.get("work")
    return Path(raw) if isinstance(raw, str) and raw.strip() else None


def _native_error(msg_id: object, detail: str) -> tuple[int, dict[str, object]]:
    """Return a 403 native bridge error envelope."""
    return 403, {
        "id": msg_id,
        "ok": False,
        "error": {"kind": "native", "detail": detail},
    }


def _ok_wrap(msg_id: object, reply: dict[str, object]) -> tuple[int, dict[str, object]]:
    """Wrap a backend reply in a 200 bridge response envelope."""
    return 200, {"id": msg_id, "ok": True, "reply": reply}


def handle_action(
    *,
    token: str,
    given_token: str | None,
    payload: Mapping[str, object],
    dispatcher: Dispatcher,
    run_dir: Path | None,
    tape: Path | None,
    global_defaults: Mapping[str, object] | None = None,
    session_tape: list[Path] | None = None,
    session_library: list[Path | None] | None = None,
    tape_picker: Callable[[], Path | None] = cd_review_tape.pick_tape_native,
    folder_picker: Callable[
        [Path | None], Path | None
    ] = cd_review_tape.pick_folder_native,
    compile_jobs: cd_review_jobs.CompileJobManager | None = None,
) -> tuple[int, dict[str, object]]:
    """Validate CSRF token, action, and session scope; dispatch and return `(status, body)`."""
    msg_id = payload.get("id")
    if not tokens_match(given_token, token):
        return _native_error(msg_id, "invalid review token")
    action = payload.get("action")
    request = payload.get("request")
    if not isinstance(action, str) or action not in ALLOWED_ACTIONS:
        return 200, {
            "id": msg_id,
            "ok": False,
            "error": {"kind": "unknown-action", "detail": f"unknown action {action!r}"},
        }
    work_dir = _work_dir(global_defaults)
    if action == "choose-tape":
        return cd_review_tape.handle_choose_tape(msg_id, session_tape, tape_picker)
    if action == "choose-folder":
        return cd_review_tape.handle_choose_folder(msg_id, work_dir, folder_picker)
    if action == "list-categorized-dirs":
        dirs = cd_review_tape.list_categorized_dirs(work_dir)
        return _ok_wrap(
            msg_id,
            {
                "schema": 1,
                "exit": 0,
                "report": "",
                "warnings": [],
                "result": {"ok": True, "dirs": dirs},
            },
        )
    if action == "compile-status":
        reply = (
            compile_jobs.status()
            if compile_jobs is not None
            else {
                "schema": 1,
                "exit": 0,
                "report": "",
                "warnings": [],
                "result": {"ok": True, "running": False, "status": "idle"},
            }
        )
        return _ok_wrap(msg_id, reply)
    if action == "cancel-compile":
        reply = (
            compile_jobs.cancel()
            if compile_jobs is not None
            else {
                "schema": 1,
                "exit": 0,
                "report": "",
                "warnings": [],
                "result": {"ok": True, "canceled": False, "status": "idle"},
            }
        )
        return _ok_wrap(msg_id, reply)
    current_tape = session_tape[0] if session_tape else tape
    body: Mapping[str, object] = request if isinstance(request, Mapping) else {}
    if action in _RUN_SCOPED_ACTIONS:
        if run_dir is None or body.get("run_dir") != str(run_dir):
            return _native_error(msg_id, "run_dir does not match session")
        if action in _TAPE_SCOPED_ACTIONS and (
            current_tape is None or body.get("tape") != str(current_tape)
        ):
            return _native_error(msg_id, "tape does not match session")
        if (
            action in _OPTIONAL_TAPE_SCOPED_ACTIONS
            and body.get("tape") is not None
            and (current_tape is None or body.get("tape") != str(current_tape))
        ):
            return _native_error(msg_id, "tape does not match session")
        if action == "keep-outputs" and (
            not global_defaults or not global_defaults.get("keep_dest")
        ):
            return _native_error(msg_id, "keep destination is not configured")
        body = cd_review_tape.apply_session_defaults(action, body, global_defaults)
    elif action in cd_review_media.LIBRARY_ACTIONS:
        ok_lib, reason = cd_review_media.validate_library_request(
            action, body, work_dir, session_library
        )
        if not ok_lib:
            return _native_error(msg_id, reason)
        if action == "compile-library" and compile_jobs is not None:
            return _ok_wrap(msg_id, compile_jobs.start(body))
    else:
        body = _pinned_global_body(action, global_defaults)
    try:
        reply = dispatcher(action, body)
    except Exception:  # noqa: BLE001 - sanitize unexpected backend failures in bridge envelope
        return 200, {
            "id": msg_id,
            "ok": False,
            "error": {"kind": "backend", "detail": "backend error"},
        }
    cd_review_media.record_loaded_library(action, reply, session_library)
    return _ok_wrap(msg_id, reply)
