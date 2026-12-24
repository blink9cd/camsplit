"""How a dock manifest's action looks as a button: its symbol, and the run-again label.

`dk_actions` reads both keys through here. `symbol` is the SF Symbol on the action's button.
`again_label`, on the `run` action alone, titles a button that runs a finished item again
just as dropping it does; a manifest that gives none has no such button.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from typing import Final

from dk_action_offers import RUN
from dk_manifest_fields import ManifestError, nonempty_string, one_line

#: The longest SF Symbol name an action's `symbol` may give.
MAX_SYMBOL: Final = 64
#: The longest `again_label`: a button's title, never cut off in the window's row.
MAX_AGAIN_LABEL: Final = 40

#: An SF Symbol name: lowercase letters, digits and dots, and no slash, so no path part.
_SYMBOL_PATTERN: Final = re.compile(r"\A[a-z0-9.]+\Z")
#: Its first character: a letter or digit, so `.`, `..` and any hidden name are refused.
_SYMBOL_START: Final = re.compile(r"\A[a-z0-9]")


def parse_symbol(value: object, label: str) -> str | None:
    """*value* as an SF Symbol name: at most MAX_SYMBOL of `[a-z0-9.]`, not led by a dot."""
    if value is None:
        return None
    text = nonempty_string(value, label)
    if len(text) > MAX_SYMBOL:
        raise ManifestError(f"{label} is over {MAX_SYMBOL} characters")
    if _SYMBOL_PATTERN.match(text) is None:
        raise ManifestError(f"{label} may hold only lowercase letters, digits and dots")
    if _SYMBOL_START.match(text) is None:
        raise ManifestError(f"{label} must start with a letter or digit")
    return text


def parse_again_label(value: object, action: str, label: str) -> str | None:
    """*value*, the `again_label` of *action*, as one line; refused on all but `run`."""
    if value is None:
        return None
    if action != RUN:
        raise ManifestError(f"{label} is for the {RUN} action alone")
    text = one_line(value, label)
    if len(text) > MAX_AGAIN_LABEL:
        raise ManifestError(f"{label} is over {MAX_AGAIN_LABEL} characters")
    return text
