"""Loopback Review native tape picker and path validation helpers."""

from __future__ import annotations

import html
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

_PROJECT: Final = Path(__file__).resolve().parents[2]
#: Timeout for the native macOS tape file-picker dialog (seconds).
PICK_TIMEOUT_SECONDS: Final = 120
_MODEL_KEYS: Final = frozenset(
    {"whisper_model", "vad_model", "ollama_models", "caption_model"}
)
_WORK_PINNED_ACTIONS: Final = frozenset(
    {
        "cut-plan",
        "clean-clips",
        "categorize-clips",
        "replan-run",
        "compare-clip",
        "keep-outputs",
    }
)
_MODEL_DEFAULT_ACTIONS: Final = frozenset({"cut-plan", "categorize-clips"})


def inject_meta(
    page_html: str,
    *,
    token: str,
    run_dir: Path,
    tape: Path,
    keep_dest: str | None = None,
) -> str:
    """Inject escaped token, run_dir, tape, and optional keep_dest meta tags before `</head>`."""
    tags = (
        f'<meta name="camsplit-review-token" content="{html.escape(token, quote=True)}">\n'
        f'<meta name="camsplit-review-run" content="{html.escape(str(run_dir), quote=True)}">\n'
        f'<meta name="camsplit-review-tape" content="{html.escape(str(tape), quote=True)}">\n'
    )
    if keep_dest:
        tags += (
            '<meta name="camsplit-review-keep-dest" '
            f'content="{html.escape(keep_dest, quote=True)}">\n'
        )
    return page_html.replace("</head>", tags + "</head>", 1)


def apply_session_defaults(
    action: str,
    body: Mapping[str, object],
    global_defaults: Mapping[str, object] | None,
) -> Mapping[str, object]:
    """Pin server-configured work, model, and keep defaults onto *body* for *action*."""
    if not global_defaults:
        return body
    copied = dict(body)
    changed = False
    if action in _WORK_PINNED_ACTIONS and global_defaults.get("work") is not None:
        copied["work"] = global_defaults["work"]
        changed = True
    if action in _MODEL_DEFAULT_ACTIONS:
        for key in _MODEL_KEYS:
            if global_defaults.get(key) is not None:
                copied[key] = global_defaults[key]
                changed = True
    if action == "keep-outputs":
        if global_defaults.get("keep_dest") is not None:
            copied["dest"] = global_defaults["keep_dest"]
            changed = True
        if isinstance(global_defaults.get("keep_retire"), bool):
            copied["retire"] = global_defaults["keep_retire"]
            changed = True
    return copied if changed else body


def pick_tape_native() -> Path | None:  # pragma: no cover - live macOS dialog seam
    """Open a native macOS file picker via osascript; return chosen Path or None."""
    if sys.platform != "darwin":
        return None
    script = 'POSIX path of (choose file with prompt "Choose the source tape file")'
    try:
        if str(_PROJECT / "src") not in sys.path:
            sys.path.insert(0, str(_PROJECT / "src"))
        import cs_proc  # noqa: F401 - puts bounded_run on sys.path
        import bounded_run

        done = bounded_run.run_bounded(
            ["/usr/bin/osascript", "-e", script],
            timeout=PICK_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = done.stdout.strip()
    if done.returncode != 0 or not raw:
        return None
    return Path(raw)


def validate_picked_tape(picked: Path) -> Path | None:
    """Resolve *picked* if it is a regular non-symlink file with a supported video suffix."""
    if (
        str(_PROJECT / "src") not in sys.path
    ):  # pragma: no cover - standalone import bootstrap
        sys.path.insert(0, str(_PROJECT / "src"))
    import cs_evaluate

    if "\x00" in str(picked) or picked.is_symlink():
        return None
    if picked.suffix.lower() not in cs_evaluate.VIDEO_SUFFIXES:
        return None
    resolved = Path(os.path.realpath(picked))
    return resolved if resolved.is_file() else None


def handle_choose_tape(
    msg_id: object,
    session_tape: list[Path] | None,
    tape_picker: Callable[[], Path | None],
) -> tuple[int, dict[str, object]]:
    """Run *tape_picker*, validate the selection, update *session_tape*, and wrap the reply."""
    picked = tape_picker()
    if picked is None:
        return 200, {
            "id": msg_id,
            "ok": True,
            "reply": {
                "schema": 1,
                "exit": 1,
                "report": "no tape chosen\n",
                "warnings": [],
                "result": {"ok": False},
            },
        }
    valid = validate_picked_tape(picked)
    if valid is None:
        return 200, {
            "id": msg_id,
            "ok": True,
            "reply": {
                "schema": 1,
                "exit": 2,
                "report": "selected file is not a supported tape\n",
                "warnings": [],
                "result": {"ok": False},
            },
        }
    if session_tape is not None:
        session_tape[0] = valid
    return 200, {
        "id": msg_id,
        "ok": True,
        "reply": {
            "schema": 1,
            "exit": 0,
            "report": "",
            "warnings": [],
            "result": {"path": str(valid)},
        },
    }
