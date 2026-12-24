"""Grouped suite: the git rules defined once in swgate_signing, for swift_gate and signed_app.

The environment git runs in, git's own words for "no repository here", and the bound on
one git query are each defined once, in the signing module both tools import, so the two
tools' checks cannot drift apart. ``git`` is a recording fake throughout.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from _fixtures import NOT_A_REPO
from test_signing import FakeTool

import swgate_signing
import swift_gate
from swgate_model import SigningConfigError

#: git's words outside every repository at a file system boundary.
AT_A_MOUNT = (
    "fatal: not a git repository (or any parent up to mount point /invented)\n"
    "Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set)."
)
#: A ``.git`` file naming a folder that is gone: a broken checkout, not no checkout.
BROKEN_GIT_FILE = "fatal: not a git repository: /invented/.git/worktrees/gone"


class DefinedOnceTests(unittest.TestCase):
    """swift_gate's front module re-exports the signing module's rules, not copies."""

    def test_the_environment_and_the_bound_are_the_signing_module_s(self) -> None:
        self.assertIs(swift_gate.git_environment, swgate_signing.git_environment)
        self.assertEqual(
            swift_gate.GIT_TIMEOUT_SECONDS, swgate_signing.GIT_TIMEOUT_SECONDS
        )


class NotARepositoryTests(unittest.TestCase):
    """is_not_a_repository: only git's two "outside every repository" messages."""

    def test_git_s_two_messages_for_no_repository_match(self) -> None:
        for stderr in (NOT_A_REPO, AT_A_MOUNT):
            with self.subTest(stderr=stderr):
                self.assertTrue(swgate_signing.is_not_a_repository(stderr))

    def test_a_broken_git_file_and_other_failures_do_not(self) -> None:
        for stderr in (BROKEN_GIT_FILE, "fatal: not a git repository", "", "boom"):
            with self.subTest(stderr=stderr):
                self.assertFalse(swgate_signing.is_not_a_repository(stderr))

    def test_a_broken_git_file_is_refused_not_read_as_no_checkout(self) -> None:
        # The loose match once took this for "outside every repository", so the
        # outside-every-checkout check passed for a checkout git could not read.
        git = FakeTool([("--show-toplevel", 128, "", BROKEN_GIT_FILE)])
        with self.assertRaises(SigningConfigError):
            swgate_signing.checkout_roots(Path("."), git, timeout=5.0)

    def test_at_a_mount_point_is_no_checkout(self) -> None:
        git = FakeTool([("--show-toplevel", 128, "", AT_A_MOUNT)])
        self.assertEqual(swgate_signing.checkout_roots(Path("."), git, timeout=5.0), ())


if __name__ == "__main__":
    unittest.main()
