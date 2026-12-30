"""`build`: compile an app's package, assemble the `.app` bundle, and sign and verify it.

`build_bundle` runs ``swift build -c release`` on the package folder the caller names,
into a private (0700) scratch folder inside the app's data folder (never into the
checkout, and never under a shared temporary folder where another user could swap the
product before it is signed), asks SwiftPM with ``--show-bin-path`` where the product
went, and assembles ``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist}``, with
``Resources/`` when the app names resources. With an identity it then signs the bundle
and verifies the signature with ``codesign --verify --strict``.

The output folder is made absolute first, against this process's working folder, since
the tools run from the entry script's. Before making anything else a signed build makes
a missing output folder 0700 (chmodded through a descriptor that never follows a link)
and refuses one that is not a secure path (`app_bundle.require_signable_folder`): a link
is resolved once, and the folder and every folder above it must be the user's or root's
and closed to others' writes (a sticky folder above it excepted, as ``/tmp`` is). The
bundle is then assembled and signed in that resolved folder. An existing folder's mode
is never changed.

What differs between apps is a `BundleOptions`, `DEFAULT_OPTIONS` unless the app passes
its own: the hardened runtime on the signature (with it the loader ignores ``DYLD_``
variables and loads only Apple's or the app's own team's libraries), an Automation
prompt and further Info.plist keys (an app that sends Apple events or opens network
connections states its reasons there), and the resources to copy into the bundle, which
the app makes from the scratch folder after the compile (an icon, say). The defaults
build the bundle every tray built before options existed: the Info.plist marks a
menu-bar app (`LSUIElement`, which `app_bundle.info_plist` sets by default) and nothing more,
and the signature carries no hardened runtime.

The steps themselves are signed_app's (`app_bundle` builds, assembles and signs,
`app_install.make_private` makes each private folder); this module supplies the app's
values from its layout and its options.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout: the layout's own `signing_config`, or the file a build
names for itself (a release build's Developer ID identity, say, kept apart from the
development identity every local build uses). It is never printed: it is shown only by
`render_identity`, and every codesign output passes through `redact` first.

A refusal is `Refused` (exit 2); a build, sign or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by the kit's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`, as `menubar_kit.py` arranges.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Final

import app_bundle
import atomic_write
import swgate_signing
from app_bundle import BuildFailed, Refused, bundle_executable, verify_argv
from app_host import Host
from app_install import make_private
from mk_about import read_about_plist
from mk_layout import Layout

__all__ = [
    "DEFAULT_OPTIONS",
    "HOMEBREW_RUNTIME_RESOURCE",
    "SCRATCH_DIRNAME",
    "BuildFailed",
    "BundleOptions",
    "Refused",
    "ResourcesFor",
    "build_bundle",
    "bundle_executable",
    "info_plist",
    "read_about_plist",
    "read_identity",
    "run_build",
    "scratch_path",
    "validate_formula",
    "validate_homebrew_runtime",
    "validate_notarize_profile",
    "verify_argv",
]

#: What a leading home stands as in a signing setting's path.
_HOME_PREFIX: Final = "~/"
#: The resource file name written into `Contents/Resources/` for portable Homebrew builds.
HOMEBREW_RUNTIME_RESOURCE: Final = "homebrew-runtime.json"
#: Allowed Homebrew formula token: lowercase ASCII alphanumeric hyphen-separated segments.
_FORMULA_RE: Final = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", re.ASCII)
#: Maximum accepted Homebrew formula token length.
_MAX_FORMULA_LEN: Final = 64
#: Allowed Keychain notarization profile identifier (matches `sa_notarize`).
_PROFILE_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
#: Allowed optional tap identifier: `<owner>/<tap>`.
_TAP_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}/[A-Za-z0-9._-]{1,64}$", re.ASCII)
#: Allowed key name in the optional `scripts` map.
_SCRIPT_KEY_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
#: Allowed top-level keys in `homebrew-runtime.json`.
_HOMEBREW_KEYS: Final = frozenset(
    {"formula", "python_rel", "script_rel", "scripts", "tap"}
)
#: Prefix every portable runtime relative path must stay inside.
_LIBEXEC_PREFIX: Final = "libexec/"

#: The folder inside the data folder every build scratches into.
SCRATCH_DIRNAME: Final = ".scratch"
#: How many hex digits of the package path's digest name its scratch folder.
_SCRATCH_HASH_CHARS: Final = 16
#: The mode a missing output folder is made with: the user's alone.
_PRIVATE_MODE: Final = 0o700
#: No resources: read-only, so the shared default can never be changed.
_NO_RESOURCES: Final[Mapping[str, Path]] = MappingProxyType({})

#: What makes an app's bundle resources: called with the host and the build's scratch
#: folder after the compile, it returns each resource's file name in the bundle's
#: ``Contents/Resources/`` and the file to copy there.
ResourcesFor = Callable[[Host, Path], Mapping[str, Path]]


def _no_extra() -> Mapping[str, object]:
    """No extra Info.plist keys, read-only."""
    return MappingProxyType({})


@dataclass(frozen=True)
class BundleOptions:
    """How one app's bundle differs from the plain menu-bar bundle; every default is plain.

    `plist_extra` is merged last into the Info.plist, so a key it holds replaces the one
    built here. plistlib takes only plain values, so a nested dictionary is a `dict`.
    """

    #: Sign with the hardened runtime (``--options runtime``).
    hardened_runtime: bool = False
    #: The Automation prompt, ``NSAppleEventsUsageDescription``; None states none.
    automation_prompt: str | None = None
    #: Further Info.plist keys.
    plist_extra: Mapping[str, object] = field(default_factory=_no_extra)
    #: What makes the bundle's resources; None copies none.
    resources: ResourcesFor | None = None
    #: Optional entitlements property list signed into the bundle.
    entitlements: Path | None = None
    #: Request a secure timestamp (``--timestamp``) when signing (requires Developer ID).
    secure_timestamp: bool = False
    #: Optional portable Homebrew runtime metadata written to ``homebrew-runtime.json``.
    homebrew_runtime: Mapping[str, object] | None = None


#: The plain bundle: no hardened runtime, no extra key, no resource.
DEFAULT_OPTIONS: Final[BundleOptions] = BundleOptions()


def _has_control_char(value: str) -> bool:
    """Return True when `value` contains any ASCII control character."""
    return any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in value)


def _validate_libexec_relpath(key: str, value: object) -> str:
    """Validate that `value` is a clean relative path under ``libexec/``."""
    if not isinstance(value, str) or not value or _has_control_char(value):
        raise Refused(f"homebrew_runtime.{key} must be a non-empty relative path")
    if value.startswith(("/", "~")) or "\\" in value or ":" in value:
        raise Refused(f"homebrew_runtime.{key} must be a POSIX relative path")
    parts = value.split("/")
    if not value.startswith(_LIBEXEC_PREFIX) or any(
        part in ("", ".", "..") for part in parts
    ):
        raise Refused(
            f"homebrew_runtime.{key} must stay under {_LIBEXEC_PREFIX!r} "
            "with no '.' or '..' segments"
        )
    return value


def validate_formula(formula: object) -> str:
    """Validate a Homebrew formula token; raise `Refused` when malformed."""
    if (
        not isinstance(formula, str)
        or len(formula) > _MAX_FORMULA_LEN
        or not _FORMULA_RE.fullmatch(formula)
    ):
        raise Refused("homebrew_runtime.formula must be a valid Homebrew formula token")
    return formula


def validate_notarize_profile(profile: str) -> str:
    """Validate a Keychain notarization profile before compiling; raise `Refused` if bad."""
    if not _PROFILE_RE.fullmatch(profile) or profile.startswith("-"):
        raise Refused(
            "notarize_profile must be 1 to 64 ASCII characters [A-Za-z0-9._-] "
            "and must not start with '-'"
        )
    return profile


def validate_homebrew_runtime(runtime: Mapping[str, object]) -> dict[str, object]:
    """Validate `runtime` for ``homebrew-runtime.json``; return a normalized dict."""
    unknown = set(runtime) - _HOMEBREW_KEYS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise Refused(f"homebrew_runtime contains unknown key(s): {names}")
    formula = validate_formula(runtime.get("formula"))
    normalized: dict[str, object] = {
        "formula": formula,
        "python_rel": _validate_libexec_relpath(
            "python_rel", runtime.get("python_rel")
        ),
        "script_rel": _validate_libexec_relpath(
            "script_rel", runtime.get("script_rel")
        ),
    }
    if "scripts" in runtime:
        raw_scripts = runtime["scripts"]
        if not isinstance(raw_scripts, Mapping):
            raise Refused("homebrew_runtime.scripts must be a mapping")
        scripts: dict[str, str] = {}
        for name, rel in raw_scripts.items():
            if not isinstance(name, str) or not _SCRIPT_KEY_RE.fullmatch(name):
                raise Refused(f"homebrew_runtime.scripts key {name!r} is invalid")
            scripts[name] = _validate_libexec_relpath(f"scripts.{name}", rel)
        normalized["scripts"] = scripts
    if "tap" in runtime:
        tap = runtime["tap"]
        if not isinstance(tap, str) or not _TAP_RE.fullmatch(tap) or ".." in tap:
            raise Refused("homebrew_runtime.tap must be '<owner>/<tap>'")
        normalized["tap"] = tap
    return normalized


def scratch_path(host: Host, layout: Layout, package: Path) -> Path:
    """The package's own scratch folder in the data folder, keyed on the package's path.

    Keyed so two checkouts never share one SwiftPM cache.
    """
    resolved = str(package.resolve()).encode("utf-8")
    digest = hashlib.sha256(resolved).hexdigest()[:_SCRATCH_HASH_CHARS]
    return layout.paths(host.home).data_dir / SCRATCH_DIRNAME / digest


def _prepare_scratch(
    host: Host, layout: Layout, package: Path
) -> Path:  # pragma: only-on posix
    """The scratch folder, made private along with the two folders that hold it."""
    scratch = scratch_path(host, layout, package)
    for folder in (scratch.parent.parent, scratch.parent, scratch):
        make_private(folder)
    return scratch


def info_plist(layout: Layout, options: BundleOptions = DEFAULT_OPTIONS) -> bytes:
    """The bundle's Info.plist: names, version, the menu-bar mark, and the options' keys."""
    return app_bundle.info_plist(
        layout, automation_prompt=options.automation_prompt, extra=options.plist_extra
    )


def _signing_config_path(text: str, home: Path) -> Path:
    """`text` as a path, a leading ``~/`` standing for `home`."""
    if text.startswith(_HOME_PREFIX):
        return home / text.removeprefix(_HOME_PREFIX)
    return Path(text)


def read_identity(
    host: Host, layout: Layout, *, signing_config: str | None = None
) -> str:
    """The configured signing identity, or ad-hoc (`-`) with a warning when absent.

    A present setting inside a checkout or malformed is still `Refused`. With
    `signing_config`, that file is read in place of the layout's, and its absence is
    `Refused` too: a build that names its identity must never fall back to another.
    """
    if signing_config is not None:
        return app_bundle.read_identity(
            host, _signing_config_path(signing_config, host.home)
        )
    return app_bundle.read_identity(
        host,
        layout.paths(host.home).signing_config,
        allow_adhoc=True,
        warn=lambda message: print(f"WARNING: {message}", file=host.err),
    )


def _make_missing_out_dir(out_dir: Path) -> None:
    """Make `out_dir` mode 0700 when it is missing; an existing one is left as it is.

    Missing parents are made as `assemble` makes them. Only a folder this call made is
    chmodded (the umask may have narrowed it), and through a descriptor opened without
    following a link, so a link swapped in after the mkdir fails the open rather than
    having its target chmodded. A folder the caller chose keeps its mode.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        raise OSError(errno.ENOSYS, "a menu-bar tray needs macOS", str(out_dir))
    _make_missing_out_dir_posix(out_dir)  # pragma: only-on posix


def _make_missing_out_dir_posix(out_dir: Path) -> None:  # pragma: only-on posix
    """POSIX implementation of `_make_missing_out_dir`."""
    if sys.platform == "win32":  # pragma: only-on win32
        raise OSError(errno.ENOSYS, "a menu-bar tray needs macOS", str(out_dir))
    try:
        out_dir.mkdir(mode=_PRIVATE_MODE, parents=True)
    except FileExistsError:
        return
    except OSError as error:
        raise _not_made(out_dir, error) from None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    try:
        descriptor = os.open(out_dir, flags)
    except OSError as error:
        raise _not_made(out_dir, error) from None
    try:
        os.fchmod(descriptor, _PRIVATE_MODE)
    finally:
        os.close(descriptor)


def _not_made(out_dir: Path, error: OSError) -> BuildFailed:  # pragma: only-on posix
    """The failure naming the output folder that could not be made, and the error's kind."""
    return BuildFailed(
        f"could not make the output folder {out_dir} ({type(error).__name__})"
    )


def _output_folder(
    host: Host, out_dir: Path, identity: str | None
) -> Path:  # pragma: only-on posix
    """`out_dir` made absolute; for a signed build, made private if missing and judged.

    With an `identity`, a folder that another user, or anything above it, could change
    is refused here, before the scratch folder is made or anything compiles, and the
    resolved folder the check returns is where the bundle is assembled and signed.
    """
    absolute = Path(os.path.abspath(out_dir))
    if identity is None:
        return absolute
    _make_missing_out_dir(absolute)
    return app_bundle.require_signable_folder(absolute, host.home)


def _resources(
    host: Host,
    scratch: Path,
    options: BundleOptions,
    validated_runtime: Mapping[str, object] | None,
) -> Mapping[str, Path]:  # pragma: only-on posix
    """The resources `options` makes from the scratch folder, plus any Homebrew runtime."""
    base = (
        _NO_RESOURCES if options.resources is None else options.resources(host, scratch)
    )
    if validated_runtime is None:
        return base
    if HOMEBREW_RUNTIME_RESOURCE in base:
        raise Refused(f"bundle resources already provide {HOMEBREW_RUNTIME_RESOURCE!r}")
    runtime_file = scratch / HOMEBREW_RUNTIME_RESOURCE
    atomic_write.replace_text(
        runtime_file,
        json.dumps(validated_runtime, indent=2, sort_keys=True, ensure_ascii=True)
        + "\n",
    )
    merged = dict(base)
    merged[HOMEBREW_RUNTIME_RESOURCE] = runtime_file
    return merged


def build_bundle(
    host: Host,
    layout: Layout,
    package: Path,
    out_dir: Path,
    identity: str | None,
    *,
    options: BundleOptions = DEFAULT_OPTIONS,
) -> Path:  # pragma: only-on posix
    """Build `package`, assemble and, with an `identity`, sign and verify; return the bundle."""
    about_extra = read_about_plist(host.home)
    validated_runtime = (
        None
        if options.homebrew_runtime is None
        else validate_homebrew_runtime(options.homebrew_runtime)
    )
    if options.secure_timestamp and identity == app_bundle.ADHOC_IDENTITY:
        raise Refused(
            "ad-hoc signing identity '-' cannot be combined with secure_timestamp=True"
        )
    folder = _output_folder(host, out_dir, identity)
    scratch = _prepare_scratch(host, layout, package)
    built = app_bundle.swift_build(host, package, scratch, layout.executable)
    merged_extra: dict[str, object] = {**about_extra, **options.plist_extra}
    effective_options = replace(options, plist_extra=merged_extra)
    plist = info_plist(layout, effective_options)
    resources = _resources(host, scratch, options, validated_runtime)
    bundle = app_bundle.assemble(layout, folder, built, plist, resources=resources)
    if identity is not None:
        app_bundle.sign_bundle(
            host,
            bundle,
            identity,
            hardened_runtime=options.hardened_runtime,
            entitlements=options.entitlements,
            secure_timestamp=options.secure_timestamp,
        )
    return bundle


def run_build(
    host: Host,
    layout: Layout,
    package: Path,
    out_dir: Path,
    *,
    sign: bool,
    options: BundleOptions = DEFAULT_OPTIONS,
    identity: str | None = None,
    signing_config: str | None = None,
) -> int:  # pragma: only-on posix
    """`--mode build --out DIR [--sign]`: 0 built, and with --sign signed and verified.

    `signing_config` is `--signing-config`'s text, the setting `read_identity` reads.
    """
    if signing_config is not None and not sign:
        raise Refused("--signing-config needs a signed build")
    if signing_config is not None and identity is not None:
        raise Refused("name an identity or a signing setting, not both")
    if options.homebrew_runtime is not None:
        validate_homebrew_runtime(options.homebrew_runtime)
    chosen = (
        identity
        if identity is not None
        else (
            read_identity(host, layout, signing_config=signing_config) if sign else None
        )
    )
    bundle = build_bundle(host, layout, package, out_dir, chosen, options=options)
    note = ""
    if chosen is not None:
        note = f", signed and verified with {swgate_signing.render_identity(chosen)}"
    print(f"built {bundle}{note}", file=host.out)
    return 0
