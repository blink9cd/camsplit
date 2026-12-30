"""Pure view/state helpers for the Windows Dock PageApp bridge (`dk_page_actions`).

Provides safe TOML boolean switch reading and line-preserving updates, notification
preference reading, and bounded selected-job record/cover/picture/media preview
attachment for ``get-status``.

Entry point assumptions: imported with ``dock_kit/src`` and sibling ``atomic_write``
on ``sys.path``.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import atomic_write

import dk_cover
import dk_handoff
import dk_record_path
from dk_manifest import Manifest
from dk_media_callouts import MediaSpec
from dk_toml_switches import HOME_PREFIX, TomlSwitchSpec

#: Maximum bytes read from a single job record JSON file (2 MiB).
MAX_RECORD_BYTES: Final = 2 * 1024 * 1024
#: Maximum bytes read from a TOML switch config file (256 KiB).
MAX_TOML_BYTES: Final = 256 * 1024

_SECTION_RE: Final = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_KEY_RE: Final = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)(.*)$")


def notifications_allowed(state: Path) -> bool:
    """Read ``app-notifications.json`` (defaults to True when absent)."""
    path = state / dk_handoff.NOTIFICATIONS_FILE
    if not os.path.lexists(path):
        return True
    try:
        raw = atomic_write.read_bytes_nofollow(
            path, max_bytes=dk_handoff.MAX_FILE_BYTES
        ).data
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(doc, dict) and doc.get("allowed") is True


def resolve_home_target(home: Path, target: str) -> Path:
    """Resolve a ``~/...`` target safely inside *home*, refusing links or escapes."""
    rel = target.removeprefix(HOME_PREFIX)
    try:
        resolved_home = home.resolve()
        candidate = (resolved_home / rel).resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"cannot resolve target path {target}: {exc}") from exc
    if not candidate.is_relative_to(resolved_home):
        raise ValueError(f"target escapes home directory: {target}")
    current = home / rel
    while current != home and current.parent != current:
        try:
            info = current.lstat()
        except FileNotFoundError:
            current = current.parent
            continue
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            raise ValueError(f"refused symlink in target path: {target}")
        current = current.parent
    return home / rel


def read_toml_switch(spec: TomlSwitchSpec, home: Path) -> bool:
    """Read one boolean TOML switch value, falling back to ``spec.default``."""
    try:
        path = resolve_home_target(home, spec.target)
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_TOML_BYTES).data
        doc: object = tomllib.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return spec.default
    node: object = doc
    for part in spec.section.split("."):
        if not isinstance(node, dict):
            return spec.default
        node = node.get(part)
    if isinstance(node, dict) and isinstance(node.get(spec.key), bool):
        return bool(node[spec.key])
    return spec.default


def _advance_toml_scan(
    line: str, in_ml: str | None, bracket_depth: int
) -> tuple[str | None, int]:
    """Update TOML multiline-string quote and array bracket depth across *line*."""
    i, n = 0, len(line)
    while i < n:
        if in_ml is not None:
            if in_ml == '"""' and line[i] == "\\":
                i += 2
                continue
            if line[i : i + 3] == in_ml:
                in_ml = None
                i += 3
                continue
            i += 1
            continue
        ch = line[i]
        if ch == "#":
            break
        if line[i : i + 3] in ('"""', "'''"):
            in_ml = line[i : i + 3]
            i += 3
            continue
        if ch == '"':
            i += 1
            while i < n and line[i] != '"':
                i += 2 if line[i] == "\\" else 1
            i += 1
            continue
        if ch == "'":
            i += 1
            while i < n and line[i] != "'":
                i += 1
            i += 1
            continue
        if ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
        i += 1
    return in_ml, bracket_depth


def upsert_toml_bool(content: str, section: str, key: str, value: bool) -> str:
    """Update or insert ``key = true|false`` under ``[section]``, preserving layout."""
    bool_lit = "true" if value else "false"
    lines = content.splitlines(keepends=True)
    current_section: str | None = None
    section_start: int | None = None
    section_end: int | None = None
    in_ml: str | None = None
    bracket_depth = 0
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.rstrip("\r\n")
        if in_ml is None and bracket_depth == 0:
            if stripped.lstrip().startswith("[["):
                if section_start is not None and section_end is None:
                    section_end = idx
                current_section = None
                continue
            sec_match = _SECTION_RE.match(stripped)
            if sec_match is not None:
                if section_start is not None and section_end is None:
                    section_end = idx
                current_section = sec_match.group(1).strip()
                if current_section == section:
                    section_start = idx
                continue
            if current_section == section:
                key_match = _KEY_RE.match(stripped)
                if key_match is not None and key_match.group(2) == key:
                    eol = "\r\n" if raw_line.endswith("\r\n") else "\n"
                    indent, name, eq = (
                        key_match.group(1),
                        key_match.group(2),
                        key_match.group(3),
                    )
                    lines[idx] = f"{indent}{name}{eq}{bool_lit}{eol}"
                    return "".join(lines)
        in_ml, bracket_depth = _advance_toml_scan(stripped, in_ml, bracket_depth)
    if section_start is not None:
        insert_at = len(lines) if section_end is None else section_end
        if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
            lines[insert_at - 1] += "\n"
        lines.insert(insert_at, f"{key} = {bool_lit}\n")
        return "".join(lines)
    prefix = content
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    if prefix and not prefix.endswith("\n\n"):
        prefix += "\n"
    return f"{prefix}[{section}]\n{key} = {bool_lit}\n"


def _find_job_row(
    status_doc: Mapping[str, object], job_id: str
) -> Mapping[str, object] | None:
    """Locate *job_id* in running or history rows of *status_doc*."""
    running = status_doc.get("running")
    if isinstance(running, dict) and running.get("job_id") == job_id:
        return running
    history = status_doc.get("history")
    if isinstance(history, list):
        for row in history:
            if isinstance(row, dict) and row.get("job_id") == job_id:
                return row
    return None


def _item_folder(item_str: str) -> Path | None:
    """Return the folder for *item_str* (itself if dir, parent if file), else None."""
    if not item_str:
        return None
    path = Path(item_str)
    if path.is_dir():
        return path
    return path.parent if path.is_file() else None


def _load_job_record(job: Mapping[str, object]) -> dict[str, object] | None:
    """Safely load the JSON record file for *job*, enforcing containment and size cap."""
    rec_rel, rec_base = dk_record_path.checked_record_pair(
        job.get("record"), job.get("record_base")
    )
    if rec_rel is None:
        return None
    base = (
        Path(rec_base)
        if rec_base is not None
        else _item_folder(str(job.get("item") or ""))
    )
    if base is None:
        return None
    try:
        resolved_base = base.resolve()
        target = resolved_base / rec_rel
        if not target.resolve().is_relative_to(resolved_base):
            return None
        raw = atomic_write.read_bytes_nofollow(target, max_bytes=MAX_RECORD_BYTES).data
        parsed = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError, RuntimeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _dotted_string(obj: Mapping[str, object], dotted: str) -> str | None:
    """Read a string at *dotted* inside *obj*, or None."""
    node: object = obj
    for part in dotted.split("."):
        if not isinstance(node, Mapping):
            return None
        node = node.get(part)
    return node if isinstance(node, str) and node else None


def _safe_relative_preview(base: Path, rel: str) -> dict[str, object] | None:
    """Load a picture preview at *rel* strictly inside *base*."""
    checked = dk_record_path.checked_record_path(rel)
    if checked is None:
        return None
    try:
        resolved_base = base.resolve()
        target = resolved_base / checked
        if not target.resolve().is_relative_to(resolved_base):
            return None
    except (OSError, RuntimeError):
        return None
    return dk_cover.load_picture_preview(target)


def attach_selected_details(
    status_doc: Mapping[str, object],
    selected_job_id: str,
    manifest: Manifest,
) -> dict[str, object]:
    """Load record JSON, cover preview, picture previews, and media previews."""
    job = _find_job_row(status_doc, selected_job_id)
    if job is None:
        return {
            "selected_record": None,
            "cover_preview": None,
            "picture_previews": [],
            "media_previews": None,
        }
    record = _load_job_record(job)
    item_str = str(job.get("item") or "")
    item_dir = _item_folder(item_str)
    cover_preview = (
        dk_cover.load_cover_preview(Path(item_str), manifest.app.cover)
        if manifest.app is not None and manifest.app.cover is not None and item_str
        else None
    )
    action_obj = manifest.actions.get(str(job.get("action") or ""))
    picture_previews: list[dict[str, object]] = []
    if action_obj is not None and item_dir is not None:
        for pic in action_obj.pictures:
            for rel in pic.files:
                preview = _safe_relative_preview(item_dir, rel)
                if preview is not None:
                    picture_previews.append(
                        {"label": pic.label, "action": pic.action, **preview}
                    )
                    break
    media_spec: MediaSpec | None = (
        action_obj.media
        if action_obj is not None and action_obj.media is not None
        else manifest.media
    )
    media_previews: dict[str, object] | None = None
    if media_spec is not None and record is not None and item_dir is not None:
        before_rel = _dotted_string(record, media_spec.before)
        after_rel = _dotted_string(record, media_spec.after)
        before_img = (
            _safe_relative_preview(item_dir, before_rel)
            if before_rel is not None
            else None
        )
        after_img = (
            _safe_relative_preview(item_dir, after_rel)
            if after_rel is not None
            else None
        )
        if before_img is not None or after_img is not None:
            media_previews = {"before": before_img, "after": after_img}
    return {
        "selected_record": record,
        "cover_preview": cover_preview,
        "picture_previews": picture_previews,
        "media_previews": media_previews,
    }
