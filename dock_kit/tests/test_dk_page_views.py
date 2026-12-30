"""Tests for PageApp bridge view helpers (`dk_page_views`) and action edge cases."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts src/ and sibling utilities on sys.path
from test_dk_page_bridge import _rich_manifest  # noqa: E402
import atomic_write  # noqa: E402
import dk_cover  # noqa: E402
import dk_handoff  # noqa: E402
import dk_page_actions  # noqa: E402
import dk_page_bridge  # noqa: E402
import dk_page_views  # noqa: E402
import dk_running  # noqa: E402
import dk_settings_values  # noqa: E402
import dk_stop  # noqa: E402
from dk_toml_switches import TomlSwitchSpec  # noqa: E402


class PageViewsHelpersTest(unittest.TestCase):
    """Notifications, TOML switch helpers, and selected-job preview edge cases."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()

    def test_notifications_allowed_variants(self) -> None:
        self.assertTrue(dk_page_views.notifications_allowed(self.state))
        path = self.state / dk_handoff.NOTIFICATIONS_FILE
        path.write_text(json.dumps({"allowed": False}), encoding="utf-8", newline="\n")
        self.assertFalse(dk_page_views.notifications_allowed(self.state))
        path.write_text("{corrupt", encoding="utf-8", newline="\n")
        self.assertFalse(dk_page_views.notifications_allowed(self.state))

    def test_resolve_home_target_escape_and_symlink(self) -> None:
        with self.assertRaises(ValueError):
            dk_page_views.resolve_home_target(self.home, "~/../outside.toml")

        cfg_dir = self.home / ".config"
        cfg_dir.mkdir()
        # Non-existent leaf under plain existing parent succeeds.
        resolved = dk_page_views.resolve_home_target(self.home, "~/.config/a.toml")
        self.assertEqual(resolved, cfg_dir / "a.toml")

        # Windows NTFS directory junction (reparse point, not S_ISLNK) is refused.
        real_lstat = Path.lstat

        def fake_lstat(path_self: Path) -> object:
            if path_self == cfg_dir:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFDIR,
                    st_file_attributes=atomic_write.REPARSE_POINT,
                )
            return real_lstat(path_self)

        with mock.patch.object(Path, "lstat", fake_lstat):
            with self.assertRaises(ValueError):
                dk_page_views.resolve_home_target(self.home, "~/.config/a.toml")

    def test_read_toml_switch_fallbacks(self) -> None:
        spec = TomlSwitchSpec(
            id="s1",
            label="S1",
            group="G",
            help="H",
            target="~/.config/t.toml",
            section="a.b",
            key="flag",
            default=True,
        )
        # Missing file -> default
        self.assertTrue(dk_page_views.read_toml_switch(spec, self.home))
        cfg = self.home / ".config" / "t.toml"
        cfg.parent.mkdir(parents=True)
        # Non-dict intermediate section -> default
        cfg.write_text("a = 123\n", encoding="utf-8", newline="\n")
        self.assertTrue(dk_page_views.read_toml_switch(spec, self.home))
        # Missing or non-bool key -> default
        cfg.write_text('[a.b]\nflag = "yes"\n', encoding="utf-8", newline="\n")
        self.assertTrue(dk_page_views.read_toml_switch(spec, self.home))

    def test_upsert_toml_bool_insert_append_and_newlines(self) -> None:
        # Insert into existing section followed by another section
        text = "[sec1]\nother = 1\n[sec2]\nx = 2\n"
        updated = dk_page_views.upsert_toml_bool(text, "sec1", "flag", True)
        self.assertIn("other = 1\nflag = true\n[sec2]\n", updated)

        # Insert into existing section at EOF without trailing newline
        text2 = "[sec1]\nother = 1"
        updated2 = dk_page_views.upsert_toml_bool(text2, "sec1", "flag", False)
        self.assertEqual(updated2, "[sec1]\nother = 1\nflag = false\n")

        # Append new section to content without trailing newline
        updated3 = dk_page_views.upsert_toml_bool("[other]\nx = 1", "sec", "k", True)
        self.assertEqual(updated3, "[other]\nx = 1\n\n[sec]\nk = true\n")

        # Append new section to content already ending with blank line
        updated4 = dk_page_views.upsert_toml_bool(
            "[other]\nx = 1\n\n", "sec", "k", False
        )
        self.assertEqual(updated4, "[other]\nx = 1\n\n[sec]\nk = false\n")

        # Empty file
        self.assertEqual(
            dk_page_views.upsert_toml_bool("", "sec", "k", True),
            "[sec]\nk = true\n",
        )

    def test_upsert_toml_bool_array_of_tables_boundary(self) -> None:
        text = "[[before]]\nx = 1\n[sec1]\nother = 1\n  [[after]]\nflag = false\n"
        updated = dk_page_views.upsert_toml_bool(text, "sec1", "flag", True)
        self.assertEqual(
            updated,
            "[[before]]\nx = 1\n[sec1]\nother = 1\nflag = true\n  [[after]]\nflag = false\n",
        )

    def test_load_record_and_preview_pass_unresolved_leaf(self) -> None:
        resolved_base = self.tmp.resolve()
        link_rec = resolved_base / "link.json"
        real_rec = resolved_base / "real.json"
        link_img = resolved_base / "link.png"
        real_img = resolved_base / "real.png"
        real_resolve = Path.resolve

        def fake_resolve(path_self: Path, strict: bool = False) -> Path:
            if path_self == link_rec:
                return real_rec
            if path_self == link_img:
                return real_img
            return real_resolve(path_self, strict=strict)

        seen_paths: list[Path] = []

        def fake_read(path: Path, *, max_bytes: int) -> object:
            seen_paths.append(path)
            return types.SimpleNamespace(data=b'{"ok": 1}')

        def fake_preview(path: Path) -> dict[str, object]:
            seen_paths.append(path)
            return {"width": 1}

        with (
            mock.patch.object(Path, "resolve", fake_resolve),
            mock.patch.object(atomic_write, "read_bytes_nofollow", fake_read),
            mock.patch.object(dk_cover, "load_picture_preview", fake_preview),
        ):
            rec = dk_page_views._load_job_record(
                {"item": str(self.tmp), "record": "link.json"}
            )
            prev = dk_page_views._safe_relative_preview(self.tmp, "link.png")
        self.assertEqual(rec, {"ok": 1})
        self.assertEqual(prev, {"width": 1})
        self.assertEqual(seen_paths, [link_rec, link_img])

    def test_selected_job_helpers_and_containment(self) -> None:
        _, manifest = _rich_manifest(self.tmp)
        running_row = {"job_id": "j-run", "item": "", "action": "run"}
        status_doc: dict[str, object] = {
            "running": running_row,
            "history": [
                {"job_id": "j-other", "item": "", "action": "run"},
                {"job_id": "j-hit", "item": "", "action": "run"},
            ],
        }
        self.assertEqual(dk_page_views._find_job_row(status_doc, "j-run"), running_row)
        self.assertEqual(
            dk_page_views._find_job_row(status_doc, "j-hit"),
            {"job_id": "j-hit", "item": "", "action": "run"},
        )
        self.assertIsNone(dk_page_views._find_job_row(status_doc, "j-missing"))
        self.assertIsNone(
            dk_page_views._find_job_row({"running": None, "history": None}, "x")
        )

        # _item_folder for empty, regular file, and missing path
        self.assertIsNone(dk_page_views._item_folder(""))
        sample_file = self.tmp / "track.mp3"
        sample_file.write_bytes(b"ID3")
        self.assertEqual(dk_page_views._item_folder(str(sample_file)), self.tmp)
        self.assertIsNone(dk_page_views._item_folder(str(self.tmp / "missing")))

        # _load_job_record edge cases
        self.assertIsNone(dk_page_views._load_job_record({"item": str(self.tmp)}))
        self.assertIsNone(
            dk_page_views._load_job_record(
                {"item": str(self.tmp / "missing"), "record": "rec.json"}
            )
        )
        bad_rec = self.tmp / "rec.json"
        bad_rec.write_text("[1, 2]", encoding="utf-8", newline="\n")
        self.assertIsNone(
            dk_page_views._load_job_record(
                {
                    "item": str(self.tmp),
                    "record": "rec.json",
                    "record_base": str(self.tmp),
                }
            )
        )
        bad_rec.write_text("{corrupt", encoding="utf-8", newline="\n")
        self.assertIsNone(
            dk_page_views._load_job_record(
                {"item": str(self.tmp), "record": "rec.json"}
            )
        )
        with mock.patch.object(Path, "is_relative_to", return_value=False):
            self.assertIsNone(
                dk_page_views._load_job_record(
                    {"item": str(self.tmp), "record": "rec.json"}
                )
            )

        # _dotted_string non-mapping branch
        self.assertIsNone(dk_page_views._dotted_string({"a": 5}, "a.b"))

        # _safe_relative_preview traversal, escape, and OSError
        self.assertIsNone(
            dk_page_views._safe_relative_preview(self.tmp, "../escape.png")
        )
        with mock.patch.object(Path, "is_relative_to", return_value=False):
            self.assertIsNone(dk_page_views._safe_relative_preview(self.tmp, "ok.png"))
        with mock.patch.object(Path, "resolve", side_effect=OSError("boom")):
            self.assertIsNone(dk_page_views._safe_relative_preview(self.tmp, "ok.png"))

        # attach_selected_details: missing job, missing pictures, missing media images
        missing = dk_page_views.attach_selected_details(status_doc, "nope", manifest)
        self.assertIsNone(missing["selected_record"])
        self.assertEqual(missing["picture_previews"], [])

        album = self.tmp / "empty_album"
        album.mkdir()
        (album / "rec.json").write_text(
            json.dumps({"images": {"before": "no.png", "after": "no2.png"}}),
            encoding="utf-8",
            newline="\n",
        )
        doc2: dict[str, object] = {
            "running": None,
            "history": [
                {
                    "job_id": "j-empty",
                    "item": str(album),
                    "action": "run",
                    "record": "rec.json",
                }
            ],
        }
        details = dk_page_views.attach_selected_details(doc2, "j-empty", manifest)
        self.assertEqual(details["picture_previews"], [])
        self.assertIsNone(details["media_previews"])

        # Global action job (empty item -> item_dir is None) skips pictures & media
        global_details = dk_page_views.attach_selected_details(
            status_doc, "j-run", manifest
        )
        self.assertIsNone(global_details["cover_preview"])
        self.assertEqual(global_details["picture_previews"], [])
        self.assertIsNone(global_details["media_previews"])


class PageActionsEdgeCasesTest(unittest.TestCase):
    """Validation and error branches across all 10 actions in `dk_page_actions`."""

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

    def test_unknown_action_and_corrupt_settings_in_manifest_ui(self) -> None:
        self.assertFalse(dk_page_actions.dispatch("nope", {}, self._ctx())["ok"])
        (self.state / dk_settings_values.SETTINGS_FILE).write_text(
            "{bad", encoding="utf-8", newline="\n"
        )
        ui = dk_page_actions.dispatch("get-manifest-ui", {}, self._ctx())
        self.assertTrue(ui["ok"])
        self.assertIn("settings_error", ui)

    def test_get_status_validation_and_without_selected(self) -> None:
        self.assertFalse(
            dk_page_actions.dispatch("get-status", {"rows": True}, self._ctx())["ok"]
        )
        plain = dk_page_actions.dispatch("get-status", {}, self._ctx())
        self.assertTrue(plain["ok"])
        self.assertNotIn("selected_record", plain)

    def test_enqueue_and_run_global_validation_branches(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        self.assertFalse(
            dk_page_actions.dispatch(
                "enqueue", {"paths": [str(album)], "action": "missing"}, self._ctx()
            )["ok"]
        )
        self.assertFalse(
            dk_page_actions.dispatch(
                "enqueue", {"paths": [str(album)], "action": "doctor"}, self._ctx()
            )["ok"]
        )
        self.assertFalse(
            dk_page_actions.dispatch(
                "enqueue", {"paths": [str(album)], "extra_file": ""}, self._ctx()
            )["ok"]
        )
        # All items refused -> ok: True, job_ids empty, spawn_drainer NOT called
        refused = dk_page_actions.dispatch(
            "enqueue", {"paths": [str(self.tmp / "does-not-exist")]}, self._ctx()
        )
        self.assertTrue(refused["ok"])
        self.assertEqual(refused["job_ids"], [])
        self.assertEqual(self.spawned, [])

        self.assertFalse(
            dk_page_actions.dispatch("run-global", {"action": "nope"}, self._ctx())[
                "ok"
            ]
        )

    def test_stop_remove_forget_save_validation_branches(self) -> None:
        # stop: invalid job_id, undeclared running action, StopRefused
        self.assertFalse(
            dk_page_actions.dispatch("stop", {"job_id": 123}, self._ctx())["ok"]
        )
        job_id = "00000000000000001002-abcdef03"
        dk_running.write(
            self.state,
            dk_running.Running(
                job_id=job_id,
                item=str(self.tmp),
                action="undeclared",
                pgid=9999,
                drainer_pid=8888,
                started="2026-01-01T00:00:00Z",
                progress=None,
            ),
        )
        self.assertFalse(
            dk_page_actions.dispatch("stop", {"job_id": job_id}, self._ctx())["ok"]
        )
        # Explicit job_id that is not running -> StopRefused
        self.assertFalse(
            dk_page_actions.dispatch(
                "stop",
                {"job_id": "00000000000000009999-abcdef09"},
                self._ctx(),
            )["ok"]
        )

        # remove: missing/non-string job_id
        self.assertFalse(dk_page_actions.dispatch("remove", {}, self._ctx())["ok"])

        # forget: job_ids valid/invalid, non-string job_id, missing keys
        self.assertTrue(
            dk_page_actions.dispatch(
                "forget",
                {"job_ids": ["00000000000000001000-00000001"]},
                self._ctx(),
            )["ok"]
        )
        self.assertFalse(
            dk_page_actions.dispatch("forget", {"job_ids": [123]}, self._ctx())["ok"]
        )
        self.assertFalse(
            dk_page_actions.dispatch("forget", {"job_id": 123}, self._ctx())["ok"]
        )
        self.assertFalse(dk_page_actions.dispatch("forget", {}, self._ctx())["ok"])

        # save-settings: non-dict, unknown key ignored, bad value type
        self.assertFalse(
            dk_page_actions.dispatch("save-settings", {"values": []}, self._ctx())["ok"]
        )
        self.assertTrue(
            dk_page_actions.dispatch(
                "save-settings",
                {"values": {"unknown_key": 1, "dry_run": False}},
                self._ctx(),
            )["ok"]
        )
        self.assertFalse(
            dk_page_actions.dispatch(
                "save-settings", {"values": {"dry_run": [1]}}, self._ctx()
            )["ok"]
        )

        # save-toml-switches: non-dict, and creating new file from scratch
        self.assertFalse(
            dk_page_actions.dispatch("save-toml-switches", {"values": []}, self._ctx())[
                "ok"
            ]
        )
        created = dk_page_actions.dispatch(
            "save-toml-switches", {"values": {"auto_backup": True}}, self._ctx()
        )
        self.assertTrue(created["ok"])
        self.assertTrue((self.home / ".config" / "demo" / "config.toml").is_file())

    def test_spawn_drainer_win32_flags_omit_detached_process(self) -> None:
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, create=True
            ),
            mock.patch.object(subprocess, "CREATE_NO_WINDOW", 0x8000000, create=True),
            mock.patch.object(subprocess, "DETACHED_PROCESS", 0x8, create=True),
            mock.patch.object(subprocess, "Popen") as popen_mock,
        ):
            popen_mock.return_value.poll.return_value = None
            dk_page_bridge.spawn_drainer(self.entry)
        self.assertEqual(
            popen_mock.call_args.kwargs["creationflags"], 0x200 | 0x8000000
        )

    def test_upsert_toml_bool_tracks_multiline_strings_and_arrays(self) -> None:
        doc = (
            "[other]\n"
            'note = """\n[sec]\nflag = false\n\\"escaped\\"\n"""\n'
            "lit = '''\n[sec]\n'''\n"
            'arr = [\n"a\\"b",\n\'c\',\n]\n'
            "[sec]\nflag = false # c\n"
        )
        out = dk_page_views.upsert_toml_bool(doc, "sec", "flag", True)
        self.assertIn("[sec]\nflag = true\n", out)
        self.assertIn('note = """\n[sec]\nflag = false\n', out)

    def test_resolve_home_target_handles_resolve_oserror_and_forget_all_edge(
        self,
    ) -> None:
        import dk_history

        with mock.patch.object(Path, "resolve", side_effect=OSError("loop")):
            with self.assertRaises(ValueError):
                dk_page_views.resolve_home_target(self.home, "~/x")
        self.assertEqual(dk_history.forget_all(self.state), 0)
        req = self.state / "req.json"
        req.write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch("os.path.samestat", return_value=False):
            with self.assertRaisesRegex(dk_page_actions.BadRequest, "changed"):
                dk_page_bridge.read_request_file(req)
        (self.state / dk_history.HISTORY_NAME).write_text(
            "not-json\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(dk_history.forget_all(self.state), 0)
        req = self.state / "req.json"
        req.write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch("os.path.samestat", return_value=False):
            with self.assertRaisesRegex(dk_page_actions.BadRequest, "changed"):
                dk_page_bridge.read_request_file(req)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
