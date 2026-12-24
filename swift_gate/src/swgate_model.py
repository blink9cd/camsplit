"""The vocabulary every layer of ``swift_gate`` speaks: its records and its exit classes.

Shared with ``signed_app``, which reaches it (its ``RunFn`` and, through
:mod:`swgate_signing`, the signing records) through that library's front module, so it
is a named exception to the rule that nothing outside a tool folder imports its
``src/``. The name carries the tool's prefix because a bare ``model`` in a ``src/`` dir
collides with the next tool to want that obvious name.

Everything here is here because more than one layer speaks it:

* the exception classes, the tool's **exit-2 vocabulary**: each means "this could not be
  evaluated", as distinct from a finding, which means "it was evaluated and it failed";
* the frozen records the layers hand to each other (the signing setting among them, which
  the CLI reads and the sign stage acts on), and the ``SUBJECT_*`` states that tell
  "nothing to gate" apart from a pass and from "could not run";
* the literal two layers must agree on: the coverage marker the scan matches and its
  findings name;
* the injected process seam's type, and :func:`os_reason`, the one way the CLI and the
  sign stage name an OS error that stopped a tool from running.

Entry point assumptions
-----------------------
Pure: no filesystem, no subprocess, no stream, and no ``sys.path`` bootstrap.
"""

from __future__ import annotations

import math
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# The coverage marker: the scan matches it and its findings name it.
MARKER_TEXT = "coverage: ignore"

# Subject states. Absence of Swift is "not applicable" (exit 0); Swift this gate cannot
# evaluate, because no SwiftPM manifest owns it, is a hard error (exit 2).
SUBJECT_NOTHING = "nothing"
SUBJECT_NOT_SWIFTPM = "not-swiftpm"
SUBJECT_READY = "ready"


class ConfigError(Exception):
    """Exit-2-class failure: the ``[tool.swift_gate]`` config is missing or untrusted."""


class ParseError(Exception):
    """Exit-2-class failure: a manifest dump or coverage export could not be trusted."""


class SigningConfigError(ConfigError):
    """Exit-2-class failure: the signing setting is malformed or lives inside a checkout."""


class RunFn(Protocol):
    """The injected process seam: run *argv* in *cwd*, bounded by *timeout*."""

    def __call__(
        self, argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Run one command; raise ``subprocess.TimeoutExpired`` past *timeout*."""
        ...  # pragma: no cover - a Protocol body is never executed


@dataclass(frozen=True)
class Finding:
    """One gate finding: its code, where it is, and what is wrong."""

    code: str
    path: str
    line: int  # 0 for a file-level or package-level finding
    message: str


@dataclass(frozen=True)
class Config:
    """Resolved ``[tool.swift_gate]`` settings from the nearest pyproject at or above --path."""

    excludes: tuple[Path, ...] = ()
    macos_floor: str | None = None


@dataclass(frozen=True)
class Discovery:
    """What ``--path`` holds: its SwiftPM packages, and any Swift no package owns."""

    status: str
    root: Path
    packages: tuple[Path, ...] = ()
    strays: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Subject:
    """One SwiftPM package to gate: the directory holding its ``Package.swift``."""

    root: Path
    excludes: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Configured:
    """The signing setting names an identity. Never rendered in full (it holds a team ID)."""

    identity: str


@dataclass(frozen=True)
class NotConfigured:
    """No signing setting exists at *path*: the sign stage reports it and passes."""

    path: Path


# What the setting read gives the sign stage; None on GateOptions means --sign is off.
SigningSetting = Configured | NotConfigured


@dataclass(frozen=True)
class GateOptions:
    """The inputs that hold for every package one run gates."""

    swift: str
    macos_floor: str
    scratch_base: Path
    min_percent: float = 100.0
    timeout: float = 1200.0
    signing: SigningSetting | None = None
    # Whether the user named scratch_base (--scratch-path): such a base is judged as
    # found and never chmodded; the default one is created or tightened to 0700.
    scratch_base_given: bool = False
    # Where a message shows a path from ``~``; None reads the running user's at run time.
    home: Path | None = None

    def __post_init__(self) -> None:
        """Reject non-finite or out-of-range coverage thresholds."""
        if not math.isfinite(self.min_percent) or not (
            0.0 <= self.min_percent <= 100.0
        ):
            raise ConfigError(
                "--min-percent must be a finite number between 0 and 100, "
                f"got {self.min_percent}"
            )


@dataclass(frozen=True)
class GateResult:
    """Outcome of gating one package."""

    returncode: int
    detail: str = ""
    findings: tuple[Finding, ...] = ()
    percent: float | None = None
    misses: tuple[str, ...] = ()


def os_reason(exc: OSError) -> str:
    """*exc* as its class and the OS's reason only: its own text names an absolute path."""
    return f"{type(exc).__name__}: {exc.strerror or 'no reason given'}"
