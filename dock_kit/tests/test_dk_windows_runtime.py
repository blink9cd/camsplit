"""Cross-platform Windows (win32) runtime seams for dock_kit (part 1).

Tests dk_spool, dk_history, dk_notify, dk_handoff, dk_ask, and dk_stream under mocked
``win32`` platform with injectable fakes so every branch runs cleanly on Windows, macOS,
and Linux without touching the real host. Stop and app-open seams live in
``test_dk_windows_stop_open.py``.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import APP as APP_SECTION, write_icons  # noqa: E402
from _dk_seams import load_manifest  # noqa: E402
from _dk_state import StateCase  # noqa: E402
import bounded_run  # noqa: E402
import dk_ask  # noqa: E402
import dk_handoff  # noqa: E402
import dk_history  # noqa: E402
import dk_manifest  # noqa: E402
import dk_notify  # noqa: E402
import dk_spool  # noqa: E402
import dk_stream  # noqa: E402

_JOB_ID = "00000000000000001000-0123abcd"


def _app_manifest(folder: Path) -> dk_manifest.Manifest:
    """Write icons and load a sample manifest with an ``app`` section."""
    write_icons(folder)
    return load_manifest(folder, app=APP_SECTION)


class Win32SpoolTests(StateCase):
    """dk_spool.state_dir and make_private_dir on win32 vs POSIX."""

    def test_state_dir_uses_localappdata_when_set(self) -> None:
        custom = self.home / "LocalApp"
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            result = dk_spool.state_dir(
                "tagsmith", self.home, environ={"LOCALAPPDATA": str(custom)}
            )
        self.assertEqual(result, custom / "tagsmith-dock")

    def test_state_dir_falls_back_when_localappdata_blank_or_unset(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            for env in ({}, {"LOCALAPPDATA": "   "}):
                with self.subTest(env=env):
                    self.assertEqual(
                        dk_spool.state_dir("tagsmith", self.home, environ=env),
                        self.home / "AppData" / "Local" / "tagsmith-dock",
                    )

    def test_state_dir_default_environ_honors_localappdata_only_for_real_home(
        self,
    ) -> None:
        real_home = Path.home()
        custom = self.home / "RealLocal"
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.dict(os.environ, {"LOCALAPPDATA": str(custom)}, clear=False),
        ):
            self.assertEqual(
                dk_spool.state_dir("tagsmith", real_home),
                custom / "tagsmith-dock",
            )
            self.assertEqual(
                dk_spool.state_dir("tagsmith", self.home),
                self.home / "AppData" / "Local" / "tagsmith-dock",
            )
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.dict(os.environ, {"LOCALAPPDATA": ""}, clear=False),
        ):
            self.assertEqual(
                dk_spool.state_dir("tagsmith", real_home),
                real_home / "AppData" / "Local" / "tagsmith-dock",
            )

    def test_state_dir_on_darwin_unchanged(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertEqual(
                dk_spool.state_dir("tagsmith", self.home),
                self.home / "Library" / "Application Support" / "tagsmith-dock",
            )

    def test_make_private_dir_skips_chmod_on_win32_and_runs_on_posix(self) -> None:
        target = self.home / "priv"
        with (
            mock.patch.object(dk_spool.sys, "platform", "win32"),
            mock.patch.object(Path, "chmod") as chmod_mock,
        ):
            dk_spool.make_private_dir(target)
        chmod_mock.assert_not_called()
        self.assertTrue(target.is_dir())

        target_posix = self.home / "priv-posix"
        with (
            mock.patch.object(dk_spool.sys, "platform", "darwin"),
            mock.patch.object(Path, "chmod") as chmod_mock,
        ):
            dk_spool.make_private_dir(target_posix)
        chmod_mock.assert_called_once_with(dk_spool.PRIVATE_DIR_MODE)


class Win32HistoryTests(StateCase):
    """dk_history skips fd-level os.chmod on win32 and round-trips cleanly."""

    @staticmethod
    def _record(num: int) -> dk_history.Record:
        return dk_history.Record(
            job_id=f"{num:020d}-0123abcd",
            item=f"/items/album-{num}",
            exit_code=0,
            summary="done",
            started="2026-01-01T00:00:00Z",
            ended="2026-01-01T00:00:05Z",
        )

    def test_append_skips_os_chmod_on_win32_and_calls_it_on_posix(self) -> None:
        with (
            mock.patch.object(dk_history.sys, "platform", "win32"),
            mock.patch.object(dk_history.os, "chmod") as chmod_mock,
        ):
            dk_history.append(self.state, self._record(1))
        chmod_mock.assert_not_called()
        self.assertEqual(len(dk_history.recent(self.state, 10)), 1)

        with (
            mock.patch.object(dk_history.sys, "platform", "darwin"),
            mock.patch.object(dk_history.os, "chmod") as chmod_mock,
        ):
            dk_history.append(self.state, self._record(2))
        self.assertTrue(
            any(
                call.args[1] == dk_history.PRIVATE_FILE_MODE
                for call in chmod_mock.call_args_list
            )
        )
        self.assertEqual(len(dk_history.recent(self.state, 10)), 2)


class Win32NotifyTests(unittest.TestCase):
    """dk_notify returns False cleanly on win32 when toast backend is absent."""

    def test_notify_win32_returns_false_without_backend(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertFalse(dk_notify.notify("Title", "Body", dk_notify.real_run))


class Win32HandoffTests(StateCase):
    """dk_handoff.announce on win32 reads history and posts WinRT toast."""

    def setUp(self) -> None:
        super().setUp()
        self.state.mkdir(parents=True, exist_ok=True)
        self.manifest = _app_manifest(self.home / "tool" / "dock")

    def _write_history_row(self, job_id: str, item: str, summary: str) -> None:
        dk_history.append(
            self.state,
            dk_history.Record(
                job_id=job_id,
                item=item,
                exit_code=0,
                summary=summary,
                started="2026-01-01T00:00:00Z",
                ended="2026-01-01T00:00:05Z",
            ),
        )

    def test_announce_defaults_allowed_true_and_reads_history(self) -> None:
        self._write_history_row(_JOB_ID, r"C:\Music\Album One", "4 tracks tagged")
        captured: list[tuple[str, str, str | None]] = []

        def fake_notify(
            title: str,
            message: str,
            _run: dk_notify.Runner,
            *,
            app_id: str | None = None,
        ) -> bool:
            captured.append((title, message, app_id))
            return True

        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", side_effect=fake_notify),
        ):
            answer = dk_handoff.announce(
                self.manifest, self.state, _JOB_ID, lambda _: 0
            )
        self.assertEqual(answer, dk_handoff.APP)
        self.assertEqual(
            captured, [("Album One", "4 tracks tagged", "local.dockkit.lyricstool")]
        )

    def test_announce_respects_notifications_file_values(self) -> None:
        notif = self.state / dk_handoff.NOTIFICATIONS_FILE
        for raw in (b'{"allowed": false}', b'{"allowed": 1}', b"{bad json"):
            with self.subTest(raw=raw):
                notif.write_bytes(raw)
                with (
                    mock.patch.object(dk_spool, "is_win32", return_value=True),
                    mock.patch.object(dk_notify, "notify") as notify_mock,
                ):
                    self.assertEqual(
                        dk_handoff.announce(
                            self.manifest, self.state, _JOB_ID, lambda _: 0
                        ),
                        dk_handoff.NONE,
                    )
                notify_mock.assert_not_called()

        notif.write_text(json.dumps({"allowed": True}), encoding="utf-8", newline="\n")
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", return_value=True),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.APP,
            )

    def test_announce_fallbacks_global_job_and_failures(self) -> None:
        captured: list[tuple[str, str]] = []

        def fake_notify(
            title: str,
            message: str,
            _run: dk_notify.Runner,
            *,
            app_id: str | None = None,
        ) -> bool:
            captured.append((title, message))
            return True

        # Missing history, non-matching history, and unreadable history fall back gracefully.
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", side_effect=fake_notify),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.APP,
            )
        other_id = "00000000000000000001-0123abcd"
        self._write_history_row(other_id, r"C:\Music\Other", "other done")
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", side_effect=fake_notify),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.APP,
            )
        self.assertEqual(captured[-1], (self.manifest.action_title, "Finished"))
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(
                dk_history, "read_history", side_effect=OSError("locked")
            ),
            mock.patch.object(dk_notify, "notify", side_effect=fake_notify),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.APP,
            )
        self.assertEqual(captured[-1], (self.manifest.action_title, "Finished"))

        # Global job (empty item) uses action_title and its summary.
        self._write_history_row(_JOB_ID, "", "all healthy")
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", side_effect=fake_notify),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.APP,
            )
        self.assertEqual(captured[-1], (self.manifest.action_title, "all healthy"))

        # Bad job id and failed notify return NONE.
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, "../bad", lambda _: 0),
                dk_handoff.NONE,
            )
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_notify, "notify", return_value=False),
        ):
            self.assertEqual(
                dk_handoff.announce(self.manifest, self.state, _JOB_ID, lambda _: 0),
                dk_handoff.NONE,
            )


class Win32AskTests(unittest.TestCase):
    """dk_ask.confirm uses Win32 MessageBoxW behind an injectable seam on win32."""

    def test_ok_cancel_error_and_decline(self) -> None:
        seen: list[tuple[str, str, int]] = []

        def ok_box(title: str, question: str, flags: int) -> int:
            seen.append((title, question, flags))
            return dk_ask.IDOK

        def failing(_t: str, _q: str, _f: int) -> int:
            raise OSError("no desktop")

        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertTrue(
                dk_ask.confirm(
                    "Tool\nName", "Queue 60?", dk_ask.real_run, message_box=ok_box
                )
            )
            self.assertFalse(
                dk_ask.confirm(
                    "Tool", "Queue 60?", dk_ask.real_run, message_box=lambda *_: 2
                )
            )
            self.assertFalse(
                dk_ask.confirm("Tool", "Queue?", dk_ask.real_run, message_box=failing)
            )
            self.assertFalse(dk_ask.confirm("Tool", "Queue?", dk_ask.decline))
        self.assertEqual(seen, [("ToolName", "Queue 60?", dk_ask.WIN32_DIALOG_FLAGS)])
        self.assertEqual(
            dk_ask.WIN32_DIALOG_FLAGS,
            dk_ask.MB_OKCANCEL | dk_ask.MB_ICONQUESTION | dk_ask.MB_SETFOREGROUND,
        )


class Win32StreamTests(unittest.TestCase):
    """dk_stream.run_streamed requests a new process group on win32."""

    def test_stream_bounded_gets_new_process_group_on_win32_only(self) -> None:
        class _FakeStream:
            pid = 1234
            returncode = 0
            stderr = b""

            def __enter__(self) -> _FakeStream:
                return self

            def __exit__(self, *_exc: object) -> None:
                return None

            def read(self, _n: int) -> bytes:
                return b""

        for win32_flag in (True, False):
            with (
                self.subTest(win32=win32_flag),
                mock.patch.object(dk_spool, "is_win32", return_value=win32_flag),
                mock.patch.object(
                    bounded_run, "stream_bounded", return_value=_FakeStream()
                ) as stream_mock,
            ):
                dk_stream.run_streamed(
                    ["tool"], 10.0, lambda _pid: None, lambda _line: None
                )
            stream_mock.assert_called_once_with(
                ["tool"], timeout=10.0, new_process_group=win32_flag
            )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
