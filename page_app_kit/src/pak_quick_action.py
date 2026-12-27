"""Finder Quick Action workflow and CFBundleDocumentTypes for file-document page apps.

A Finder Quick Action is an Automator ``.workflow`` bundle in ``~/Library/Services``.
``Contents/Info.plist`` registers the Finder service (menu title, Uniform Type Identifiers,
and ``MARKER_KEY`` ownership marker) and ``Contents/document.wflow`` runs a single shell
step invoking ``open -b <bundle_id> -- "$@" || true`` so selected files open in the
installed Dock app without Automator modal alerts.

Entry point assumptions: imported with this folder and ``atomic_write`` on ``sys.path``.
Reads no environment and touches only the services directory or home folder handed to it.
"""

from __future__ import annotations

import os
import plistlib
import secrets
import shlex
import shutil
import stat
import uuid
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final
from xml.parsers.expat import ExpatError

import atomic_write
from pak_manifest import Manifest, QuickActionSpec

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from app_host import Host

__all__ = [
    "DOCUMENT",
    "INFO_PLIST",
    "MARKER_KEY",
    "QuickActionError",
    "build_document_types_plist",
    "build_workflow",
    "carries_marker",
    "install_quick_action",
    "is_kit_bundle",
    "run_install_quick_action",
    "run_uninstall_quick_action",
    "script_line",
    "uninstall_quick_action",
    "workflow_path",
]

#: Info.plist ownership marker required before replacing or removing a workflow bundle.
MARKER_KEY: Final = "PageAppKitGenerated"
#: Maximum Info.plist bytes read when checking ownership; anything larger is foreign.
MAX_INFO_PLIST_BYTES: Final = 64 * 1024
#: Bundle-relative paths of the two workflow files.
INFO_PLIST: Final = "Contents/Info.plist"
DOCUMENT: Final = "Contents/document.wflow"
#: System template icon name so Finder lists the workflow under Quick Actions.
ICON_NAME: Final = "NSActionTemplate"
BACKGROUND_COLOR_NAME: Final = "background"
SHELL: Final = "/bin/zsh"
INPUT_AS_ARGUMENTS: Final = 1
_FINDER_ID: Final = "com.apple.finder"
_UUID_NAMESPACE: Final = uuid.UUID("3a91c2b8-7e4f-4d19-b502-8d6c4e1a9f27")
_SHELL_ACTION_PATH: Final = "/System/Library/Automator/Run Shell Script.action"
_SHELL_ACTION_VERSION: Final = "2.0.3"
_AUTOMATOR_VERSION: Final = "2.10"
_AUTOMATOR_BUILD: Final = "509"
_STRING_LIST: Final = MappingProxyType(
    {"Container": "List", "Types": ("com.apple.cocoa.string",)}
)
_EXIT_DONE: Final = 0
_EXIT_REFUSED: Final = 2


class QuickActionError(Exception):
    """A Quick Action workflow the kit will not build, install over, or remove."""


def build_document_types_plist(manifest: Manifest) -> dict[str, object]:
    """``CFBundleDocumentTypes`` extra Info.plist entries for ``file`` manifests."""
    if manifest.document_kind != "file" or not manifest.accept_extensions:
        return {}
    entry: dict[str, object] = {
        "CFBundleTypeName": f"{manifest.display_name} Document",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": [
            ext.lstrip(".") for ext in manifest.accept_extensions
        ],
    }
    if manifest.quick_action is not None:
        entry["LSItemContentTypes"] = list(manifest.quick_action.utis)
    return {"CFBundleDocumentTypes": [entry]}


def _require_spec(manifest: Manifest) -> QuickActionSpec:
    """Return *manifest*'s QuickActionSpec or raise QuickActionError when absent."""
    if manifest.quick_action is None:
        raise QuickActionError(
            f"manifest {manifest.name!r} does not declare quick_action"
        )
    return manifest.quick_action


def _resolve_services_dir(services_dir: Path | None, home: Path | None) -> Path:
    """Resolve the target Services folder from *services_dir* or *home*."""
    if services_dir is not None:
        return services_dir
    base = (
        home if home is not None else Path.home()
    )  # pragma: no cover - real home default
    return base / "Library" / "Services"


def workflow_path(manifest: Manifest, services_dir: Path) -> Path:
    """Where *manifest*'s Quick Action bundle lives inside *services_dir*."""
    spec = _require_spec(manifest)
    return services_dir / f"{spec.title}.workflow"


def script_line(bundle_id: str) -> str:
    """The Run Shell Script line opening selected Finder files in *bundle_id*."""
    return f'open -b {shlex.quote(bundle_id)} -- "$@" || true'


def build_workflow(manifest: Manifest) -> dict[str, bytes]:
    """The workflow bundle's files, keyed by bundle-relative path."""
    spec = _require_spec(manifest)
    line = script_line(manifest.bundle_id)
    return {
        INFO_PLIST: plistlib.dumps(_info_plist(spec)),
        DOCUMENT: plistlib.dumps(_document(spec.title, line)),
    }


def _info_plist(spec: QuickActionSpec) -> dict[str, object]:
    """Info.plist registering one Finder Quick Action service with ownership marker."""
    service = {
        "NSBackgroundColorName": BACKGROUND_COLOR_NAME,
        "NSIconName": ICON_NAME,
        "NSMenuItem": {"default": spec.title},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": _FINDER_ID},
        "NSSendFileTypes": list(spec.utis),
    }
    return {
        "CFBundleDevelopmentRegion": "en_US",
        "CFBundleName": spec.title,
        "CFBundleShortVersionString": "1.0",
        "NSServices": [service],
        MARKER_KEY: True,
    }


def _document(title: str, line: str) -> dict[str, object]:
    """document.wflow holding one Run Shell Script action for Finder."""
    return {
        "AMApplicationBuild": _AUTOMATOR_BUILD,
        "AMApplicationVersion": _AUTOMATOR_VERSION,
        "AMDocumentVersion": "2",
        "actions": [{"action": _shell_action(title, line), "isViewVisible": True}],
        "connectors": {},
        "workflowMetaData": {
            "serviceApplicationBundleID": _FINDER_ID,
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": 0,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }


def _shell_action(title: str, line: str) -> dict[str, object]:
    """The Run Shell Script action passing selected items as arguments."""
    parameters: dict[str, object] = {
        "COMMAND_STRING": line,
        "CheckedForUserDefaultShell": True,
        "inputMethod": INPUT_AS_ARGUMENTS,
        "shell": SHELL,
        "source": "",
    }
    return {
        "AMAccepts": {**_STRING_LIST, "Optional": True},
        "AMActionVersion": _SHELL_ACTION_VERSION,
        "AMApplication": ["Automator"],
        "AMParameterProperties": {name: {} for name in parameters},
        "AMProvides": dict(_STRING_LIST),
        "ActionBundlePath": _SHELL_ACTION_PATH,
        "ActionName": "Run Shell Script",
        "ActionParameters": parameters,
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": _SHELL_ACTION_VERSION,
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": _uuid(title, "input"),
        "OutputUUID": _uuid(title, "output"),
        "UUID": _uuid(title, "action"),
        "arguments": _arguments(parameters),
        "isViewVisible": True,
    }


def _uuid(title: str, role: str) -> str:
    """Deterministic upper-case UUID for *title* and *role*."""
    return str(uuid.uuid5(_UUID_NAMESPACE, f"{title}\0{role}")).upper()


def _arguments(parameters: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Automator parameter table matching *parameters*."""
    return {
        str(index): {
            "default value": value,
            "name": name,
            "required": "0",
            "type": "0",
            "uuid": str(index),
        }
        for index, (name, value) in enumerate(parameters.items())
    }


# fuzz-target
def carries_marker(info_plist: bytes) -> bool:
    """Whether *info_plist* is a dictionary plist carrying the kit's ownership marker."""
    try:
        document = plistlib.loads(info_plist)
    except (ValueError, ExpatError, RecursionError):
        return False
    return isinstance(document, dict) and document.get(MARKER_KEY) is True


def is_kit_bundle(path: Path) -> bool:
    """Whether *path* is a real folder (not a link) whose Info.plist carries the marker."""
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            return False
        read = atomic_write.read_bytes_nofollow(
            path / INFO_PLIST, max_bytes=MAX_INFO_PLIST_BYTES
        )
    except OSError:
        return False
    return carries_marker(read.data)


def install_quick_action(
    manifest: Manifest,
    *,
    services_dir: Path | None = None,
    home: Path | None = None,
) -> Path:
    """Atomically install *manifest*'s Finder Quick Action and return the workflow path."""
    files = build_workflow(manifest)
    target = workflow_path(manifest, _resolve_services_dir(services_dir, home))
    if os.path.lexists(target) and not is_kit_bundle(target):
        raise QuickActionError(
            f"{target.name} is in the way and was not made by the kit"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = _stage_bundle(target, files)
    retired = _swap_in(staging, target)
    if retired is not None:
        shutil.rmtree(retired)
    return target


def _stage_bundle(target: Path, files: Mapping[str, bytes]) -> Path:
    """Write *files* into a hidden ``.partial`` sibling of *target*."""
    staging = target.parent / f".{target.name}.{secrets.token_hex(4)}.partial"
    staging.mkdir()
    try:
        for relative, data in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write.replace_bytes(path, data)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return staging


def _swap_in(staging: Path, target: Path) -> Path | None:
    """Swap *staging* into *target*, restoring any prior kit bundle on error."""
    try:
        retired = _set_aside(target)
        try:
            os.rename(staging, target)
        except BaseException:
            if retired is not None:
                os.rename(retired, target)
            raise
    except BaseException:
        shutil.rmtree(staging)
        raise
    return retired


def _set_aside(target: Path) -> Path | None:
    """Move an existing kit bundle at *target* aside, re-verifying its ownership marker."""
    if not os.path.lexists(target):
        return None
    retired = target.parent / f".{target.name}.{secrets.token_hex(4)}.retired"
    os.rename(target, retired)
    if not is_kit_bundle(retired):
        os.rename(retired, target)
        raise QuickActionError(
            f"{target.name} changed before the swap and was not made by the kit"
        )
    return retired


def uninstall_quick_action(
    manifest: Manifest,
    *,
    services_dir: Path | None = None,
    home: Path | None = None,
) -> bool:
    """Remove *manifest*'s Finder Quick Action if owned by the kit; False when absent."""
    target = workflow_path(manifest, _resolve_services_dir(services_dir, home))
    if not os.path.lexists(target):
        return False
    if not is_kit_bundle(target):
        raise QuickActionError(f"{target.name} was not made by the kit; left in place")
    shutil.rmtree(target)
    return True


def run_install_quick_action(manifest: Manifest, host: Host) -> int:
    """``--mode install-quick-action``: install the Quick Action under *host*'s home."""
    try:
        workflow = install_quick_action(manifest, home=host.home)
    except QuickActionError as error:
        print(f"could not install quick action: {error}", file=host.err)
        return _EXIT_REFUSED
    print(f"installed quick action {workflow}", file=host.out)
    return _EXIT_DONE


def run_uninstall_quick_action(manifest: Manifest, host: Host) -> int:
    """``--mode uninstall-quick-action``: remove the Quick Action from *host*'s home."""
    try:
        removed = uninstall_quick_action(manifest, home=host.home)
    except QuickActionError as error:
        print(f"could not remove quick action: {error}", file=host.err)
        return _EXIT_REFUSED
    if removed:
        print(f"removed quick action {manifest.name}", file=host.out)
    else:
        print("no quick action installed", file=host.out)
    return _EXIT_DONE
