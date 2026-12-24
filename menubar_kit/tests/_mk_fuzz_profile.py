"""The one deterministic Hypothesis profile every ``@given`` suite here runs under.

Importing this module registers and loads the ``deterministic`` profile. A suite holding a
property imports it, before its first ``@given``, for its side effect alone, so the suite
still imports and runs alone and never relies on another having loaded the profile first:
a ``@given`` property snapshots its settings when it is decorated, and the order a runner
imports two suites in is not a contract.

It is a profile, never an ``@settings`` decorator, because a fuzzing campaign
re-applies its own settings object to each property and Hypothesis refuses a second one on
a function already carrying one. ``derandomize`` fixes the example sequence so a test run
is reproducible; ``deadline=None`` and the ``too_slow`` suppression keep a loaded
machine's timing from failing a property that holds.
"""

from __future__ import annotations

from hypothesis import HealthCheck, settings

#: The deterministic profile's name.
PROFILE = "deterministic"

settings.register_profile(
    PROFILE,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(PROFILE)
