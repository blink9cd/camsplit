"""Action handlers for the Windows Dock PageApp bridge (`dk_page_bridge`).

Implements all ten PageApp backend actions declared in ``dk_win_install.py``:
``get-manifest-ui``, ``get-status``, ``enqueue``, ``run-global``, ``stop``,
``remove``, ``forget``, ``save-settings``, ``save-toml-switches``, and
``set-notifications``.

Every handler returns a schema-1 JSON reply envelope
(``{"schema": 1, "ok": True, ...}`` or ``{"schema": 1, "ok": False, "error": "..."}``)
compatible with ``TrayKit.Core.PageAppReplyShaper``.

Entry point assumptions: imported with ``dock_kit/src`` and sibling utilities
(``atomic_write``, ``bounded_run``, ``run_lock``) on ``sys.path``.
"""

from __future__ import annotations

import io
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

import atomic_write

import dk_cli_modes
import dk_drain
import dk_enqueue
import dk_handoff
import dk_history
import dk_page_views
import dk_running
import dk_secrets_spec
import dk_settings_spec
import dk_settings_values
import dk_spool
import dk_status
import dk_stop
import dk_toml_switches
from dk_actions import RUN, StopSpec
from dk_manifest import Manifest
from dk_settings_values import SettingValue
from dk_toml_switches import TomlSwitchSpec

#: Envelope schema version required by ``TrayKit.Core.PageAppReplyShaper``.
ENVELOPE_SCHEMA: Final = 1
#: Default and maximum history rows returned by ``get-status``.
DEFAULT_STATUS_ROWS: Final = 50
MAX_STATUS_ROWS: Final = 500
#: All ten bridge action names matching ``dk_win_install.BRIDGE_ACTIONS``.
ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "get-manifest-ui",
        "get-status",
        "enqueue",
        "run-global",
        "stop",
        "remove",
        "forget",
        "save-settings",
        "save-toml-switches",
        "set-notifications",
    }
)


class BadRequest(ValueError):
    """Raised when a bridge request fails schema or argument validation."""


@dataclass(frozen=True)
class BridgeContext:
    """Dependencies for executing one PageApp bridge action."""

    manifest: Manifest
    state: Path
    entry: Path
    home: Path
    spawn_drainer: Callable[[Path], None]
    stop_seams: dk_stop.StopSeams | None = None
    clock_ns: Callable[[], int] = time.time_ns


def ok_reply(**payload: object) -> dict[str, object]:
    """Build a schema-1 success reply envelope."""
    return {"schema": ENVELOPE_SCHEMA, "ok": True, **payload}


def error_reply(message: str) -> dict[str, object]:
    """Build a schema-1 error reply envelope."""
    return {"schema": ENVELOPE_SCHEMA, "ok": False, "error": message}


def dispatch(
    action: str, body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Dispatch one validated bridge action and return its schema-1 reply."""
    handler = _HANDLERS.get(action)
    if handler is None:
        return error_reply(f"unknown action: {action}")
    try:
        return handler(body, ctx)
    except (BadRequest, ValueError, OSError) as exc:
        return error_reply(str(exc))


def _handle_get_manifest_ui(
    _body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Return normalized manifest UI metadata without any secret values."""
    manifest = ctx.manifest
    status_doc = dk_status.status_document(manifest, ctx.state, 0)
    raw_actions = cast("list[dict[str, object]]", status_doc["actions"])
    item_actions = [a for a in raw_actions if a.get("scope") != "global"]
    global_actions = [a for a in raw_actions if a.get("scope") == "global"]
    settings_error: str | None = None
    try:
        settings_values: dict[str, object] = dict(
            dk_settings_values.read_values(ctx.state)
        )
    except dk_settings_values.SettingsFileError as exc:
        settings_values = {}
        settings_error = str(exc)
    app = manifest.app
    record_spec = (
        None
        if manifest.record is None
        else {
            "file": manifest.record.file,
            "under_setting": manifest.record.under_setting,
        }
    )
    app_view: dict[str, object] = {
        "display_name": manifest.action_title if app is None else app.display_name,
        "help_line": None if app is None else app.help_line,
        "choose_label": None if app is None else app.choose_label,
        "cover": status_doc["cover"],
        "record": record_spec,
        "tracks": status_doc["tracks"],
        "media": status_doc.get("media"),
    }
    reply = ok_reply(
        name=manifest.name,
        display_name=app_view["display_name"],
        accepts={
            "folders": manifest.accepts.folders,
            "extensions": list(manifest.accepts.extensions),
            "expand": manifest.accepts.expand,
        },
        actions=item_actions,
        global_actions=global_actions,
        settings=[
            dk_settings_spec.declaration_document(spec) for spec in manifest.settings
        ],
        settings_values=settings_values,
        collapsed_groups=list(manifest.collapsed_groups),
        secrets=[dk_secrets_spec.secret_document(spec) for spec in manifest.secrets],
        toml_switches=dk_toml_switches.serialize_toml_switches(manifest.toml_switches),
        toml_switch_values={
            spec.id: dk_page_views.read_toml_switch(spec, ctx.home)
            for spec in manifest.toml_switches
        },
        app=app_view,
        notifications_allowed=dk_page_views.notifications_allowed(ctx.state),
    )
    if settings_error is not None:
        reply["settings_error"] = settings_error
    return reply


def _handle_get_status(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Return status document plus optional selected job record and previews."""
    raw_rows = body.get("rows", DEFAULT_STATUS_ROWS)
    if isinstance(raw_rows, bool) or not isinstance(raw_rows, int):
        raise BadRequest("rows must be an integer")
    rows = max(1, min(raw_rows, MAX_STATUS_ROWS))
    status_doc = dk_status.status_document(ctx.manifest, ctx.state, rows)
    extras: dict[str, object] = {}
    selected = body.get("selected_job_id")
    if isinstance(selected, str) and selected:
        extras = dk_page_views.attach_selected_details(
            status_doc, selected, ctx.manifest
        )
    return ok_reply(**status_doc, **extras)


def _handle_enqueue(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Validate and enqueue item paths, then spawn the background drainer."""
    raw_paths = body.get("paths")
    if (
        not isinstance(raw_paths, list)
        or not raw_paths
        or not all(isinstance(p, str) and p for p in raw_paths)
    ):
        raise BadRequest("paths must be a non-empty list of path strings")
    action_raw = body.get("action", RUN)
    if not isinstance(action_raw, str) or action_raw not in ctx.manifest.actions:
        raise BadRequest(f"unknown action: {action_raw!r}")
    if ctx.manifest.actions[action_raw].is_global:
        raise BadRequest(f"action {action_raw!r} is global; use run-global")
    extra_raw = body.get("extra_file")
    if extra_raw is not None and (not isinstance(extra_raw, str) or not extra_raw):
        raise BadRequest("extra_file must be a non-empty path string")
    extra_path = Path(extra_raw) if isinstance(extra_raw, str) else None
    seams = dk_drain.Seams(
        run_item=dk_drain.run_streamed,
        notify=lambda _argv: 0,
        clock_ns=ctx.clock_ns,
        now_iso=lambda: "",
    )
    cli_ctx = dk_cli_modes.Context(
        manifest=ctx.manifest,
        state=ctx.state,
        entry=ctx.entry,
        home=ctx.home,
        seams=seams,
        stop_seams=dk_stop.real_seams() if ctx.stop_seams is None else ctx.stop_seams,
        out=io.StringIO(),
    )
    refused, jobs = dk_enqueue.enqueue(
        cli_ctx,
        [Path(p) for p in raw_paths],
        action_raw,
        ask=False,
        file=extra_path,
    )
    if jobs:
        ctx.spawn_drainer(ctx.entry)
    return ok_reply(job_ids=[job.job_id for job in jobs], refused=refused)


def _handle_run_global(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Enqueue a declared global action and spawn the background drainer."""
    action_raw = body.get("action")
    if not isinstance(action_raw, str) or action_raw not in ctx.manifest.actions:
        raise BadRequest(f"unknown action: {action_raw!r}")
    if not ctx.manifest.actions[action_raw].is_global:
        raise BadRequest(f"action {action_raw!r} is not a global action")
    job = dk_spool.enqueue_global(ctx.state, ctx.clock_ns, action=action_raw)
    ctx.spawn_drainer(ctx.entry)
    return ok_reply(job_id=job.job_id)


def _handle_stop(body: Mapping[str, object], ctx: BridgeContext) -> dict[str, object]:
    """Stop the named or currently running job via ``dk_stop``."""
    raw_id = body.get("job_id")
    if raw_id is None:
        running = dk_running.read(ctx.state)
        if running is None:
            return error_reply("no job is currently running")
        job_id = running.job_id
    elif isinstance(raw_id, str) and raw_id:
        job_id = raw_id
    else:
        raise BadRequest("job_id must be a non-empty string")
    running_now = dk_running.read(ctx.state)
    spec = StopSpec()
    if running_now is not None and running_now.job_id == job_id:
        action_obj = ctx.manifest.actions.get(running_now.action)
        if action_obj is None:
            return error_reply(
                f"it runs {running_now.action}, which the manifest does not declare"
            )
        spec = action_obj.stop
    seams = dk_stop.real_seams() if ctx.stop_seams is None else ctx.stop_seams
    try:
        result = dk_stop.stop(ctx.state, job_id, spec, seams)
    except dk_stop.StopRefused as exc:
        return error_reply(str(exc))
    return ok_reply(result=result, job_id=job_id)


def _handle_remove(body: Mapping[str, object], ctx: BridgeContext) -> dict[str, object]:
    """Remove a pending job from ``pending/``."""
    job_id = body.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise BadRequest("job_id must be a non-empty string")
    removed = dk_spool.remove_waiting(ctx.state, job_id)
    return ok_reply(removed=removed, job_id=job_id)


def _handle_forget(body: Mapping[str, object], ctx: BridgeContext) -> dict[str, object]:
    """Remove one, several, or all finished jobs from ``history.jsonl``."""
    if body.get("all") is True:
        removed = dk_history.forget_all(ctx.state)
        return ok_reply(removed=removed)
    if "job_ids" in body:
        raw_ids = body["job_ids"]
        if not isinstance(raw_ids, list) or not all(
            isinstance(item, str) for item in raw_ids
        ):
            raise BadRequest("job_ids must be a list of strings")
        ids = list(raw_ids)
    elif "job_id" in body:
        raw_id = body["job_id"]
        if not isinstance(raw_id, str):
            raise BadRequest("job_id must be a string")
        ids = [raw_id]
    else:
        raise BadRequest("forget requires job_id, job_ids, or all: true")
    for job_id in ids:
        if not dk_spool.JOB_ID_PATTERN.match(job_id):
            raise BadRequest(f"not a job id: {job_id!r}")
    removed = dk_history.forget(ctx.state, ids)
    return ok_reply(removed=removed)


def _handle_save_settings(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Validate and atomically write ``tool-settings.json``."""
    raw_values = body.get("values")
    if not isinstance(raw_values, dict):
        raise BadRequest("values must be a JSON object")
    known = {spec.key for spec in ctx.manifest.settings}
    cleaned: dict[str, SettingValue | None] = {}
    for key, val in raw_values.items():
        if key not in known:
            continue
        if val is not None and not isinstance(val, bool | int | float | str):
            raise BadRequest(f"invalid value for setting {key!r}")
        cleaned[key] = val
    present: dict[str, SettingValue] = {
        k: v for k, v in cleaned.items() if v is not None
    }
    failure = dk_settings_values.check_values(ctx.manifest.settings, present)
    if failure is not None:
        return error_reply(failure)
    dk_spool.make_private_dir(ctx.state)
    dk_settings_values.write_values(ctx.state, cleaned, known=known)
    return ok_reply(values=dk_settings_values.read_values(ctx.state))


def _handle_save_toml_switches(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Validate and atomically update declared TOML boolean switches."""
    raw_values = body.get("values")
    if not isinstance(raw_values, dict):
        raise BadRequest("values must be a JSON object")
    by_id = {spec.id: spec for spec in ctx.manifest.toml_switches}
    updates_by_target: dict[str, list[tuple[TomlSwitchSpec, bool]]] = {}
    for switch_id, value in raw_values.items():
        spec = by_id.get(switch_id)
        if spec is None:
            raise BadRequest(f"unknown toml switch: {switch_id!r}")
        if not isinstance(value, bool):
            raise BadRequest(f"switch {switch_id!r} must be true or false")
        updates_by_target.setdefault(spec.target, []).append((spec, value))
    for target, updates in updates_by_target.items():
        path = dk_page_views.resolve_home_target(ctx.home, target)
        try:
            content = atomic_write.read_bytes_nofollow(
                path, max_bytes=dk_page_views.MAX_TOML_BYTES
            ).data.decode("utf-8")
        except FileNotFoundError:
            content = ""
        for spec, value in updates:
            content = dk_page_views.upsert_toml_bool(
                content, spec.section, spec.key, value
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_bytes(
            path, content.encode("utf-8"), mode=dk_spool.PRIVATE_FILE_MODE
        )
    return ok_reply(
        values={
            spec.id: dk_page_views.read_toml_switch(spec, ctx.home)
            for spec in ctx.manifest.toml_switches
        }
    )


def _handle_set_notifications(
    body: Mapping[str, object], ctx: BridgeContext
) -> dict[str, object]:
    """Atomically write ``{"allowed": bool}`` to ``app-notifications.json``."""
    allowed = body.get("allowed")
    if not isinstance(allowed, bool):
        raise BadRequest("allowed must be true or false")
    dk_spool.make_private_dir(ctx.state)
    payload = (json.dumps({"allowed": allowed}, ensure_ascii=True) + "\n").encode(
        "ascii"
    )
    atomic_write.replace_bytes(
        ctx.state / dk_handoff.NOTIFICATIONS_FILE,
        payload,
        mode=dk_spool.PRIVATE_FILE_MODE,
    )
    return ok_reply(allowed=allowed)


_HANDLERS: Final[
    dict[str, Callable[[Mapping[str, object], BridgeContext], dict[str, object]]]
] = {
    "get-manifest-ui": _handle_get_manifest_ui,
    "get-status": _handle_get_status,
    "enqueue": _handle_enqueue,
    "run-global": _handle_run_global,
    "stop": _handle_stop,
    "remove": _handle_remove,
    "forget": _handle_forget,
    "save-settings": _handle_save_settings,
    "save-toml-switches": _handle_save_toml_switches,
    "set-notifications": _handle_set_notifications,
}
