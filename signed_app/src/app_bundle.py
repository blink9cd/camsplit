"""Build a Swift package's executable, assemble it into an `.app` bundle, and sign it.

`swift_build` runs ``swift build -c release`` on the package a caller names, into the
scratch folder a caller has already made private (never into the checkout, like
swift_gate's builds, and never under a shared temporary folder where another user could swap the
product before it is signed), and asks SwiftPM where it put the product rather than
assuming the layout. `assemble` lays out ``<out>/<app name>/Contents/{MacOS/<executable>,
Info.plist}`` from the built executable and the property list `info_plist` writes
(app_plist's, re-exported here), and copies any resources a caller names (an icon, say)
into ``Contents/Resources/``.
`sign_bundle` signs the bundle and verifies the signature strictly, refusing first an
output folder that is not a secure path (one another user, or anything above it, could
change), then signing at the resolved path that check judged; a caller may opt in to
the hardened runtime and to an entitlements file, which `sign_argv` adds to the call.
`designated_requirement` reads the signature's designated requirement, which an app can
record and later demand of its installed bundle through `verify_argv`'s `requirement`.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout: `read_identity` refuses a setting inside one, and
refuses an absent setting with how to write it. The identity is never printed: every
codesign output passes through `redact` first. Info.plist holds no signing value.

A refusal is `Refused` (exit 2); a build, sign or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by an app's modules, with this library's ``src/`` and
the shared libraries on `sys.path`. Every tool runs from the entry script's folder.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol

import swgate_signing
from app_host import Host

# Re-exported: info_plist and its floor moved to app_plist, and secure-path validation
# moved to app_signable; callers importing from app_bundle keep working unchanged.
from app_plist import MINIMUM_SYSTEM as MINIMUM_SYSTEM
from app_plist import info_plist as info_plist
from app_signable import Refused as Refused
from app_signable import require_signable_folder as require_signable_folder
from app_signable import validate_bundle_target as _validate_bundle_target
from app_signable import validate_entitlements as _validate_entitlements

#: The bound on one swift build: a cold release build of a package takes minutes.
SWIFT_TIMEOUT_S: Final = 900.0
#: The bound on one codesign call.
CODESIGN_TIMEOUT_S: Final = 60.0
#: The bound on one git call: swift_gate's, so a slow git refuses neither tool alone.
GIT_TIMEOUT_S: Final = swgate_signing.GIT_TIMEOUT_SECONDS
#: The bundle's executable folder and its property list, inside `Contents/`.
_CONTENTS: Final = "Contents"
_MACOS: Final = "MacOS"
_INFO_PLIST: Final = "Info.plist"
#: The folder inside `Contents/` that holds a bundle's resources, an icon among them.
_RESOURCES: Final = "Resources"
#: The names that would stay at, or step out of, the Resources folder.
_DOT_PARTS: Final = frozenset({".", ".."})
#: codesign --verify's exit for a valid signature that does not meet the -R requirement.
REQUIREMENT_UNMET_EXIT: Final = 3
#: The line of ``codesign -d -r-``'s standard output that states the designated
#: requirement. An implicit one (an ad hoc signature's) is marked as a comment.
_DESIGNATED: Final = re.compile(r"^(?:# )?designated => (.*)$")
#: No resources: read-only, so the shared default can never be changed.
_NO_RESOURCES: Final[Mapping[str, Path]] = MappingProxyType({})
#: The codesign identity for an ad-hoc signature, used when no local certificate is set.
ADHOC_IDENTITY: Final = "-"
_O_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK: Final = getattr(os, "O_NONBLOCK", 0)
_O_BINARY: Final = getattr(os, "O_BINARY", 0)


class BuildFailed(Exception):
    """A build, sign or verify step failed; its message is safe to print."""


class BundleSpec(Protocol):
    """A bundle's names and version, as an app's layout holds them.

    Read-only, so a frozen dataclass's fields satisfy it.
    """

    @property
    def bundle_id(self) -> str:
        """The bundle identifier, `CFBundleIdentifier`."""

    @property
    def display_name(self) -> str:
        """The name macOS shows, `CFBundleName` and `CFBundleDisplayName`."""

    @property
    def executable(self) -> str:
        """The executable's file name in `Contents/MacOS/`, and SwiftPM's product."""

    @property
    def version(self) -> str:
        """The version both version keys carry."""

    @property
    def app_name(self) -> str:
        """The bundle folder's name, ending in `.app`."""


def bundle_executable(bundle: Path, bundle_info: BundleSpec) -> Path:
    """The executable inside `bundle`."""
    return bundle / _CONTENTS / _MACOS / bundle_info.executable


def _run(
    host: Host, argv: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run one tool from the entry script's folder; one that cannot run is BuildFailed.

    A timeout says so apart from a tool that never started, since it did start and hung.
    """
    try:
        return host.run(argv, cwd=host.script.parent, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BuildFailed(f"{argv[0]} timed out after {timeout:g}s") from None
    except OSError as error:
        raise BuildFailed(f"could not run {argv[0]} ({type(error).__name__})") from None


def last_line(done: subprocess.CompletedProcess[str]) -> str:
    """The last line of a tool's output, stderr first, for a one-line failure."""
    lines = (done.stderr or done.stdout).strip().splitlines()
    return lines[-1] if lines else "no output"


def swift_build(host: Host, package: Path, scratch: Path, executable: str) -> Path:
    """Build `package` in release into `scratch`; return the built `executable`'s path."""
    common = [
        "swift",
        "build",
        "-c",
        "release",
        "--package-path",
        str(package),
        "--scratch-path",
        str(scratch),
    ]
    done = _run(host, common, SWIFT_TIMEOUT_S)
    if done.returncode != 0:
        raise BuildFailed(
            f"swift build failed (exit {done.returncode}): {last_line(done)}"
        )
    where = _run(host, [*common, "--show-bin-path"], SWIFT_TIMEOUT_S)
    lines = where.stdout.strip().splitlines()
    if where.returncode != 0 or not lines:
        raise BuildFailed("swift build --show-bin-path did not name the product folder")
    built = Path(lines[-1].strip()) / executable
    if built.is_symlink() or not built.is_file():
        raise BuildFailed(f"swift build left no {executable} in its product folder")
    if not built.resolve().is_relative_to(scratch.resolve()):
        raise BuildFailed(
            f"swift build product {executable} is outside the scratch folder"
        )
    return built


def _validate_resources(resources: Mapping[str, Path]) -> None:
    """Refused when a resource name is not plain or any source/nested entry is a symlink."""
    for name, source in resources.items():
        if not name or "/" in name or "\\" in name or ":" in name or name in _DOT_PARTS:
            raise Refused(
                f"a bundle resource's name must be one file name, not {name!r}"
            )
        if source.is_symlink():
            raise Refused(f"bundle resource {name!r} must not be a symlink")
        if source.is_dir():
            for root, dirs, files in os.walk(source, followlinks=False):
                for entry in (*dirs, *files):
                    if Path(root, entry).is_symlink():
                        raise Refused(
                            f"bundle resource {name!r} must not contain a symlink "
                            f"({entry})"
                        )


def _copy_file_nofollow(source: Path, dest: Path) -> None:
    """Copy regular file `source` to `dest` via an O_NOFOLLOW | O_NONBLOCK descriptor."""
    fd = os.open(source, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):  # pragma: no cover - TOCTOU non-regular
            raise OSError(f"{source} is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as src, dest.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if sys.platform == "win32":  # pragma: only-on win32
            return
        os.chmod(dest, stat.S_IMODE(opened.st_mode))  # pragma: only-on posix
    finally:
        os.close(fd)


def _copy_resource(source: Path, dest: Path) -> None:
    """Copy a regular file or directory tree `source` into `dest` without following links."""
    info = source.lstat()
    if stat.S_ISLNK(info.st_mode):  # pragma: no cover - TOCTOU symlink after validation
        raise OSError(f"{source} is a symlink")
    if stat.S_ISDIR(info.st_mode):
        dest.mkdir(parents=True, exist_ok=True)
        for entry in sorted(source.iterdir()):
            _copy_resource(entry, dest / entry.name)
    else:
        _copy_file_nofollow(source, dest)


def _resolved_out_dir(out_dir: Path) -> Path:
    """`out_dir`, made if absent, then made absolute and every link in it resolved.

    It is made before it is resolved because resolving a folder not yet made cannot
    resolve a link inside it; BuildFailed when it cannot be made or resolved.
    """
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        return Path(os.path.abspath(out_dir)).resolve(strict=True)
    # A link loop is RuntimeError before Python 3.13 and OSError from it.
    except (OSError, RuntimeError) as error:
        raise BuildFailed(
            f"could not resolve the output folder {out_dir} ({type(error).__name__})"
        ) from None


def assemble(
    bundle_info: BundleSpec,
    out_dir: Path,
    built: Path,
    plist: bytes,
    *,
    resources: Mapping[str, Path] = _NO_RESOURCES,
) -> Path:
    """Assemble the bundle in `out_dir` from `built` and the `plist`; return the bundle.

    `out_dir` is made (when absent), made absolute and resolved first, and the bundle is
    assembled and returned in that resolved folder, so a caller signs (`sign_bundle`,
    which resolves its folder again) in the very folder the bundle was built in, not
    wherever a link in the given path later leads. Each of `resources` (a destination
    name in the bundle, and a regular file or directory tree to copy there) goes into
    ``Contents/Resources/``, refusing symlinks at the root or anywhere inside a tree;
    with none, the bundle has no Resources folder at all.
    """
    bundle = _resolved_out_dir(out_dir) / bundle_info.app_name
    if bundle.exists():
        raise Refused(
            f"{bundle} already exists; remove it or choose another output folder"
        )
    _validate_resources(resources)
    executable = bundle_executable(bundle, bundle_info)
    try:
        executable.parent.mkdir(parents=True)
        shutil.copy2(built, executable)
        (bundle / _CONTENTS / _INFO_PLIST).write_bytes(plist)
        for name, source in resources.items():
            folder = bundle / _CONTENTS / _RESOURCES
            folder.mkdir(exist_ok=True)
            _copy_resource(source, folder / name)
    except OSError as error:
        raise BuildFailed(
            f"could not assemble {bundle} ({type(error).__name__})"
        ) from None
    return bundle


def read_identity(
    host: Host,
    signing_config: Path,
    *,
    allow_adhoc: bool = False,
    warn: Callable[[str], None] | None = None,
) -> str:
    """The identity set in `signing_config`; Refused when absent, in a checkout or malformed.

    With `allow_adhoc=True`, an absent `signing_config` returns `ADHOC_IDENTITY`
    (``"-"``) instead of raising `Refused`, calling `warn` with a one-line notice when
    provided. A present file that is malformed or inside a checkout is still `Refused`.
    """
    try:
        roots = (
            *swgate_signing.checkout_roots(
                host.script.parent, host.run, timeout=GIT_TIMEOUT_S, home=host.home
            ),
            *swgate_signing.enclosing_checkout(
                signing_config, host.run, timeout=GIT_TIMEOUT_S, home=host.home
            ),
        )
        setting = swgate_signing.read_signing_identity(
            signing_config, checkout_roots=roots, home=host.home
        )
    except swgate_signing.SigningConfigError as error:
        raise Refused(str(error)) from None
    if isinstance(setting, swgate_signing.NotConfigured):
        shown = swgate_signing.render_path(signing_config, host.home)
        if allow_adhoc:
            if warn is not None:
                warn(
                    f"no signing identity in {shown}; using ad-hoc signing "
                    f"({ADHOC_IDENTITY})"
                )
            return ADHOC_IDENTITY
        raise Refused(
            f'no signing identity is set: write identity = "<codesign identity>" to '
            f"{shown}, a file outside every checkout, then run this again"
        )
    if setting.identity == ADHOC_IDENTITY and not allow_adhoc:
        raise Refused(
            "ad-hoc signing identity '-' is not allowed unless allow_adhoc=True"
        )
    return setting.identity


def _codesign(host: Host, identity: str, step: str, argv: list[str]) -> None:
    """Run one codesign step; a nonzero exit is BuildFailed with its output redacted."""
    done = _run(host, argv, CODESIGN_TIMEOUT_S)
    if done.returncode != 0:
        output = swgate_signing.redact(
            (done.stdout + done.stderr).strip(), identity, home=host.home
        )
        raise BuildFailed(f"codesign {step} failed (exit {done.returncode}):\n{output}")


def verify_argv(bundle: Path, requirement: str | None = None) -> list[str]:
    """The strict signature check of `bundle`; with `requirement`, demanding it too.

    codesign reads ``-R``'s value as a file path unless it starts with ``=``, which marks
    the rest as requirement text, so the text travels as ``-R=<text>``. A signature that
    is valid but does not meet the requirement exits `REQUIREMENT_UNMET_EXIT`.
    """
    demand = [] if requirement is None else [f"-R={requirement}"]
    return ["codesign", "--verify", "--strict", "--verbose=2", *demand, str(bundle)]


def _designated_line(stdout: str) -> str | None:
    """The requirement on the one ``designated =>`` line of codesign's display, if one."""
    found = [
        match.group(1).strip()
        for match in map(_DESIGNATED.match, stdout.splitlines())
        if match is not None
    ]
    return found[0] if len(found) == 1 and found[0] else None


def designated_requirement(host: Host, bundle: Path) -> str:
    """The designated requirement of `bundle`'s signature, as codesign states it.

    It names the signing certificate, so neither it nor codesign's output is ever put in
    a message: a display that fails, or that does not print exactly one requirement, is
    BuildFailed saying only which.
    """
    done = _run(host, ["codesign", "-d", "-r-", str(bundle)], CODESIGN_TIMEOUT_S)
    if done.returncode != 0:
        raise BuildFailed(
            "codesign could not read the app's designated requirement "
            f"(exit {done.returncode})"
        )
    requirement = _designated_line(done.stdout)
    if requirement is None:
        raise BuildFailed("codesign did not print one designated requirement")
    return requirement


def sign_argv(
    bundle: Path,
    identity: str,
    *,
    hardened_runtime: bool = False,
    entitlements: Path | None = None,
    secure_timestamp: bool = False,
) -> list[str]:
    """The codesign call that signs `bundle` with `identity`.

    With `hardened_runtime` the signature carries the hardened runtime
    (``--options runtime``), so the loader ignores ``DYLD_`` variables and loads only
    libraries Apple or the app's own team signed. With `entitlements`, that property list
    is signed in as the app's entitlements. Both are off by default, so a caller that asks
    for neither keeps the call it always had. With `secure_timestamp=True` (also off by
    default), codesign requests a secure timestamp (``--timestamp``) instead of
    ``--timestamp=none``.
    """
    timestamp = "--timestamp" if secure_timestamp else "--timestamp=none"
    runtime = ["--options", "runtime"] if hardened_runtime else []
    granted = [] if entitlements is None else ["--entitlements", str(entitlements)]
    return [
        "codesign",
        "--force",
        "--sign",
        identity,
        timestamp,
        *runtime,
        *granted,
        str(bundle),
    ]


def sign_bundle(
    host: Host,
    bundle: Path,
    identity: str,
    *,
    hardened_runtime: bool = False,
    entitlements: Path | None = None,
    secure_timestamp: bool = False,
) -> None:
    """Sign `bundle` with `identity`, then verify the signature strictly.

    Validates `bundle`'s output folder, `bundle` itself (non-symlink directory owned by
    the running user), and any `entitlements` file (parent folder + nofollow read) before
    invoking codesign. Refuses `secure_timestamp=True` with `ADHOC_IDENTITY` because
    ad-hoc signatures cannot carry a secure timestamp.
    """
    if secure_timestamp and identity == ADHOC_IDENTITY:
        raise Refused(
            "ad-hoc signing identity '-' cannot be combined with secure_timestamp=True"
        )
    signed = require_signable_folder(bundle.parent, host.home) / bundle.name
    _validate_bundle_target(signed)
    granted = (
        None
        if entitlements is None
        else _validate_entitlements(entitlements, host.home)
    )
    sign = sign_argv(
        signed,
        identity,
        hardened_runtime=hardened_runtime,
        entitlements=granted,
        secure_timestamp=secure_timestamp,
    )
    _codesign(host, identity, "sign", sign)
    _codesign(host, identity, "verify", verify_argv(signed))
