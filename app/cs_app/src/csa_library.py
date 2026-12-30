"""Backend handlers for Camsplit Review's Library / Re-date tab.

Implements ``load-library``, ``preview-recategorize``, ``apply-recategorize``, and
``compile-library`` on top of ``cs_recategorize_plan``, ``cs_recategorize``, and
``cs_compile`` with strict request validation and schema-1 JSON reply envelopes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final, cast

import cs_compile
import cs_recategorize
import cs_recategorize_plan
import csa_stages
from cs_errors import CamsplitError

type CheckKeys = Callable[[Mapping[str, object], frozenset[str]], None]
type RequirePath = Callable[[Mapping[str, object], str], Path]
type OkReply = csa_stages.OkReply
type ErrorReply = Callable[[int, str], dict[str, object]]

_COMPILE_KEYS: Final = frozenset(
    {"categorized_dir", "groups", "overlay", "chapters", "year"}
)


def _parse_recategorize_inputs(
    body: Mapping[str, object],
    *,
    bad_request: type[ValueError],
) -> tuple[Mapping[str, object], list[str]]:
    """Validate optional ``overrides`` mapping and ``shifts`` string list."""
    raw_overrides = body.get("overrides", {})
    if not isinstance(raw_overrides, Mapping):
        raise bad_request("field 'overrides' must be a JSON object")
    raw_shifts = body.get("shifts", [])
    if not isinstance(raw_shifts, list) or any(
        not isinstance(item, str) for item in raw_shifts
    ):
        raise bad_request("field 'shifts' must be a list of strings")
    return raw_overrides, list(raw_shifts)


def _parse_compile_settings(
    body: Mapping[str, object],
    *,
    bad_request: type[ValueError],
) -> cs_compile.CompileSettings:
    """Validate ``groups``, ``overlay``, ``chapters``, and ``year`` for compilation."""
    raw_groups = body.get("groups", ["day", "year"])
    if (
        not isinstance(raw_groups, list)
        or not raw_groups
        or any(
            not isinstance(item, str) or item not in cs_compile.GROUP_ORDER
            for item in raw_groups
        )
    ):
        raise bad_request(
            "field 'groups' must be a non-empty list of 'day', 'month', or 'year'"
        )
    groups = tuple(kind for kind in cs_compile.GROUP_ORDER if kind in raw_groups)

    raw_overlay = body.get("overlay", "date-card")
    if not isinstance(raw_overlay, str) or raw_overlay not in cs_compile.OVERLAY_MODES:
        raise bad_request(
            "field 'overlay' must be 'date-card', 'corner-date', or 'none'"
        )
    overlay = cast(cs_compile.OverlayMode, raw_overlay)

    raw_chapters = body.get("chapters", True)
    if not isinstance(raw_chapters, bool):
        raise bad_request("field 'chapters' must be a boolean")

    raw_year = body.get("year", "")
    years: tuple[str, ...] = ()
    if raw_year is not None and raw_year != "":
        if not isinstance(raw_year, str):
            raise bad_request("field 'year' must be a YYYY string or empty")
        try:
            years = (cs_compile.validate_year(raw_year.strip()),)
        except ValueError as exc:
            raise bad_request(str(exc)) from exc

    return cs_compile.CompileSettings(
        groups=groups,
        years=years,
        overlay=overlay,
        chapters=raw_chapters,
    )


def handle_load_library(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
) -> dict[str, object]:
    """Load a categorized run folder's clips, years, and flag counts."""
    check_keys(body, frozenset({"categorized_dir"}))
    cat_dir = require_path(body, "categorized_dir")
    try:
        summary = cs_recategorize.load_library_summary(cat_dir)
    except CamsplitError as exc:
        return error_reply(2, str(exc))
    clips = summary["clips"]
    count = len(clips) if isinstance(clips, list) else 0
    return ok_reply(summary, f"Loaded library ({count} clips)\n")


def handle_recategorize(
    body: Mapping[str, object],
    *,
    dry_run: bool,
    check_keys: CheckKeys,
    require_path: RequirePath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
    bad_request: type[ValueError],
) -> dict[str, object]:
    """Preview or apply overrides/shifts to a categorized run folder."""
    check_keys(body, frozenset({"categorized_dir", "overrides", "shifts"}))
    cat_dir = require_path(body, "categorized_dir")
    raw_overrides, shifts = _parse_recategorize_inputs(body, bad_request=bad_request)
    warnings: list[str] = []
    try:
        overrides = cs_recategorize_plan.parse_overrides_mapping(raw_overrides)
        outcome = cs_recategorize.recategorize(
            cat_dir, overrides=overrides, shifts=shifts, dry_run=dry_run
        )
    except CamsplitError as exc:
        return error_reply(2, str(exc))
    warnings.extend(outcome.warnings)
    result: dict[str, object] = {
        "ok": True,
        "dry_run": outcome.dry_run,
        "changed_count": outcome.changed_count,
        "total_count": outcome.total_count,
        "changes": [c.as_dict() for c in outcome.changes],
        "backup_path": (
            str(outcome.backup_path) if outcome.backup_path is not None else None
        ),
    }
    if not dry_run:
        try:
            result["library"] = cs_recategorize.load_library_summary(cat_dir)
        except (CamsplitError, OSError) as exc:
            warnings.append(f"library reload failed: {exc}")
    verb = "Previewed" if dry_run else "Applied"
    return ok_reply(
        result,
        f"{verb} {outcome.changed_count} change(s) of {outcome.total_count} clips\n",
        warnings=warnings or None,
    )


def handle_compile_library(
    body: Mapping[str, object],
    *,
    check_keys: CheckKeys,
    require_path: RequirePath,
    ok_reply: OkReply,
    error_reply: ErrorReply,
    bad_request: type[ValueError],
) -> dict[str, object]:
    """Compile dated clips in a categorized run folder into day/month/year MP4s."""
    check_keys(body, _COMPILE_KEYS)
    cat_dir = require_path(body, "categorized_dir")
    settings = _parse_compile_settings(body, bad_request=bad_request)
    try:
        outcome = cs_compile.compile_categorized(
            cat_dir,
            settings,
            tool_version=csa_stages.TOOL_VERSION,
        )
    except CamsplitError as exc:
        return error_reply(2, str(exc))
    passed = sum(1 for unit in outcome.units if unit.ok)
    failed = len(outcome.units) - passed
    skipped_by_reason: dict[str, int] = {}
    for item in outcome.skipped:
        skipped_by_reason[item.reason] = skipped_by_reason.get(item.reason, 0) + 1
    skipped_undated = skipped_by_reason.get("undated", 0)
    result: dict[str, object] = {
        "ok": failed == 0,
        "out_dir": str(outcome.out_dir),
        "passed": passed,
        "failed": failed,
        "skipped_undated": skipped_undated,
        "skipped_count": len(outcome.skipped),
        "skipped_by_reason": skipped_by_reason,
        "units": [
            {
                "kind": unit.kind,
                "key": unit.key,
                "output": str(unit.output),
                "status": "ok" if unit.ok else "failed",
                "clips": list(unit.clips),
                "error": unit.reason,
            }
            for unit in outcome.units
        ],
    }
    return ok_reply(
        result,
        f"Compiled {passed} unit(s), {failed} failed\n",
        exit_code=0 if failed == 0 else 1,
    )
