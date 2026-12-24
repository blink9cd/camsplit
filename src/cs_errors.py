"""camsplit's error classes, each carrying the exit code the CLI maps it to."""

from __future__ import annotations


class CamsplitError(Exception):
    """Base of every error camsplit raises on purpose; the CLI exits with its code."""

    exit_code: int = 1


class UsageError(CamsplitError):
    """Raised when the command line asks for something camsplit cannot do."""

    exit_code = 2


class MissingToolError(CamsplitError):
    """Raised when a program camsplit runs (ffmpeg, ffprobe, or tesseract) is not on PATH."""

    exit_code = 2


class InputError(CamsplitError):
    """Raised when an input is missing, unreadable, or not a video camsplit can split."""

    exit_code = 2


class InputChangedError(InputError):
    """Raised when an input's fingerprint changes during a run."""

    exit_code = 1


class ProcessError(CamsplitError):
    """Raised when a program camsplit runs fails, exits nonzero, or times out."""

    exit_code = 1


class ServiceError(ProcessError):
    """Raised when the local Ollama server does not answer, or answers unexpectedly."""
