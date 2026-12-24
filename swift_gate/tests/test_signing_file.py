"""Grouped suite: the signing file is read safely, its identity is plain, git is isolated.

Regression tests for the security review of the signing reader: the file is read without
following a link or blocking on a FIFO, and only from a small regular file of the
running user's that group and others cannot write; an identity holding a control or
format character (a NUL, a terminal escape, a bidirectional override) is refused; and
git runs without any repository-local variable a caller could have set. Every identity
is an obvious fake.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _fixtures import write

import swgate_signing
import swift_gate
from swgate_model import Configured, NotConfigured, SigningConfigError

FAKE_IDENTITY = "Apple Development: Example Person (ABCDE12345)"
_PLAIN_MODE = 0o644
# How long a read that must not block may take before the test calls it blocked.
_BLOCK_LIMIT_SECONDS = 5.0
_GIT_TIMEOUT_SECONDS = 30.0
# What `git rev-parse --local-env-vars` printed (git 2.54), plus the ceiling variable.
_EXPECTED_DROPPED = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_OBJECT_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_REPLACE_REF_BASE",
        "GIT_PREFIX",
        "GIT_SHALLOW_FILE",
        "GIT_COMMON_DIR",
        "GIT_CEILING_DIRECTORIES",
    }
)


def _another_uid() -> int:
    """A user id that is not the running user's; Windows has no POSIX uid to differ."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 1
    return os.getuid() + 1


def _make_fifo(path: Path) -> None:
    """A FIFO at *path*; Windows has none, and its tests skip before calling this."""
    if sys.platform == "win32":  # pragma: only-on win32
        raise unittest.SkipTest("Windows has no FIFO")
    os.mkfifo(path, _PLAIN_MODE)


def _open_fifo_writer_once(path: Path) -> None:
    """Open and close *path*'s writing end without blocking, if a reader waits on it."""
    if sys.platform == "win32":  # pragma: only-on win32
        return
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return  # no reader is waiting (the fix's case): nothing to release
    os.close(descriptor)


class _FileCase(unittest.TestCase):
    """A private temp folder outside every checkout, holding the setting file."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.path = self.folder / "signing.toml"

    def write(self, body: str, mode: int = _PLAIN_MODE) -> None:
        """The setting file holding *body*, at *mode* exactly."""
        write(self.path, body).chmod(mode)

    def read(self) -> object:
        """The setting the reader returns, with no checkout to refuse."""
        return swgate_signing.read_signing_identity(self.path, checkout_roots=())

    def refusal(self) -> str:
        """The reader's SigningConfigError text, asserting it raised one."""
        with self.assertRaises(SigningConfigError) as caught:
            self.read()
        return str(caught.exception)


@unittest.skipIf(sys.platform == "win32", "a POSIX mode, uid and FIFO are under test")
class SigningFileTests(_FileCase):
    """L1: only a small regular file of the user's, no group or other write, is read."""

    def test_a_plain_private_file_is_read(self) -> None:
        self.write(f'identity = "{FAKE_IDENTITY}"\n')
        self.assertEqual(self.read(), Configured(FAKE_IDENTITY))

    def test_an_absent_file_is_still_not_configured(self) -> None:
        self.assertEqual(self.read(), NotConfigured(self.path))

    def test_a_group_or_other_writable_file_is_refused(self) -> None:
        for mode in (0o664, 0o646, 0o666):
            self.write(f'identity = "{FAKE_IDENTITY}"\n', mode)
            with self.subTest(mode=f"{mode:04o}"):
                text = self.refusal()
                self.assertIn(f"mode {mode:04o}", text)
                self.assertIn("chmod go-w", text)
                self.assertNotIn(FAKE_IDENTITY, text)

    def test_a_file_of_another_user_is_refused(self) -> None:
        self.write(f'identity = "{FAKE_IDENTITY}"\n')
        with mock.patch.object(
            swgate_signing.os, "getuid", return_value=_another_uid()
        ):
            self.assertIn("belongs to another user", self.refusal())

    def test_a_folder_at_the_path_is_refused_as_not_a_regular_file(self) -> None:
        self.path.mkdir()
        self.assertIn("is not a regular file", self.refusal())

    def test_an_oversized_file_is_refused(self) -> None:
        cap = swgate_signing.SETTING_MAX_BYTES
        self.write("#" * (cap + 1))
        self.assertIn(f"larger than {cap} bytes", self.refusal())

    def test_a_file_that_grows_past_the_cap_after_the_check_is_refused(self) -> None:
        cap = swgate_signing.SETTING_MAX_BYTES
        self.write("#" * (cap + 1))
        with mock.patch.object(swgate_signing, "_require_safe_setting"):
            self.assertIn(f"larger than {cap} bytes", self.refusal())

    def test_an_unopenable_file_is_cannot_read(self) -> None:
        self.write(f'identity = "{FAKE_IDENTITY}"\n', 0o000)
        self.assertIn("cannot read the signing setting", self.refusal())

    def test_a_fifo_is_refused_without_blocking(self) -> None:
        _make_fifo(self.path)
        self.addCleanup(self._release_fifo)
        outcome: list[str] = []

        def attempt() -> None:
            try:
                self.read()
            except SigningConfigError as exc:
                outcome.append(str(exc))

        reader = threading.Thread(target=attempt, daemon=True)
        reader.start()
        reader.join(_BLOCK_LIMIT_SECONDS)
        self.assertFalse(reader.is_alive(), "the read blocked on a FIFO")
        self.assertEqual(len(outcome), 1)
        self.assertIn("is not a regular file", outcome[0])

    def _release_fifo(self) -> None:
        """Open the FIFO's writing end once, so a reader blocked on it sees end of file."""
        _open_fifo_writer_once(self.path)

    def test_a_link_is_never_followed_by_the_reader(self) -> None:
        # The reader reads the path the checkout check accepted; a link swapped in after
        # that check must be refused, not followed.
        target = self.folder / "elsewhere.toml"
        write(target, f'identity = "{FAKE_IDENTITY}"\n')
        self.path.symlink_to(target)
        with self.assertRaises(swgate_signing.SettingRefused) as caught:
            swgate_signing.read_setting_text(self.path)
        self.assertIn("symbolic link", caught.exception.reason)

    def test_a_refusal_reason_is_shown_with_the_path_from_tilde(self) -> None:
        self.write(f'identity = "{FAKE_IDENTITY}"\n', 0o666)
        with self.assertRaises(SigningConfigError) as caught:
            swgate_signing.read_signing_identity(
                self.path, checkout_roots=(), home=self.folder
            )
        self.assertIn("the signing setting ~/signing.toml ", str(caught.exception))
        self.assertNotIn(str(self.folder), str(caught.exception))


class IdentityCharacterTests(_FileCase):
    """L2: an identity with a control or format character is refused, never used."""

    def test_control_and_format_characters_are_refused(self) -> None:
        for label, escaped in (
            ("NUL", "\\u0000"),
            ("escape sequence", "\\u001b[31m"),
            ("newline", "\\n"),
            ("delete", "\\u007f"),
            ("right-to-left override", "\\u202e"),
            ("zero-width joiner", "\\u200d"),
        ):
            self.write(f'identity = "Apple Development: Example{escaped} Person"\n')
            with self.subTest(label=label):
                text = self.refusal()
                self.assertIn('needs identity = "<name>"', text)
                self.assertIn("no control or format character", text)
                self.assertNotIn("Example", text)

    def test_a_plain_non_ascii_identity_is_kept(self) -> None:
        self.write('identity = "Apple Development: Ex\\u00e4mple Person"\n')
        self.assertEqual(self.read(), Configured("Apple Development: Exämple Person"))

    def test_an_os_error_reading_the_setting_is_reported(self) -> None:
        def unreadable(_path: Path) -> str:
            raise PermissionError("denied")

        with self.assertRaises(SigningConfigError) as caught:
            swgate_signing.read_signing_identity(
                self.path, checkout_roots=(), read_text=unreadable
            )
        self.assertIn("cannot read the signing setting", str(caught.exception))


class GitEnvironmentTests(unittest.TestCase):
    """L3: git runs with every repository-local variable dropped, the ceiling too."""

    def test_the_dropped_set_is_pinned(self) -> None:
        self.assertEqual(swgate_signing.GIT_LOCAL_VARIABLES, _EXPECTED_DROPPED)

    def test_every_local_variable_is_dropped_and_the_rest_kept(self) -> None:
        environ = {name: "x" for name in _EXPECTED_DROPPED}
        environ |= {"PATH": "/usr/bin", "GIT_TRACE": "0", "HOME_LIKE": "kept"}
        self.assertEqual(
            swift_gate.git_environment(environ),
            {"PATH": "/usr/bin", "GIT_TRACE": "0", "HOME_LIKE": "kept", "LC_ALL": "C"},
        )

    @unittest.skipUnless(shutil.which("git"), "no git on PATH to ask")
    def test_the_installed_git_names_no_local_variable_beyond_the_set(self) -> None:
        # A newer git that adds a local variable fails here, so the list is updated
        # rather than silently outgrown.
        done = swift_gate.bounded_run.run_bounded(
            ["git", "rev-parse", "--local-env-vars"], timeout=_GIT_TIMEOUT_SECONDS
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        named = frozenset(done.stdout.split())
        self.assertLessEqual(named, swgate_signing.GIT_LOCAL_VARIABLES)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
