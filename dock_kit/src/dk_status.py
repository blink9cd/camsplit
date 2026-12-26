"""The status document: what the Dock app reads, as one JSON object, format 1.

`status_document` gathers, for one tool's state folder, whether a drainer holds the
queue, the jobs waiting, the job running and its progress, the newest history rows, and
the manifest's window sections (the app's names, each action with the rows it is offered
on, its offer rule's causes, its pictures and its callouts, the tracks guide, the media
paths). The CLI prints it with ``--mode status --format json``; ``dock_kit.md`` lists
every field.

It reads only, and never takes the lock: the drain lock is probed, not held, waiting job
files are read but never moved (one that is not a job is left out, for the next drainer
to set aside), and nothing is created, so a fresh home stays empty. ``running.json``
counts only while a drainer holds the queue, since one left by a stopped drainer is
stale. The running job's process group and the drainer's pid are never printed.

Entry point assumptions: imported with this folder and the sibling ``run_lock`` and
``atomic_write`` libraries on ``sys.path``. Touches only the state folder it is handed.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Final

import atomic_write
import run_lock

import dk_history
import dk_running
import dk_spool
from dk_actions import Action
from dk_drain import lock_path
from dk_handoff import NOTIFICATIONS_FILE
from dk_manifest import Manifest
from dk_media_callouts import CalloutSpec, MediaSpec
from dk_view_spec import AppSpec, CoverSpec, TracksSpec

#: The document's format; the app refuses any other.
FORMAT: Final = 1
#: The running job's stop grace, in seconds: the key the app reads, a contract.
GRACE_KEY: Final = "grace_seconds"
_PENDING: Final = "pending"


def status_document(manifest: Manifest, state: Path, rows: int) -> dict[str, object]:
    """The status document for *manifest*'s tool and its state folder *state*.

    *rows* is how many history rows it holds, newest first. Reads only, never takes the
    lock (see the module docstring).
    """
    folder = os.path.abspath(state)
    # pending/ is listed before the lock is probed: a drainer that claims a job between
    # the two then reads as draining, never as idle with nothing waiting, which the app
    # would take as the moment to mark a followed run checked.
    waiting = _waiting(state)
    draining = run_lock.is_held(lock_path(state), private=True)
    view = dk_history.read_history(state, rows)
    app = manifest.app
    return {
        "format": FORMAT,
        "name": manifest.name,
        "display_name": None if app is None else app.display_name,
        "help_line": None if app is None else app.help_line,
        # Left out without one, so an app's status keeps its shape from before the key.
        **_choose_label(app),
        "state_dir": folder,
        "history_file": os.path.join(folder, dk_history.HISTORY_NAME),
        "notifications_file": os.path.join(folder, NOTIFICATIONS_FILE),
        "draining": draining,
        "waiting": waiting,
        "running": _running(manifest, state) if draining else None,
        "history": [_history_row(record) for record in reversed(view.records)],
        "skipped_history_lines": view.skipped,
        # Every record the file holds, so the app can tell the rows above are not all.
        "history_total": view.total,
        # Items whose newest run Clear Checked or the age-out removed: no row offers
        # their actions until a new run.
        "cleared_items": list(view.cleared),
        "actions": [_action(action) for action in manifest.actions.values()],
        "tracks": None if manifest.tracks is None else _tracks(manifest.tracks),
        "cover": _cover(None if app is None else app.cover),
        **_media(manifest.media),
    }


def _choose_label(app: AppSpec | None) -> dict[str, object]:
    """``choose_label`` and the manifest's label, or nothing when it names none."""
    if app is None or app.choose_label is None:
        return {}
    return {"choose_label": app.choose_label}


def _waiting(state: Path) -> list[dict[str, object]]:
    """Each job in ``pending/``, oldest first; a file that is not one is left out."""
    jobs: list[dict[str, object]] = []
    for name in dk_spool.pending_names(state):
        path = state / _PENDING / name
        try:
            raw = atomic_write.read_bytes_nofollow(
                path, max_bytes=dk_spool.MAX_JOB_BYTES
            ).data
            job = dk_spool.parse_job(path, raw)
        # OSError: claimed (gone) since the listing, a link, a folder, or over the cap.
        except (OSError, dk_spool.JobError):
            continue
        jobs.append({"job_id": job.job_id, "item": job.item_text, "action": job.action})
    return jobs


def _running(manifest: Manifest, state: Path) -> dict[str, object] | None:
    """The running job without its process ids, and its action's stop grace."""
    running = dk_running.read(state)
    if running is None:
        return None
    shown: dict[str, object] = {
        "job_id": running.job_id,
        "item": running.item,
        "action": running.action,
        "started": running.started,
        "progress": running.progress,
        "progress_values": running.progress_values,
        "record": running.record,
        "record_base": running.record_base,
    }
    action = manifest.actions.get(running.action)
    if action is not None:
        # The app bounds its Stop call by this, a number: a stop waits the whole grace
        # before it kills. An undeclared action has none, so the key is left out (the
        # app then uses its own bound), and a Stop of it is refused.
        shown[GRACE_KEY] = action.stop.grace_seconds
    return shown


def _history_row(record: dk_history.Record) -> dict[str, object]:
    """One history record as the document prints it."""
    return {
        "job_id": record.job_id,
        "item": record.item,
        "action": record.action,
        "exit_code": record.exit_code,
        "summary": record.summary,
        "started": record.started,
        "ended": record.ended,
        "values": dict(record.values),
        "record": record.record,
        # Null on every row without one, so the key is always there for the app.
        "record_base": record.record_base,
    }


def _action(action: Action) -> dict[str, object]:
    """One action as the window needs it; `offer_when` in the manifest's object form.

    `symbol` and `offer_when.reason` are null when the manifest gives none; the window then
    draws its default symbol and says its default reason. `offered_on` is always a list
    (`["run"]` by default), `offer_when.because` always a list (empty by default), and
    `pictures` null when the action shows none. `media` and `callouts` are left out, not
    null, when the action declares none, and so is `again_label`.
    """
    offer = action.offer_when
    entry: dict[str, object] = {
        "name": action.name,
        "label": action.label,
        "confirm": action.confirm,
        "offer_when": (
            None
            if offer is None
            else {
                "field": offer[0],
                "above": offer[1],
                "reason": action.offer_reason,
                "because": [dataclasses.asdict(each) for each in action.offer_because],
            }
        ),
        "symbol": action.symbol,
        "tracks": None if action.tracks is None else _tracks(action.tracks),
        "offered_on": list(action.offered_on),
        "pictures": (
            [
                {"label": each.label, "files": list(each.files), "action": each.action}
                for each in action.pictures
            ]
            if action.pictures
            else None
        ),
        **_media(action.media),
    }
    if action.callouts:
        entry["callouts"] = [_callout(each) for each in action.callouts]
    if action.again_label is not None:
        entry["again_label"] = action.again_label
    if action.pick_file is not None:
        pick_entry: dict[str, object] = {
            "extensions": list(action.pick_file.extensions),
            "prompt": action.pick_file.prompt,
        }
        if action.pick_file.in_item:
            pick_entry["in_item"] = True
        entry["pick_file"] = pick_entry
    if action.is_global:
        # Left out for item actions, so an app without global actions keeps its shape.
        entry["scope"] = action.scope.value
    if action.group is not None:
        entry["group"] = action.group
    if action.group_symbol is not None:
        entry["group_symbol"] = action.group_symbol
    if action.subgroup is not None:
        entry["subgroup"] = action.subgroup
    if action.offer_without_record:
        entry["offer_without_record"] = True
    if not action.requires_setting:
        # Left out when true (the default), so existing status documents keep their shape.
        entry["requires_setting"] = False
    return entry


def _media(media: MediaSpec | None) -> dict[str, object]:
    """``media`` in the manifest's shape, its labels filled in, or nothing without one.

    `unchanged_label`, which has no default, is left out when the manifest gives none.
    """
    if media is None:
        return {}
    fields = dataclasses.asdict(media)
    return {"media": {key: text for key, text in fields.items() if text is not None}}


def _callout(callout: CalloutSpec) -> dict[str, object]:
    """One callout in the manifest's shape, an optional key it leaves out left out."""
    fields = dataclasses.asdict(callout)
    return {key: value for key, value in fields.items() if value is not None}


def _tracks(tracks: TracksSpec) -> dict[str, object]:
    """The tracks guide in the manifest's own section shape.

    `changes` and `run_notes` are left out when the manifest gives none.
    """
    paths = {
        "changes": tracks.changes,
        "run_notes": tracks.run_notes,
        "run_errors": tracks.run_errors,
    }
    return {
        "schema": {"field": tracks.schema_field, "equals": tracks.schema_value},
        "list": tracks.list_field,
        "name": tracks.name_field,
        "outcome": tracks.outcome_field,
        "unreached": tracks.unreached_field,
        "details": [[title, path] for title, path in tracks.detail_fields],
        "look_if_nonempty": list(tracks.look_if_nonempty),
        "outcomes": dict(tracks.outcomes),
        "overrides": [dataclasses.asdict(each) for each in tracks.overrides],
        "reasons": [dataclasses.asdict(each) for each in tracks.reasons],
        "notes": dict(tracks.notes),
        **{key: path for key, path in paths.items() if path is not None},
    }


def _cover(cover: CoverSpec | None) -> dict[str, object] | None:
    """Where an item's cover is, in the manifest's shape, or None without one.

    A flag that is off is left out, so a cover without flags keeps its shape.
    """
    if cover is None:
        return None
    flags = {
        "row_thumbnail": cover.row_thumbnail,
        "show_on_finished": cover.show_on_finished,
        "show_squareness": cover.show_squareness,
    }
    return {
        "files": list(cover.files),
        "embedded": cover.embedded,
        **{key: True for key, on in flags.items() if on},
    }
