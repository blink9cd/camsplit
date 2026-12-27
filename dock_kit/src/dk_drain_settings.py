"""The settings one drained job runs with: its `{settings}` parts and its record's base.

Before each job the drainer asks `job_settings`, which reads ``tool-settings.json``
afresh, so a value changed while the queue drains applies to the next job. A value that
fails its declaration (or a values file that is not one) gives the reason the drainer
refuses that job with, before its command starts: ``setting "<label>": <why>`` or
``settings file: <why>``. A manifest that declares no settings reads no file at all.

When the action's record rule names ``under_setting``, the record path its run prints is
relative to that `folder` setting's value, not to the item; the job then carries the
folder's real path (symlinks resolved), which the history and the status document keep
beside the record path as ``record_base``. Containment of the record file inside that
folder is checked where the file is opened, not here.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path``. Reads only ``tool-settings.json`` in the state folder it is
handed, and asks whether a folder setting's path is a folder (`os.path.isdir`,
injectable), resolving the record's folder with `os.path.realpath`.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dk_settings_values import (
    SettingsFileError,
    check_value,
    check_values,
    read_values,
    settings_argv,
)

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from pathlib import Path

    from dk_manifest import Manifest


@dataclass(frozen=True)
class JobSettings:
    """What one job runs with, once its stored settings passed their checks."""

    #: The parts `{settings}` stands for, in declaration order.
    argv: tuple[str, ...]
    #: The real path of the folder the action's record is read under, else None.
    record_base: str | None


#: What a manifest without settings runs every job with.
NO_SETTINGS = JobSettings((), None)


def job_settings(
    manifest: Manifest,
    action: str,
    state: Path,
    is_folder: Callable[[str], bool] = os.path.isdir,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> JobSettings | str:
    """The settings *action*'s next job runs with, or the reason it may not run.

    Reads *state*'s values file fresh. The reason is ``setting "<label>": <why>`` for
    the first declared setting whose value fails, or ``settings file: <why>`` for a file
    that cannot be read as one. Global actions declaring ``requires_setting: false`` run
    even when the settings file is corrupt or a setting fails validation, passing only
    the individual settings that validate.
    """
    if not manifest.settings:
        return NO_SETTINGS
    spec_action = manifest.actions.get(action)
    exempt = spec_action is not None and not spec_action.requires_setting
    try:
        values = read_values(state)
    except SettingsFileError as error:
        if exempt:
            return NO_SETTINGS
        return f"settings file: {error}"
    if exempt:
        values = {
            spec.key: values[spec.key]
            for spec in manifest.settings
            if spec.key in values
            and check_value(spec, values.get(spec.key), is_folder, is_file) is None
        }
    else:
        reason = check_values(manifest.settings, values, is_folder, is_file)
        if reason is not None:
            return reason
    argv = tuple(settings_argv(manifest.settings, values))
    rule = manifest.record_for(action)
    key = None if rule is None else rule.under_setting
    folder = None if key is None else values.get(key)
    # Checked above (or filtered when exempt): folder is an existing absolute path.
    base = os.path.realpath(folder) if isinstance(folder, str) else None
    return JobSettings(argv, base)
