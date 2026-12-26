"""dk_roles: the interpreter roles install-app records, and the CLI drain that reads them.

Every state folder is a temporary one; the drain runs fake seams (``_dk_seams``), so no
tool starts and no notification is posted.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
from _dk_seams import FAKE_PYTHON, FakeNotifier, FakeTool, fake_seams  # noqa: E402
from _dk_state import StateCase  # noqa: E402
from test_dk_cli import CliCase  # noqa: E402 - the CLI case: a home and fakes
import dk_roles  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

_SYNC = "/opt/invented/sync/bin/python"


class WriteReadTest(StateCase):
    """write_roles and read_roles round-trip, atomically and privately."""

    def test_absent_reads_as_no_roles(self) -> None:
        self.assertEqual(dk_roles.read_roles(self.state), {})

    def test_round_trip(self) -> None:
        self.state.mkdir()
        dk_roles.write_roles(self.state, {"sync": _SYNC})
        self.assertEqual(dk_roles.read_roles(self.state), {"sync": _SYNC})

    def test_written_private_and_sorted(self) -> None:
        self.state.mkdir()
        dk_roles.write_roles(self.state, {"zeta": "/z/python", "alpha": "/a/python"})
        path = self.state / dk_roles.ROLES_FILE
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(
            list(json.loads(path.read_text(encoding="utf-8"))), ["alpha", "zeta"]
        )

    def test_a_rewrite_replaces_the_file(self) -> None:
        self.state.mkdir()
        dk_roles.write_roles(self.state, {"sync": _SYNC})
        dk_roles.write_roles(self.state, {})
        self.assertEqual(dk_roles.read_roles(self.state), {})

    def test_write_refuses_a_bad_role(self) -> None:
        self.state.mkdir()
        for roles in ({"": _SYNC}, {"Sync": _SYNC}, {"sync": "relative/python"}):
            with self.subTest(roles=roles), self.assertRaises(dk_roles.RolesError):
                dk_roles.write_roles(self.state, roles)
        self.assertFalse((self.state / dk_roles.ROLES_FILE).exists())


class MalformedTest(StateCase):
    """A roles file that is not a role-to-absolute-path object is refused, by reason."""

    def write_raw(self, data: bytes) -> None:
        self.state.mkdir(exist_ok=True)
        (self.state / dk_roles.ROLES_FILE).write_bytes(data)

    def refused(self) -> str:
        with self.assertRaises(dk_roles.RolesError) as caught:
            dk_roles.read_roles(self.state)
        return str(caught.exception)

    def test_each_malformed_document(self) -> None:
        cases = {
            b"not json": "not JSON",
            b"\xff\xfe": "not JSON",
            b"[1]": "not a JSON object",
            b'{"sync": 3}': "absolute path",
            b'{"sync": "python"}': "absolute path",
            b'{"sync": "/a\\u0000b"}': "absolute path",
            b'{"": "/a/python"}': "not a role",
            b'{"Two Words": "/a/python"}': "not a role",
            b"[" * 50_000: "not JSON",
        }
        for data, reason in cases.items():
            with self.subTest(data=data[:20]):
                self.write_raw(data)
                self.assertIn(reason, self.refused())

    def test_an_oversized_file_is_refused(self) -> None:
        self.write_raw(b" " * (dk_roles.MAX_ROLES_BYTES + 1))
        self.assertIn("cannot be read", self.refused())

    @unittest.skipIf(sys.platform == "win32", "symlinks need privileges on Windows")
    def test_a_link_is_refused(self) -> None:
        self.state.mkdir()
        target = self.home / "elsewhere.json"
        target.write_text(json.dumps({"sync": _SYNC}), encoding="utf-8", newline="\n")
        os.symlink(target, self.state / dk_roles.ROLES_FILE)
        self.assertIn("cannot be read", self.refused())


class CliDrainRolesTest(CliCase):
    """The CLI drain passes the recorded roles to the drainer as ``roles=``."""

    def setUp(self) -> None:
        super().setUp()
        tool_dir = self.manifest_path.parent
        write_icons(tool_dir)
        self.manifest_path.write_text(
            json.dumps(phase2_document()), encoding="utf-8", newline="\n"
        )
        self.state_dir = dk_spool.state_dir("lyricstool", self.home)

    def drain_sync(self) -> int:
        """Queue one album for the sync action and drain it."""
        album = self.item("Album")
        return self.run_cli(
            "--mode", "enqueue-and-drain", "--action", "sync", "--items", str(album)
        )

    def test_a_recorded_role_fills_its_placeholder(self) -> None:
        self.state_dir.mkdir(parents=True)
        dk_roles.write_roles(self.state_dir, {"sync": _SYNC})
        self.assertEqual(self.drain_sync(), 0)
        ((argv, _timeout),) = self.tool.calls
        self.assertEqual(argv[0], _SYNC)

    def test_without_the_file_the_role_job_fails_alone(self) -> None:
        self.assertEqual(self.drain_sync(), 1)
        self.assertEqual(self.tool.calls, [])
        (record,) = self.history()
        self.assertEqual(record.summary, "could not run: missing interpreter")

    def test_a_malformed_file_is_reported_and_ignored(self) -> None:
        self.state_dir.mkdir(parents=True)
        (self.state_dir / dk_roles.ROLES_FILE).write_text(
            "[]", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.drain_sync(), 1)
        self.assertIn(f"ignored {dk_roles.ROLES_FILE}", self.err)
        self.assertEqual(
            self.history()[0].summary,
            "could not run: missing interpreter (roles.json unreadable)",
        )

    def test_the_default_role_stays_this_interpreter(self) -> None:
        seams = fake_seams(FakeTool(), FakeNotifier())
        album = self.item("Album")
        self.run_cli("--mode", "enqueue-and-drain", "--items", str(album), seams=seams)
        tool = seams.run_item
        assert isinstance(tool, FakeTool)
        ((argv, _timeout),) = tool.calls
        self.assertEqual(argv[0], sys.executable)
        self.assertNotEqual(argv[0], FAKE_PYTHON)


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
