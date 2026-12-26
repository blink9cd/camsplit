"""Grouped suite: a ``--scratch-path`` the user gave is judged, never followed or chmodded.

The default base sits in the shared temp dir, so it is created or tightened to 0700. A
base the user names is the user's own folder: a link there is refused, never resolved
first (a resolved link would hand the chmod and the build to its target), an existing
one is accepted only as found safe, and one in a folder anyone may rename entries in
is refused.
"""

from __future__ import annotations

import io
import stat
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import test_cli
from _fixtures import StagedRunner, another_uid, owned_as

import swgate_scratch
import swgate_stages
import swift_gate

_OPEN_MODE = 0o777
_SHARED_READ_MODE = 0o755
_STICKY_OPEN_MODE = 0o1777


def _mode(path: Path) -> int:
    """*path*'s permission bits, the sticky bit included, without following a link."""
    return stat.S_IMODE(path.lstat().st_mode)


@unittest.skipIf(sys.platform == "win32", "a POSIX mode and uid are under test")
class GivenBaseTests(test_cli._CliCase):
    """A user-given base through main(): created 0700, or accepted as found, or refused."""

    def gate_with(self, base: Path) -> tuple[int, str, StagedRunner]:
        """Run main with *base* as ``--scratch-path``; the code, stdout and the runner."""
        runner = StagedRunner()
        code, out, _ = self.main(["--scratch-path", str(base)], runner)
        return code, out, runner

    def assert_refused(self, code: int, out: str, runner: StagedRunner) -> str:
        """The run stopped at the scratch base with exit 2; returns its error line."""
        self.assertEqual(code, 2, out)
        line = test_cli._error_line(out)
        self.assertTrue(
            line.startswith("ERROR: could not secure the scratch directory: "), line
        )
        self.assertNotIn(str(self.root), line)
        self.assertEqual(runner.calls, [])
        return line

    def test_a_linked_scratch_path_is_refused_and_its_target_untouched(self) -> None:
        # M1: resolving the whole path would follow the link to its target, which the
        # base check would then chmod to 0700 and build in.
        target = self.root / "elsewhere"
        target.mkdir(mode=_SHARED_READ_MODE)
        target.chmod(_SHARED_READ_MODE)
        link = self.root / "link"
        link.symlink_to(target, target_is_directory=True)
        code, out, runner = self.gate_with(link)
        self.assert_refused(code, out, runner)
        self.assertEqual(_mode(target), _SHARED_READ_MODE)
        self.assertEqual(list(target.iterdir()), [])

    def test_a_linked_parent_is_followed_to_its_real_folder(self) -> None:
        real = self.root / "real"
        real.mkdir()
        (self.root / "via").symlink_to(real, target_is_directory=True)
        code, out, runner = self.gate_with(self.root / "via" / "scratch")
        self.assertNotEqual(code, 2, out)
        self.assertTrue((real / "scratch").is_dir())
        self.assertNotEqual(runner.calls, [])

    def test_an_absent_given_base_is_created_0700(self) -> None:
        base = self.root / "fresh"
        code, out, runner = self.gate_with(base)
        self.assertNotEqual(code, 2, out)
        self.assertEqual(_mode(base), swgate_scratch.PRIVATE_MODE)
        self.assertNotEqual(runner.calls, [])

    def test_an_existing_safe_given_base_is_used_and_never_chmodded(self) -> None:
        base = self.root / "mine"
        base.mkdir()
        base.chmod(_SHARED_READ_MODE)
        code, out, runner = self.gate_with(base)
        self.assertNotEqual(code, 2, out)
        self.assertEqual(_mode(base), _SHARED_READ_MODE)
        self.assertNotEqual(runner.calls, [])

    def test_a_group_or_other_writable_given_base_is_refused_unchanged(self) -> None:
        for mode in (0o770, 0o707, _OPEN_MODE):
            base = self.root / f"open{mode:o}"
            base.mkdir()
            base.chmod(mode)
            with self.subTest(mode=f"{mode:04o}"):
                line = self.assert_refused(*self.gate_with(base))
                self.assertIn(f"mode {mode:04o}", line)
                self.assertIn("chmod go-w", line)
                self.assertEqual(_mode(base), mode)

    def test_a_given_base_of_another_user_is_refused(self) -> None:
        # Another user stood in for on the base's inode alone, so its parent (the
        # user's own temp dir) passes and the base-uid check is the one that refuses.
        self.base.mkdir()
        with owned_as(self.base, uid=another_uid()):
            line = self.assert_refused(*self.gate_with(self.base))
        self.assertIn("it belongs to another user", line)
        self.assertNotIn("parent folder", line)

    def test_a_given_base_in_a_shared_writable_folder_is_refused(self) -> None:
        shared = self.root / "shared"
        shared.mkdir()
        shared.chmod(_OPEN_MODE)
        base = shared / "scratch"
        line = self.assert_refused(*self.gate_with(base))
        self.assertIn(f"parent folder's mode {_OPEN_MODE:04o}", line)
        self.assertFalse(base.exists())

    def test_a_given_base_in_a_sticky_shared_folder_is_accepted(self) -> None:
        shared = self.root / "sticky"
        shared.mkdir()
        shared.chmod(_STICKY_OPEN_MODE)
        code, out, runner = self.gate_with(shared / "scratch")
        self.assertNotEqual(code, 2, out)
        self.assertNotEqual(runner.calls, [])

    def test_a_file_above_the_given_base_is_create(self) -> None:
        blocker = self.root / "blocker"
        blocker.write_bytes(b"")
        code, out, runner = self.gate_with(blocker / "scratch")
        self.assertEqual(code, 2)
        self.assertIn("could not create the scratch directory", out)
        self.assertEqual(runner.calls, [])

    def test_a_file_at_the_given_base_is_create(self) -> None:
        blocker = self.root / "blocker"
        blocker.write_bytes(b"")
        code, out, runner = self.gate_with(blocker)
        self.assertEqual(code, 2)
        self.assertIn("could not create the scratch directory", out)
        self.assertEqual(runner.calls, [])

    def test_a_link_loop_above_the_given_base_is_exit_2(self) -> None:
        # N2: before Python 3.13 the non-strict resolve raises RuntimeError on a loop;
        # stood in here, the run still ends at the scratch dir, never in a traceback.
        loop = self.root / "loop"
        loop.symlink_to(loop, target_is_directory=True)
        real_resolve = Path.resolve

        def resolve(path: Path, strict: bool = False) -> Path:
            if loop in (path, *path.parents):
                raise RuntimeError("Symlink loop")
            return real_resolve(path, strict=strict)

        with mock.patch.object(Path, "resolve", autospec=True, side_effect=resolve):
            code, out, runner = self.gate_with(loop / "inner" / "scratch")
        self.assertEqual(code, 2, out)
        self.assertIn("could not create the scratch directory", out)
        self.assertEqual(runner.calls, [])


@unittest.skipIf(sys.platform == "win32", "a POSIX mode and uid are under test")
class DefaultBaseTests(test_cli._CliCase):
    """The default base, with no ``--scratch-path``, is still made the user's alone."""

    def test_the_default_base_is_tightened_to_0700(self) -> None:
        base = self.root / "tmp" / "swift_gate"
        base.mkdir(parents=True)
        base.chmod(_OPEN_MODE)
        runner = StagedRunner()
        argv = ["--path", str(self.root)]
        with (
            mock.patch.object(swift_gate, "_run_swift", runner),
            mock.patch.object(swift_gate, "locate_swift", return_value="swift"),
            mock.patch.object(swift_gate, "default_scratch_base", return_value=base),
            redirect_stdout(io.StringIO()),
        ):
            code = swift_gate.main(argv)
        self.assertNotEqual(code, 2)
        self.assertEqual(_mode(base), swgate_scratch.PRIVATE_MODE)

    def test_a_link_at_the_default_base_is_refused(self) -> None:
        target = self.root / "elsewhere"
        target.mkdir()
        base = self.root / "swift_gate"
        base.symlink_to(target, target_is_directory=True)
        scratch = swgate_stages.scratch_for(self.pkg, base)
        with self.assertRaises(swgate_stages.ScratchError) as caught:
            swgate_stages.prepare_scratch(scratch, base)
        self.assertEqual(caught.exception.action, "secure")


class PortableScratchTests(unittest.TestCase):
    """Platform-independent error wrapping in scratch_for, canonical_base, and prepare_scratch."""

    def test_prepare_scratch_rejects_a_non_child(self) -> None:
        base = Path("base")
        with self.assertRaises(ValueError):
            swgate_scratch.prepare_scratch(Path("other") / "pkg", base)

    def test_prepare_scratch_rejects_mismatched_package_key(self) -> None:
        base = Path("base")
        with self.assertRaises(ValueError):
            swgate_scratch.prepare_scratch(base / "wrong_name", base, package_key="pkg")

    def test_scratch_for_wraps_resolve_errors(self) -> None:
        for exc in (OSError("boom"), RuntimeError("loop")):
            with (
                self.subTest(exc=type(exc).__name__),
                mock.patch.object(Path, "resolve", side_effect=exc),
                self.assertRaises(swgate_scratch.ScratchError) as caught,
            ):
                swgate_scratch.scratch_for(Path("pkg"), Path("base"))
            self.assertEqual(caught.exception.action, "create")

    def test_canonical_base_keeps_absolute_path_when_resolve_fails(self) -> None:
        base = Path("rel") / "swift_gate"
        with mock.patch.object(Path, "resolve", side_effect=RuntimeError("loop")):
            got = swgate_scratch.canonical_base(base)
        self.assertEqual(got.name, "swift_gate")
        self.assertTrue(got.is_absolute())


class HelpTests(unittest.TestCase):
    """--help says what a given base must be."""

    def test_help_names_the_given_base_rules(self) -> None:
        text = " ".join(swift_gate.build_parser().format_help().split())
        self.assertIn("never chmodded", text)
        self.assertIn("group or others", text)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
