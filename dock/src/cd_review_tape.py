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
_CLEAN_DEFAULT_KEYS: Final = frozenset(
    {
        "clean_mode",
        "deinterlace",
        "band_lines",
        "chroma_shift",
        "denoise",
        "crf",
        "preset",
    }
)
_CATEGORIZE_DEFAULT_KEYS: Final = frozenset(
    {"language", "transcript", "scene", "link", "min_confidence", "resume"}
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
_CLEAN_DEFAULT_ACTIONS: Final = frozenset({"cut-plan", "clean-clips"})
_CATEGORIZE_DEFAULT_ACTIONS: Final = frozenset({"cut-plan", "categorize-clips"})


def inject_meta(
    page_html: str,
    *,
    token: str,
    run_dir: Path | None,
    tape: Path | None,
    keep_dest: str | None = None,
    library_dir: Path | None = None,
    initial_tab: str | None = None,
    clean_mode: str | None = None,
    keep_retire: bool | None = None,
) -> str:
    """Inject escaped session meta tags before `</head>`."""
    tags = (
        f'<meta name="camsplit-review-token" '
        f'content="{html.escape(token, quote=True)}">\n'
    )
    if run_dir is not None and str(run_dir):
        tags += (
            '<meta name="camsplit-review-run" '
            f'content="{html.escape(str(run_dir), quote=True)}">\n'
        )
    if tape is not None and str(tape):
        tags += (
            '<meta name="camsplit-review-tape" '
            f'content="{html.escape(str(tape), quote=True)}">\n'
        )
    if keep_dest:
        tags += (
            '<meta name="camsplit-review-keep-dest" '
            f'content="{html.escape(keep_dest, quote=True)}">\n'
        )
    if library_dir is not None and str(library_dir):
        tags += (
            '<meta name="camsplit-review-library" '
            f'content="{html.escape(str(library_dir), quote=True)}">\n'
        )
    if initial_tab:
        tags += (
            '<meta name="camsplit-review-tab" '
            f'content="{html.escape(initial_tab, quote=True)}">\n'
        )
    if clean_mode:
        tags += (
            '<meta name="camsplit-review-clean-mode" '
            f'content="{html.escape(clean_mode, quote=True)}">\n'
        )
    if keep_retire is not None:
        retire_val = "true" if keep_retire else "false"
        tags += f'<meta name="camsplit-review-keep-retire" content="{retire_val}">\n'
    return page_html.replace("</head>", tags + "</head>", 1)


def apply_session_defaults(
    action: str,
    body: Mapping[str, object],
    global_defaults: Mapping[str, object] | None,
) -> Mapping[str, object]:
    """Pin server-configured work, model, clean, categorize, and keep defaults onto *body*."""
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
    if action in _CLEAN_DEFAULT_ACTIONS:
        for key in _CLEAN_DEFAULT_KEYS:
            if key not in copied and global_defaults.get(key) is not None:
                copied[key] = global_defaults[key]
                changed = True
    if action in _CATEGORIZE_DEFAULT_ACTIONS:
        for key in _CATEGORIZE_DEFAULT_KEYS:
            if key not in copied and global_defaults.get(key) is not None:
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
        session_tape[:] = [valid]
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


def _run_sort_key(path: Path) -> tuple[int, str]:
    """Sort key parsing `run-<N>` numerically so `run-10` ranks above `run-9`."""
    name = path.name
    if name.startswith("run-"):
        suffix = name.removeprefix("run-")
        if suffix.isascii() and suffix.isdigit():
            return (int(suffix), name)
    return (-1, name)


def list_categorized_dirs(work_dir: Path | None) -> list[str]:
    """Return sorted categorized run folders strictly inside *work_dir* (newest first)."""
    if work_dir is None or "\x00" in str(work_dir) or not work_dir.is_dir():
        return []
    real_work = Path(os.path.realpath(work_dir))
    cat_root = real_work / "categorized"
    if not cat_root.is_dir() or cat_root.is_symlink():
        return []
    try:
        entries = list(cat_root.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    for entry in sorted(entries, key=_run_sort_key, reverse=True):
        if entry.is_symlink() or not entry.is_dir():
            continue
        real_entry = Path(os.path.realpath(entry))
        if (
            real_entry.is_relative_to(real_work)
            and (real_entry / "categorize.json").is_file()
        ):
            found.append(real_entry)
    return [str(p) for p in found]


def _build_folder_script(default_dir: Path | None) -> str | None:
    """Build the AppleScript folder-picker snippet, rejecting CR/LF/NUL in *default_dir*."""
    if default_dir is not None:
        raw_default = str(default_dir)
        if any(ch in raw_default for ch in ("\r", "\n", "\x00")):
            return None
        if default_dir.is_dir():
            escaped = raw_default.replace("\\", "\\\\").replace('"', '\\"')
            return (
                "POSIX path of (choose folder with prompt "
                f'"Choose categorized run folder" default location (POSIX file "{escaped}"))'
            )
    return 'POSIX path of (choose folder with prompt "Choose categorized run folder")'


def pick_folder_native(
    default_dir: Path | None = None,
) -> Path | None:  # pragma: no cover - live macOS dialog seam
    """Open a native macOS folder picker via osascript; return chosen Path or None."""
    if sys.platform != "darwin":
        return None
    script = _build_folder_script(default_dir)
    if script is None:
        return None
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


def handle_choose_folder(
    msg_id: object,
    work_dir: Path | None,
    folder_picker: Callable[[Path | None], Path | None],
) -> tuple[int, dict[str, object]]:
    """Run *folder_picker* and validate the chosen folder stays strictly inside *work_dir*."""
    if work_dir is None:
        return 403, {
            "id": msg_id,
            "ok": False,
            "error": {"kind": "native", "detail": "work folder is not configured"},
        }
    default_loc = (
        work_dir / "categorized" if (work_dir / "categorized").is_dir() else work_dir
    )
    picked = folder_picker(default_loc)
    if picked is None:
        return 200, {
            "id": msg_id,
            "ok": True,
            "reply": {
                "schema": 1,
                "exit": 1,
                "report": "no folder chosen\n",
                "warnings": [],
                "result": {"ok": False},
            },
        }
    if "\x00" in str(picked) or picked.is_symlink():
        valid: Path | None = None
    else:
        real_work = Path(os.path.realpath(work_dir))
        real_picked = Path(os.path.realpath(picked))
        valid = (
            real_picked
            if real_picked != real_work
            and real_picked.is_relative_to(real_work)
            and real_picked.is_dir()
            else None
        )
    if valid is None:
        return 200, {
            "id": msg_id,
            "ok": True,
            "reply": {
                "schema": 1,
                "exit": 2,
                "report": "selected folder must be inside the work folder\n",
                "warnings": [],
                "result": {"ok": False},
            },
        }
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
