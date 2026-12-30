"""The Finder Quick Action: a workflow bundle built from a manifest, installed and removed.

A Quick Action is an Automator workflow bundle in the home's ``Library/Services`` folder.
Two files in it matter: ``Contents/Info.plist`` registers the service (its menu title,
the Finder as its only context, the file types it is offered for), and
``Contents/document.wflow`` holds the workflow, here one Run Shell Script action that
receives the selected items as arguments and hands them to the client's entry:

    PATH=<install PATH, quoted> <entry argv, quoted> --mode enqueue-and-drain --via-app --items "$@" || true

The line always exits 0, because Automator raises its own modal alert for a step that
exits non-zero; the drop's notifications already say what went wrong. The service entry
names an icon, which is what lists it in Finder's Quick Actions submenu rather than under
Services alone; macOS starts such an action switched off, so install tells the person
how to switch it on (`enable_hint`). The icon is the system's ``NSActionTemplate``
unless the caller hands in a drawn menu image: then the bundle carries it as
``CUSTOM_IMAGE_FILE`` and the entry names ``CUSTOM_IMAGE_NAME``, Automator's own name
for a custom image with ``Template`` added, which makes macOS tint it for the menu.

The entry argv (the interpreter and the client's entry file) is baked in at install, as
the launchd installers bake theirs, so a copy installed elsewhere bakes its own paths.
So is the installing shell's ``PATH``, handed in by the caller, because Finder runs the
step with a minimal one; no other variable is ever baked, so no credential a shell
exports reaches the bundle.
The kit marks every bundle it writes with ``MARKER_KEY`` in Info.plist, and replaces or
removes only a bundle carrying it.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path`` (the caller puts it there; this module never locates it). It
reads no environment and touches only the home folder it is handed.
"""

from __future__ import annotations

import os
import plistlib
import secrets
import shlex
import shutil
import stat
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final
from xml.parsers.expat import ExpatError

import atomic_write
from dk_manifest import Accepts, Manifest

#: The Info.plist key the kit sets on every bundle it writes, and requires before it
#: replaces or removes one. It names no tool, so one kit serves them all.
MARKER_KEY: Final = "DockKitGenerated"
#: The largest Info.plist read when looking for the marker; a bigger one is not ours.
MAX_INFO_PLIST_BYTES: Final = 64 * 1024
#: The bundle's two files, relative to the bundle.
INFO_PLIST: Final = "Contents/Info.plist"
DOCUMENT: Final = "Contents/document.wflow"
#: The send type offered for folders.
FOLDER_UTI: Final = "public.folder"
#: The send type for an extension the table below does not know: any file at all.
FALLBACK_UTI: Final = "public.data"
#: Uniform type identifiers for the extensions the kit's clients accept today. Explicit
#: rather than asked of the system, which needs a framework the standard library lacks.
EXTENSION_UTIS: Final = MappingProxyType(
    {
        ".mp3": "public.mp3",
        ".m4a": "com.apple.m4a-audio",
        ".flac": "org.xiph.flac",
        ".ogg": "org.xiph.ogg",
        ".opus": "org.xiph.opus",
        ".wav": "com.microsoft.waveform-audio",
        ".aif": "public.aiff-audio",
        ".aiff": "public.aiff-audio",
    }
)
#: What follows the entry argv in the script line: the client's enqueue mode, asking it
#: to open the installed app on the run it queues.
ENQUEUE_ARGS: Final = ("--mode", "enqueue-and-drain", "--via-app", "--items")
#: What ends the script line, so the step always exits 0 and Automator shows no alert.
ALWAYS_SUCCEED: Final = " || true"
#: The service entry's icon: naming one lists the action under Finder's Quick Actions.
ICON_NAME: Final = "NSActionTemplate"
#: A drawn menu image's name: the one Automator gives a Quick Action's custom image,
#: ending in ``Template`` so macOS draws it as a template image, tinted for the menu.
CUSTOM_IMAGE_NAME: Final = "workflowCustomImageTemplate"
#: Where the drawn menu image sits in the bundle, relative to it.
CUSTOM_IMAGE_FILE: Final = f"Contents/Resources/{CUSTOM_IMAGE_NAME}.png"
#: The menu image's side in pixels: Automator's custom image size (36 at 144 dpi).
MENU_IMAGE_PX: Final = 36
#: The service entry's background color name, as Automator writes it for a Quick Action.
BACKGROUND_COLOR_NAME: Final = "background"
#: The shell the action runs its script with.
SHELL: Final = "/bin/zsh"
#: Run Shell Script's ``inputMethod`` for "Pass input: as arguments" (0 is "to stdin").
INPUT_AS_ARGUMENTS: Final = 1
_FINDER_ID: Final = "com.apple.finder"
#: Namespace for the bundle's UUIDs, so one manifest always builds the same bytes.
_UUID_NAMESPACE: Final = uuid.UUID("8f3c6a52-1d7e-4b0a-9c55-6e2f4a1b7d90")
#: The Run Shell Script action as this macOS ships it (its own Info.plist).
_SHELL_ACTION_PATH: Final = "/System/Library/Automator/Run Shell Script.action"
_SHELL_ACTION_VERSION: Final = "2.0.3"
_STRING_LIST: Final = MappingProxyType(
    {"Container": "List", "Types": ("com.apple.cocoa.string",)}
)
#: The Automator that wrote the reference documents this one is shaped after.
_AUTOMATOR_VERSION: Final = "2.10"
_AUTOMATOR_BUILD: Final = "509"


class QuickActionError(Exception):
    """A Quick Action the kit will not build, install over or remove."""


def workflow_path(manifest: Manifest, home: Path) -> Path:
    """Where *manifest*'s Quick Action bundle lives under *home*."""
    title = manifest.action_title
    if "/" in title or any(ord(char) < 0x20 or ord(char) == 0x7F for char in title):
        raise QuickActionError(
            f"the action title must hold no slash or control character: {title!r}"
        )
    return home / "Library" / "Services" / f"{title}.workflow"


def send_file_types(accepts: Accepts) -> list[str]:
    """The service's send types: folders, then each extension's type, without repeats."""
    types = [FOLDER_UTI] if accepts.folders else []
    for extension in accepts.extensions:
        uti = EXTENSION_UTIS.get(extension, FALLBACK_UTI)
        if uti not in types:
            types.append(uti)
    return types


def script_line(entry_argv: Sequence[str], *, path_env: str | None = None) -> str:
    """The action's script: the quoted entry, its enqueue mode, every item, ``|| true``.

    A non-empty *path_env* is set as the entry's ``PATH``, quoted, ahead of the entry;
    an empty or missing one sets nothing, leaving Finder's own. The line exits 0 whatever
    the entry exits, so Automator never raises its own alert over the notifications.
    """
    if not entry_argv:
        raise QuickActionError("the entry argv is empty")
    prefix = f"PATH={shlex.quote(path_env)} " if path_env else ""
    items = " " + " ".join(ENQUEUE_ARGS) + ' "$@"'
    return prefix + shlex.join(entry_argv) + items + ALWAYS_SUCCEED


#: The closing line install prints after every install or replacement. Finder caches a
#: Quick Action's menu image until it is relaunched, and the kit never relaunches Finder
#: itself: the person may have windows open there.
RELAUNCH_FINDER_HINT = (
    "Relaunch Finder to see the menu image: hold Option, right-click Finder in the"
    " Dock, and choose Relaunch."
)


def enable_hint(manifest: Manifest) -> str:
    """The one line install prints: how to switch the Quick Action on, once.

    macOS lists a new Quick Action switched off. The kit never writes the services
    preferences that hold the switch; the person ticks it, and the tick is kept under
    the action's title, so a reinstall under the same title keeps it.
    """
    return (
        f"enable it once: right-click {_what_to_right_click(manifest.accepts)} >"
        f' Quick Actions > Customize…, and tick "{manifest.action_title}";'
        " the tick is kept across reinstalls under the same title"
    )


def _what_to_right_click(accepts: Accepts) -> str:
    """An item the tool accepts, in words: "a folder", "a .mp3 file", or both."""
    kinds = ["a folder"] if accepts.folders else []
    if accepts.extensions:
        kinds.append(f"a {' or '.join(accepts.extensions)} file")
    return " or ".join(kinds)


def build_workflow(
    manifest: Manifest,
    entry_argv: Sequence[str],
    *,
    path_env: str | None = None,
    menu_image: bytes | None = None,
) -> dict[str, bytes]:
    """The bundle's files, by path relative to the bundle, for *manifest*.

    *path_env* is the ``PATH`` baked into the script line (see ``script_line``).
    *menu_image*, a PNG, becomes ``CUSTOM_IMAGE_FILE`` and the service's icon; without
    it the service keeps the system icon.
    """
    line = script_line(entry_argv, path_env=path_env)
    icon = ICON_NAME if menu_image is None else CUSTOM_IMAGE_NAME
    files = {
        INFO_PLIST: plistlib.dumps(_info_plist(manifest, icon)),
        DOCUMENT: plistlib.dumps(_document(manifest.action_title, line)),
    }
    if menu_image is not None:
        files[CUSTOM_IMAGE_FILE] = menu_image
    return files


def _info_plist(manifest: Manifest, icon: str) -> dict[str, object]:
    """Info.plist: one Finder-only service under the menu title and *icon*, the marker."""
    service = {
        "NSBackgroundColorName": BACKGROUND_COLOR_NAME,
        "NSIconName": icon,
        "NSMenuItem": {"default": manifest.action_title},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": _FINDER_ID},
        "NSSendFileTypes": send_file_types(manifest.accepts),
    }
    return {
        "CFBundleDevelopmentRegion": "en_US",
        "CFBundleName": manifest.action_title,
        "CFBundleShortVersionString": "1.0",
        "NSServices": [service],
        MARKER_KEY: True,
    }


def _document(title: str, line: str) -> dict[str, object]:
    """document.wflow: one Run Shell Script action, as a Finder Quick Action."""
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
    """The Run Shell Script action running *line* with its input as arguments."""
    parameters = {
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
    """A UUID fixed by *title* and *role*, upper-case as Automator writes them."""
    return str(uuid.uuid5(_UUID_NAMESPACE, f"{title}\0{role}")).upper()


def _arguments(parameters: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """The action's argument table: one entry per parameter, as Automator lists them."""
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
    """Whether *info_plist* is a dictionary plist holding the kit's marker set to true."""
    try:
        document = plistlib.loads(info_plist)
    # ValueError covers plistlib's InvalidFileException and its bad-value refusals;
    # ExpatError is malformed XML; RecursionError is nesting past the parser's stack.
    except (ValueError, ExpatError, RecursionError):
        return False
    return isinstance(document, dict) and document.get(MARKER_KEY) is True


def is_kit_bundle(path: Path) -> bool:
    """Whether *path* is a real folder (not a link) whose Info.plist carries the marker."""
    try:
        if not stat.S_ISDIR(path.lstat().st_mode) or not stat.S_ISDIR(
            (path / "Contents").lstat().st_mode
        ):
            return False
        read = atomic_write.read_bytes_nofollow(
            path / INFO_PLIST, max_bytes=MAX_INFO_PLIST_BYTES
        )
    except OSError:
        # Missing, a link, not a file, over the cap or unreadable: not one the kit wrote.
        return False
    return carries_marker(read.data)


def install(
    manifest: Manifest,
    entry_argv: Sequence[str],
    home: Path,
    *,
    path_env: str | None = None,
    menu_image: bytes | None = None,
) -> Path:
    """Write *manifest*'s Quick Action under *home* and return the bundle's path.

    *path_env* is the ``PATH`` baked into the script line (see ``script_line``), and
    *menu_image* the drawn menu image, if any (see ``build_workflow``).

    The bundle is finished in a hidden folder beside the target, then renamed into
    place; an earlier bundle the kit wrote is set aside first, checked again for the
    marker, and removed only once the new one is in. Anything else at the target is
    refused, untouched, whether it was there at the start or arrived while staging.
    """
    files = build_workflow(
        manifest, entry_argv, path_env=path_env, menu_image=menu_image
    )
    target = workflow_path(manifest, home)
    if os.path.lexists(target) and not is_kit_bundle(target):
        raise QuickActionError(
            f"{target.name} is in the way and was not made by the kit"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = _stage_bundle(target, files)
    retired = _swap_in(staging, target)
    # Outside any cleanup of the staging folder: once the swap is done the staging
    # name is gone, and a failure here must surface as itself.
    if retired is not None:
        shutil.rmtree(retired)
    return target


def _stage_bundle(target: Path, files: Mapping[str, bytes]) -> Path:
    """A hidden sibling of *target* holding *files*, each written whole."""
    staging = target.parent / f".{target.name}.{secrets.token_hex(4)}.partial"
    staging.mkdir()
    try:
        for relative, data in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write.create_bytes(path, data)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return staging


def _swap_in(staging: Path, target: Path) -> Path | None:
    """Rename *staging* to *target*; return the earlier bundle set aside, if any.

    Two renames, not one: the standard library has no atomic folder swap. A failure
    between them puts the earlier bundle back, and any failure removes *staging*.
    """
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
    """Rename a kit bundle at *target* to a hidden sibling and return it, or None.

    The marker is checked again on the moved folder, not only before staging: something
    put at *target* since that first check is renamed back and refused, never removed.
    """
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


def uninstall(manifest: Manifest, home: Path) -> bool:
    """Remove *manifest*'s Quick Action from *home*; False when none is there.

    Refuses, untouched, anything at the bundle's path the kit did not write.
    """
    target = workflow_path(manifest, home)
    if not os.path.lexists(target):
        return False
    if not is_kit_bundle(target):
        raise QuickActionError(f"{target.name} was not made by the kit; left in place")
    shutil.rmtree(target)
    return True
