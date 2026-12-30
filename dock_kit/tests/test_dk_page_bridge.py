"""Tests for the Windows Dock PageApp Python bridge (`dk_page_bridge` + `dk_page_actions`)."""

from __future__ import annotations

import errno
import io
import json
import os
import stat
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts src/ and sibling utilities on sys.path
from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
import dk_handoff  # noqa: E402
import dk_history  # noqa: E402
import dk_manifest  # noqa: E402
import dk_page_actions  # noqa: E402
import dk_page_bridge  # noqa: E402
import dk_running  # noqa: E402
import dk_settings_values  # noqa: E402
import dk_spool  # noqa: E402
import dk_stop  # noqa: E402


def _make_png(width: int, height: int) -> bytes:
    """Build a minimal valid PNG header with an IHDR chunk."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + ihdr_data
        + b"\x00\x00\x00\x00"
    )


def _rich_manifest(root: Path) -> tuple[Path, dk_manifest.Manifest]:
    """Create a rich manifest with settings, secrets, toml_switches, cover, pictures, global."""
    tool_dir = root / "tool" / "dock"
    tool_dir.mkdir(parents=True, exist_ok=True)
    write_icons(tool_dir)
    doc = dict(phase2_document())
    app_sec = dict(doc["app"])  # type: ignore[call-overload]
    app_sec["cover"] = {
        "files": ["cover.png", "cover.jpg"],
        "embedded": False,
        "show_on_finished": True,
        "show_squareness": True,
    }
    doc["app"] = app_sec
    doc["media"] = {"before": "images.before", "after": "images.after"}
    actions = dict(doc["actions"])  # type: ignore[call-overload]
    run_action = dict(actions["run"])
    run_action["command"] = ["{python}", "./tool.py", "{settings}", "{item}"]
    run_action["pictures"] = [
        {"label": "Current", "files": ["cover.png"], "action": "undo"}
    ]
    actions["run"] = run_action
    actions["doctor"] = {
        "label": "Doctor",
        "scope": "global",
        "command": ["{python}", "./tool.py", "--doctor"],
        "timeout_seconds": 60,
        "summary": {"pattern": "ok", "sums": {}, "template": "ok"},
    }
    doc["actions"] = actions
    doc["settings"] = [
        {
            "key": "dry_run",
            "label": "Dry Run",
            "group": "General",
            "kind": "switch",
            "args": {"flag": "--dry-run"},
        },
        {
            "key": "limit",
            "label": "Limit",
            "group": "Advanced",
            "kind": "number",
            "min": 1,
            "max": 100,
            "integer": True,
            "args": {"option": "--limit"},
        },
    ]
    doc["collapsed_groups"] = ["Advanced"]
    doc["secrets"] = [
        {
            "id": "api_token",
            "label": "API Token",
            "target": "~/.config/demo/config.toml",
            "format": "toml_key",
            "section": "auth",
            "key": "token",
        }
    ]
    doc["toml_switches"] = [
        {
            "id": "auto_backup",
            "label": "Auto Backup",
            "group": "Safety",
            "help": "Back up files before editing.",
            "target": "~/.config/demo/config.toml",
            "section": "safety",
            "key": "backup",
            "default": False,
        },
        {
            "id": "strict_mode",
            "label": "Strict Mode",
            "group": "Safety",
            "help": "Fail on warnings.",
            "target": "~/.config/demo/config.toml",
            "section": "safety.checks",
            "key": "strict",
            "default": True,
        },
    ]
    manifest_path = tool_dir / "manifest.json"
    manifest_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    return manifest_path, dk_manifest.load_manifest(manifest_path)


class RequestReaderTest(unittest.TestCase):
    """O_BINARY request reading and error handling."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_reads_valid_json_with_crlf_via_o_binary(self) -> None:
        req = self.tmp / "req.json"
        req.write_bytes(
            b'{\r\n  "allowed": true,\r\n  "note": "line1\\r\\nline2"\r\n}\r\n'
        )
        body = dk_page_bridge.read_request_file(req)
        self.assertEqual(body, {"allowed": True, "note": "line1\r\nline2"})

    def test_rejects_missing_dir_oversized_bad_json_and_non_object(self) -> None:
        with self.assertRaises(dk_page_actions.BadRequest):
            dk_page_bridge.read_request_file(self.tmp / "missing.json")
        with self.assertRaises(dk_page_actions.BadRequest):
            dk_page_bridge.read_request_file(self.tmp)

        big = self.tmp / "big.json"
        big.write_bytes(b" " * (dk_page_bridge.MAX_REQUEST_BYTES + 10))
        with self.assertRaises(dk_page_actions.BadRequest):
            dk_page_bridge.read_request_file(big)

        bad_json = self.tmp / "bad.json"
        bad_json.write_bytes(b"{not-json")
        with self.assertRaises(dk_page_actions.BadRequest):
            dk_page_bridge.read_request_file(bad_json)

        arr = self.tmp / "arr.json"
        arr.write_bytes(b"[1, 2, 3]")
        with self.assertRaises(dk_page_actions.BadRequest):
            dk_page_bridge.read_request_file(arr)


class BridgeActionsTest(unittest.TestCase):
    """All 10 PageApp bridge actions end-to-end."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.manifest_path, self.manifest = _rich_manifest(self.tmp)
        self.entry = self.tmp / "tool" / "dock" / "dock.py"
        self.entry.write_text("# entry\n", encoding="utf-8", newline="\n")
        self.spawned: list[Path] = []

    def _ctx(
        self, *, stop_seams: dk_stop.StopSeams | None = None
    ) -> dk_page_actions.BridgeContext:
        return dk_page_actions.BridgeContext(
            manifest=self.manifest,
            state=self.state,
            entry=self.entry,
            home=self.home,
            spawn_drainer=lambda entry: self.spawned.append(entry),
            stop_seams=stop_seams,
        )

    def test_get_manifest_ui_returns_metadata_without_secret_values(self) -> None:
        cfg = self.home / ".config" / "demo" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(
            '[auth]\ntoken = "SUPER_SECRET_DO_NOT_LEAK"\n[safety]\nbackup = true\n',
            encoding="utf-8",
            newline="\n",
        )
        reply = dk_page_actions.dispatch("get-manifest-ui", {}, self._ctx())
        self.assertEqual(reply["schema"], 1)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["name"], self.manifest.name)
        self.assertIn("display_name", reply)
        self.assertEqual(reply["collapsed_groups"], ["Advanced"])
        self.assertTrue(reply["notifications_allowed"])
        self.assertEqual(
            reply["toml_switch_values"],
            {"auto_backup": True, "strict_mode": True},
        )
        serialized = json.dumps(reply)
        self.assertNotIn("SUPER_SECRET_DO_NOT_LEAK", serialized)
        raw_globals = reply["global_actions"]
        assert isinstance(raw_globals, list)
        global_names = [a["name"] for a in raw_globals]
        self.assertEqual(global_names, ["doctor"])

    def test_get_status_with_selected_job_record_cover_pictures_and_media(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        (album / "cover.png").write_bytes(_make_png(400, 400))
        (album / "before.png").write_bytes(_make_png(200, 200))
        (album / "after.png").write_bytes(_make_png(300, 300))
        rec_dir = album / ".run"
        rec_dir.mkdir()
        record_data = {
            "schema": 1,
            "tracks": [],
            "images": {"before": "before.png", "after": "after.png"},
        }
        (rec_dir / "record.json").write_text(
            json.dumps(record_data), encoding="utf-8", newline="\n"
        )
        job_id = "00000000000000001000-abcdef01"
        dk_history.append(
            self.state,
            dk_history.Record(
                job_id=job_id,
                item=str(album),
                exit_code=0,
                summary="done",
                started="2026-01-01T00:00:00Z",
                ended="2026-01-01T00:00:01Z",
                action="run",
                record=".run/record.json",
            ),
        )
        reply = dk_page_actions.dispatch(
            "get-status", {"selected_job_id": job_id, "rows": 20}, self._ctx()
        )
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["selected_record"], record_data)
        cover_preview = reply["cover_preview"]
        assert isinstance(cover_preview, dict)
        self.assertEqual(cover_preview["width"], 400)
        self.assertTrue(cover_preview["square"])
        pics = reply["picture_previews"]
        assert isinstance(pics, list)
        self.assertEqual(len(pics), 1)
        self.assertEqual(pics[0]["label"], "Current")
        media = reply["media_previews"]
        assert isinstance(media, dict)
        self.assertEqual(media["before"]["width"], 200)
        self.assertEqual(media["after"]["width"], 300)

    def test_enqueue_and_remove_and_run_global(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        reply = dk_page_actions.dispatch(
            "enqueue", {"paths": [str(album)]}, self._ctx()
        )
        self.assertTrue(reply["ok"])
        job_ids = reply["job_ids"]
        assert isinstance(job_ids, list) and len(job_ids) == 1
        self.assertEqual(self.spawned, [self.entry])

        rem = dk_page_actions.dispatch("remove", {"job_id": job_ids[0]}, self._ctx())
        self.assertTrue(rem["ok"])
        self.assertTrue(rem["removed"])

        rem_again = dk_page_actions.dispatch(
            "remove", {"job_id": job_ids[0]}, self._ctx()
        )
        self.assertTrue(rem_again["ok"])
        self.assertFalse(rem_again["removed"])

        glob = dk_page_actions.dispatch("run-global", {"action": "doctor"}, self._ctx())
        self.assertTrue(glob["ok"])
        self.assertIn("job_id", glob)
        self.assertEqual(len(self.spawned), 2)

        bad_glob = dk_page_actions.dispatch(
            "run-global", {"action": "run"}, self._ctx()
        )
        self.assertFalse(bad_glob["ok"])

        bad_enq = dk_page_actions.dispatch("enqueue", {"paths": []}, self._ctx())
        self.assertFalse(bad_enq["ok"])

    def test_stop_running_job_and_refusal(self) -> None:
        job_id = "00000000000000001001-abcdef02"
        # No running job -> ok: False
        no_run = dk_page_actions.dispatch("stop", {}, self._ctx())
        self.assertFalse(no_run["ok"])

        # Set up claimed job + running.json + fake stop seams
        (self.state / "running").mkdir(parents=True, exist_ok=True)
        (self.state / "running" / f"{job_id}.json").write_text(
            json.dumps({"item": str(self.tmp), "action": "run"}),
            encoding="utf-8",
            newline="\n",
        )
        dk_running.write(
            self.state,
            dk_running.Running(
                job_id=job_id,
                item=str(self.tmp),
                action="run",
                pgid=9999,
                drainer_pid=8888,
                started="2026-01-01T00:00:00Z",
                progress=None,
            ),
        )
        fake_stop = dk_stop.StopSeams(
            killpg=lambda _pgid, _sig: None,
            group_alive=lambda _pgid: False,
            pid_alive=lambda _pid: True,
            lock_held=lambda _state: True,
            sleep=lambda _s: None,
            monotonic=lambda: 0.0,
            win_graceful_stop=lambda _pid: True,
            win_force_kill=lambda _pid: True,
        )
        stopped = dk_page_actions.dispatch("stop", {}, self._ctx(stop_seams=fake_stop))
        self.assertTrue(stopped["ok"])
        self.assertEqual(stopped["result"], dk_stop.STOPPED)
        self.assertEqual(stopped["job_id"], job_id)

    def test_forget_single_and_all(self) -> None:
        id1 = "00000000000000001000-00000001"
        id2 = "00000000000000001001-00000002"
        for jid in (id1, id2):
            dk_history.append(
                self.state,
                dk_history.Record(
                    job_id=jid,
                    item=str(self.tmp / jid),
                    exit_code=0,
                    summary="ok",
                    started="2026-01-01T00:00:00Z",
                    ended="2026-01-01T00:00:01Z",
                ),
            )
        r1 = dk_page_actions.dispatch("forget", {"job_id": id1}, self._ctx())
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["removed"], 1)

        r2 = dk_page_actions.dispatch("forget", {"all": True}, self._ctx())
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["removed"], 1)

        bad = dk_page_actions.dispatch("forget", {"job_id": "bad"}, self._ctx())
        self.assertFalse(bad["ok"])

    def test_save_settings_validates_and_writes(self) -> None:
        ok = dk_page_actions.dispatch(
            "save-settings", {"values": {"dry_run": True, "limit": 25}}, self._ctx()
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(
            dk_settings_values.read_values(self.state),
            {"dry_run": True, "limit": 25},
        )
        bad = dk_page_actions.dispatch(
            "save-settings", {"values": {"limit": 999}}, self._ctx()
        )
        self.assertFalse(bad["ok"])

    def test_save_toml_switches_preserves_comments_and_siblings(self) -> None:
        cfg = self.home / ".config" / "demo" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(
            '# Top comment\n[auth]\ntoken = "keep-me"\n\n[safety]\nbackup = false  # inline\nother = 42\n',
            encoding="utf-8",
            newline="\n",
        )
        reply = dk_page_actions.dispatch(
            "save-toml-switches",
            {"values": {"auto_backup": True, "strict_mode": False}},
            self._ctx(),
        )
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["values"], {"auto_backup": True, "strict_mode": False})
        text = cfg.read_text(encoding="utf-8")
        self.assertIn("# Top comment", text)
        self.assertIn('token = "keep-me"', text)
        self.assertIn("other = 42", text)
        self.assertIn("backup = true", text)
        self.assertIn("[safety.checks]", text)
        self.assertIn("strict = false", text)

        bad_type = dk_page_actions.dispatch(
            "save-toml-switches", {"values": {"auto_backup": "yes"}}, self._ctx()
        )
        self.assertFalse(bad_type["ok"])
        bad_id = dk_page_actions.dispatch(
            "save-toml-switches", {"values": {"unknown": True}}, self._ctx()
        )
        self.assertFalse(bad_id["ok"])

    def test_set_notifications_writes_json_and_validates(self) -> None:
        reply = dk_page_actions.dispatch(
            "set-notifications", {"allowed": False}, self._ctx()
        )
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["allowed"])
        saved = json.loads(
            (self.state / dk_handoff.NOTIFICATIONS_FILE).read_text(encoding="utf-8")
        )
        self.assertEqual(saved, {"allowed": False})

        bad = dk_page_actions.dispatch(
            "set-notifications", {"allowed": "nope"}, self._ctx()
        )
        self.assertFalse(bad["ok"])

    def test_cli_main_prints_schema_one_envelope(self) -> None:
        req = self.tmp / "req.json"
        req.write_text(json.dumps({"allowed": True}), encoding="utf-8", newline="\n")
        out = io.StringIO()
        with (
            mock.patch.object(sys, "stdout", out),
            mock.patch.object(dk_spool, "state_dir", return_value=self.state),
        ):
            code = dk_page_bridge.main(
                [
                    "--manifest",
                    str(self.manifest_path),
                    "--entry",
                    str(self.entry),
                    "--action",
                    "set-notifications",
                    "--request",
                    str(req),
                ]
            )
        self.assertEqual(code, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["schema"], 1)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["allowed"])

    def test_cli_main_error_and_request_link_and_non_regular(self) -> None:
        req = self.tmp / "req.json"
        req.write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch("atomic_write.is_link_like", return_value=True):
            with self.assertRaises(dk_page_actions.BadRequest):
                dk_page_bridge.read_request_file(req)
        with mock.patch.object(os, "open", side_effect=OSError(errno.EACCES, "denied")):
            with self.assertRaisesRegex(
                dk_page_actions.BadRequest, "cannot open request file: denied"
            ):
                dk_page_bridge.read_request_file(req)
        fake_stat = mock.MagicMock(st_mode=stat.S_IFIFO)
        with mock.patch.object(os, "fstat", return_value=fake_stat):
            with self.assertRaises(dk_page_actions.BadRequest):
                dk_page_bridge.read_request_file(req)
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            code = dk_page_bridge.main(
                [
                    "--manifest",
                    str(self.tmp / "missing.json"),
                    "--entry",
                    str(self.entry),
                    "--action",
                    "get-status",
                    "--request",
                    str(req),
                ]
            )
        self.assertEqual(code, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["schema"], 1)
        self.assertFalse(parsed["ok"])
        self.assertIn("error", parsed)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
