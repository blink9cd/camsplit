"""The field validators plan.json loading is built from; each failure names its field.

The validators are cs_json_check's, in plan.json's words (`plan field clips[2].end`), so a
hand-edited plan that is wrong says exactly where; the plan's own stamp and duration checks
are here beside them. Nothing here knows the Plan records themselves; `cs_plan` assembles
them from these checked values.
"""

from __future__ import annotations

from datetime import date, datetime

# Doc is re-exported: cs_plan names the document type through this module.
from cs_json_check import Doc as Doc
from cs_json_check import JsonCheck

# A clip's first date stamp, as written to plan.json: ISO date and time, to the second.
STAMP_FORMAT = "%Y-%m-%dT%H:%M:%S"
# A clip whose stamp shows only a date has its day alone: an ISO date.
DAY_FORMAT = "%Y-%m-%d"
#: The validators plan.json is read with: every message names a `plan field`.
PLAN = JsonCheck(document="plan", allows="plan.json", field="plan field ")
# The shared validators under the names cs_plan reads them by.
get, check_keys, as_obj, as_list = PLAN.get, PLAN.check_keys, PLAN.as_obj, PLAN.as_list
as_str, as_int, as_time = PLAN.as_str, PLAN.as_int, PLAN.as_time
as_slug, as_sha256, as_box = PLAN.as_slug, PLAN.as_sha256, PLAN.as_box


def load_json_object(text: str) -> Doc:
    """Parse `text` as one JSON object, refusing duplicate keys, NaN, Infinity, and deep nesting."""
    return PLAN.load_object(text, "plan")


def within_tape(value: float, duration: float, name: str) -> float:
    """`value`, or InputError naming `name` when it lies past the tape's `duration`."""
    if value > duration:
        raise PLAN.fail(name, f"is past the tape's duration ({duration} s)")
    return value


def format_stamp(stamp: date) -> str:
    """A first stamp as plan.json writes it: a full stamp to the second, a day alone as a date."""
    if isinstance(stamp, datetime):
        return stamp.strftime(STAMP_FORMAT)
    return stamp.strftime(DAY_FORMAT)


def as_stamp(value: object, name: str) -> str | None:
    """A first stamp: null, or ISO text `YYYY-MM-DDTHH:MM:SS` or `YYYY-MM-DD` naming a real one."""
    if value is None:
        return None
    text = as_str(value, name)
    form = STAMP_FORMAT if "T" in text else DAY_FORMAT
    try:
        datetime.strptime(text, form)
    except ValueError as exc:
        raise PLAN.fail(
            name, "must be YYYY-MM-DDTHH:MM:SS, YYYY-MM-DD, or null"
        ) from exc
    return text
