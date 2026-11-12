"""Put the shared UTF-8 stdio policy library on sys.path, as a side effect of importing this.

camsplit.py imports this module before it imports `stdio_utf8`, so the entry file stays
short. The library ships at the repository root as stdio_utf8/, one level above this
file's src/ folder, and that folder is the one candidate: never a search up the
ancestors, so a same-named folder above the checkout is never imported. It is appended,
so nothing in it can shadow the standard library.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "stdio_utf8"))
