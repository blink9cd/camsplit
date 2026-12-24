"""`switch_agent`, `switch_own` and `report_unbuilt`: the switches a tray's app runs.

The app runs these through its command line and shows the first stdout line, so each
prints exactly one outcome line there: `<tool>: switched on|off <label>` and exit 0, or
`<tool>: could not switch on|off: <reason>` and exit 2 (the reason also goes to stderr as
an `ERROR:` line). `tool` is the app's command name, passed by the app. A switch writes
launchd's own disable or enable override and reads launchd back (`launchd_agent`).

`switch_agent` is another agent's: off disables and unloads it, on enables it and loads
its installed plist. It switches only labels in the app's label family, `prefix` (one or
more name parts and a trailing dot, so an empty or partial prefix cannot widen it to
every agent): it refuses every label outside the family the app passes, so a narrow family
such as `local.example.` keeps it off system, vendor, and other projects' agents, while
`local.` alone is every local agent. It refuses the app's own label too
(switching it off with a bootout would end the app running the command; the own switch is
`switch_own`), and a label with no plist in the LaunchAgents folder.
`switch_own` is the app's own agent: off keeps the agent loaded (the app runs this on
itself, and a bootout would end it before the switch was confirmed), and on starts a
loaded but stopped app (`mk_agent.switch_on`).

Entry point assumptions: imported by an app's command line after the kit's `src/` and its
shared libraries are on `sys.path` (`menubar_kit`, or the app's own library lookup).
"""

from __future__ import annotations

import sys
from typing import Final, TextIO

import launchd_agent
import mk_agent
import mk_layout
from app_host import Host

#: The exit code of a switch that could not be made.
EXIT_CANNOT: Final = 2
#: What ends every label family's prefix.
_FAMILY_END: Final = "."


def _word(on: bool) -> str:
    """`on` or `off`."""
    return "on" if on else "off"


def report_failure(
    out: TextIO, err: TextIO, *, tool: str, on: bool, error: BaseException
) -> int:
    """Print the could-not line on `out` and the ERROR line on `err`; return the exit."""
    print(f"{tool}: could not switch {_word(on)}: {error}", file=out)
    print(f"ERROR: {error}", file=err)
    return EXIT_CANNOT


def _check_family(prefix: str) -> None:
    """Refuse a prefix that is not a label family: name parts, then a trailing dot."""
    if not prefix.endswith(_FAMILY_END) or not prefix.strip(_FAMILY_END):
        raise ValueError(
            f"switch prefix {prefix!r} is not a label family ending in '.'"
        )


def _check_label(layout: mk_layout.Layout, host: Host, label: str, prefix: str) -> None:
    """Refuse a label outside the `prefix` family, the app's own, or one not installed."""
    _check_family(prefix)
    if label == layout.launchd_label:
        raise ValueError(
            f"{label} is the app's own agent; use --mode disable or --mode enable"
        )
    if not label.startswith(prefix):
        raise ValueError(f"{label} is not a {prefix}* agent")
    if not (layout.paths(host.home).launch_agents_dir / f"{label}.plist").is_file():
        raise ValueError(f"{label} has no plist in the LaunchAgents folder")


def switch_agent(
    host: Host,
    layout: mk_layout.Layout,
    label: str,
    *,
    tool: str,
    prefix: str,
    on: bool,
) -> int:
    """Switch `label` on or off and print the outcome line; 0 switched, 2 could not."""
    try:
        _check_label(layout, host, label, prefix)
        plist = layout.paths(host.home).launch_agents_dir / f"{label}.plist"
        if on:
            launchd_agent.enable_agent(host.launchctl, label=label, plist_path=plist)
        else:
            launchd_agent.disable_agent(host.launchctl, label=label, unload=True)
    # A label launchd_agent refuses is a ValueError; a plist it cannot check, an OSError.
    except (ValueError, launchd_agent.LaunchdError, OSError) as error:
        return report_failure(host.out, host.err, tool=tool, on=on, error=error)
    print(f"{tool}: switched {_word(on)} {label}", file=host.out)
    return 0


def switch_own(host: Host, layout: mk_layout.Layout, *, tool: str, on: bool) -> int:
    """Switch the app's own agent on or off; 0 switched, 2 could not."""
    label = layout.launchd_label
    try:
        if on:
            mk_agent.switch_on(host, label, layout.paths(host.home).launch_agent_plist)
        else:
            launchd_agent.disable_agent(host.launchctl, label=label, unload=False)
    except (ValueError, launchd_agent.LaunchdError, OSError) as error:
        return report_failure(host.out, host.err, tool=tool, on=on, error=error)
    print(f"{tool}: switched {_word(on)}", file=host.out)
    return 0


def report_unbuilt(*, tool: str, on: bool, error: BaseException) -> int:
    """The could-not outcome when no host could be built: this process's own streams."""
    return report_failure(sys.stdout, sys.stderr, tool=tool, on=on, error=error)
