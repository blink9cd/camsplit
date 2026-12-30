"""Round 4 runtime, drain, history, enqueue, expand, scratch, and install regressions."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_app_fixtures import make_app_kit  # noqa: E402
from _dk_fixtures import SAMPLE, sample_document  # noqa: E402
from _dk_seams import (  # noqa: E402
    FAKE_PYTHON,
    FakeNotifier,
    counting_clock,
    counting_iso,
)
from _dk_settings_fixtures import FOLDER, settings_document  # noqa: E402
from _dk_state import StateCase  # noqa: E402

import dk_app_install  # noqa: E402
import dk_app_scratch  # noqa: E402
import dk_cli_modes  # noqa: E402
import dk_drain  # noqa: E402
import dk_enqueue  # noqa: E402
import dk_expand  # noqa: E402
import dk_global_record  # noqa: E402
import dk_history  # noqa: E402
import dk_manifest  # noqa: E402
import dk_running  # noqa: E402
import dk_settings_values  # noqa: E402
import dk_spool  # noqa: E402
import dk_stop  # noqa: E402
import dk_stream  # noqa: E402
import dk_view_spec  # noqa: E402
from app_bundle import Refused  # noqa: E402


def _rec(index: int, item: str = "/music/Album") -> dk_history.Record:
    """A valid history Record with deterministic job_id."""
    return dk_history.Record(
        job_id=f"{index:020d}-abcd1234",
        item=item,
        exit_code=0,
        summary="ok",
        started="2026-01-01T00:00:00Z",
        ended="2026-01-01T00:00:01Z",
    )


class HistoryForgetStreamingTests(StateCase):
    """Forget iterates via _lines without splitting 256 MiB into a list."""

    def test_forget_uses_lines_and_preserves_exact_bytes(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        r1, r2 = _rec(1), _rec(2)
        b1 = dk_history.format_record(r1).encode("ascii")
        b2 = dk_history.format_record(r2).encode("ascii")
        mark = dk_history.format_cleared(r2.item).encode("ascii")
        path = self.state / dk_history.HISTORY_NAME

        path.write_bytes(b1 + b"\ntorn\n" + b2 + b"\n")
        with mock.patch.object(
            dk_history,
            "_lines",
            wraps=dk_history._lines,  # noqa: SLF001
        ) as spy:
            self.assertEqual(dk_history.forget(self.state, [r2.job_id]), 1)
        self.assertGreaterEqual(spy.call_count, 1)
        self.assertEqual(path.read_bytes(), b1 + b"\ntorn\n" + mark + b"\n")

        path.write_bytes(b1 + b"\n" + b2 + b"\npartial_torn")
        self.assertEqual(dk_history.forget(self.state, [r2.job_id]), 1)
        self.assertEqual(path.read_bytes(), b1 + b"\n" + mark + b"\npartial_torn")

        path.write_bytes(b2 + b"\n" + b1)
        self.assertEqual(dk_history.forget(self.state, [r2.job_id]), 1)
        self.assertEqual(path.read_bytes(), b1 + b"\n")

        before = b1 + b"\n"
        path.write_bytes(before)
        with mock.patch.object(dk_history.atomic_write, "replace_bytes") as repl:
            self.assertEqual(
                dk_history.forget(self.state, ["99999999999999999999-ffffffff"]), 0
            )
        repl.assert_not_called()
        self.assertEqual(path.read_bytes(), before)


class OptionalRecordGroupTests(StateCase):
    """Optional (?P<dir>...) group must not produce 'None/<file>'."""

    def test_stream_and_running_ignore_unmatched_optional_dir_group(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        spec = dk_view_spec.RecordSpec(
            pattern=re.compile(r"done(?:\s+(?P<dir>\S+))?"),
            file="manifest.json",
        )
        self.assertIsNone(dk_stream.record_path(spec, "done\n"))
        job = dk_spool.Job(
            job_id="00000000000000000001-abcd1234",
            item=Path("/music/Album"),
            path=self.state / "pending" / "x.json",
            action="run",
        )
        watch = dk_running.RunWatch(
            self.state, job, "2026-01-01T00:00:00Z", None, lambda _s: None, spec
        )
        watch.on_start(1234)
        watch.on_line("done")
        self.assertIsNone(watch.record)


class GlobalRecordDrainTests(StateCase):
    """Global actions ignore top-level record and clean up on append error."""

    def _manifest_with_top_record(self) -> dk_manifest.Manifest:
        doc = sample_document(
            record={"pattern": r"out: (?P<dir>\S+)", "file": "m.json"},
            actions={
                "run": {
                    "label": "Run",
                    "command": ["{python}", "./tool.py", "{item}"],
                    "timeout_seconds": 60,
                    "summary": SAMPLE["summary"],
                },
                "doctor": {
                    "label": "Doctor",
                    "scope": "global",
                    "command": ["{python}", "./tool.py", "--doctor"],
                    "timeout_seconds": 60,
                    "summary": {
                        "pattern": r"doctor: (?P<ok>\d+) ok",
                        "template": "{ok} ok",
                        "sums": {},
                    },
                },
            },
        )
        for key in ("command", "timeout_seconds", "summary", "undo"):
            doc.pop(key, None)
        return dk_manifest.parse_manifest(doc, self.home / "tool")

    def test_global_action_ignores_top_level_record_fallback(self) -> None:
        manifest = self._manifest_with_top_record()
        payload = json.dumps({"schema": 1, "items": [{"name": "a", "status": "ok"}]})
        stdout = f"out: sub\ndock-record: {payload}\ndoctor: 1 ok\n"

        def runner(
            _argv: object, _t: float, on_start: object, on_line: object
        ) -> dk_stream.StreamedRun:
            assert callable(on_start) and callable(on_line)
            on_start(100)
            for line in stdout.splitlines():
                on_line(line)
            return dk_stream.StreamedRun(0, stdout, "")

        seams = dk_drain.Seams(
            run_item=runner,
            notify=FakeNotifier(),
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )
        job = dk_spool.enqueue_global(self.state, seams.clock_ns, action="doctor")
        (rec,) = dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(rec.record, f"records/{job.job_id}.json")

    def test_global_record_cleaned_up_when_history_append_raises(self) -> None:
        manifest = self._manifest_with_top_record()
        payload = json.dumps({"schema": 1, "items": [{"name": "a", "status": "ok"}]})
        stdout = f"dock-record: {payload}\ndoctor: 1 ok\n"

        def runner(
            _argv: object, _t: float, on_start: object, _on_line: object
        ) -> dk_stream.StreamedRun:
            assert callable(on_start)
            on_start(100)
            return dk_stream.StreamedRun(0, stdout, "")

        seams = dk_drain.Seams(
            run_item=runner,
            notify=FakeNotifier(),
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )
        job = dk_spool.enqueue_global(self.state, seams.clock_ns, action="doctor")
        with (
            mock.patch.object(dk_history, "append", side_effect=OSError("disk full")),
            self.assertRaises(dk_drain.DrainStopped),
        ):
            dk_drain.drain_records(manifest, self.state, FAKE_PYTHON, seams)
        self.assertFalse(
            (self.state / dk_global_record.RECORDS_DIR / f"{job.job_id}.json").exists()
        )


class EnqueueRobustnessTests(StateCase):
    """Refuse only the failing item on resolve() error; _library only for dirs."""

    def _ctx(
        self, manifest: dk_manifest.Manifest, out: io.StringIO
    ) -> dk_cli_modes.Context:
        seams = dk_drain.Seams(
            run_item=lambda *_: dk_stream.StreamedRun(0, "", ""),
            notify=FakeNotifier(),
            clock_ns=counting_clock(),
            now_iso=counting_iso(),
        )
        return dk_cli_modes.Context(
            manifest=manifest,
            state=self.state,
            entry=self.home / "entry.py",
            home=self.home,
            seams=seams,
            stop_seams=mock.Mock(spec=dk_stop.StopSeams),
            out=out,
        )

    def test_resolve_error_refuses_only_failing_item(self) -> None:
        doc = sample_document(
            accepts={"folders": True, "extensions": [".mov"], "expand": "files"}
        )
        manifest = dk_manifest.parse_manifest(doc, self.home / "tool")
        good, bad = self.home / "good.mov", self.home / "bad.mov"
        good.write_bytes(b"")
        bad.write_bytes(b"")
        real_resolve = Path.resolve

        def flaky_resolve(path: Path, strict: bool = False) -> Path:
            if path.name == "bad.mov":
                raise RuntimeError("symlink loop")
            return real_resolve(path, strict=strict)

        out, err = io.StringIO(), io.StringIO()
        ctx = self._ctx(manifest, out)
        with (
            mock.patch.object(Path, "resolve", flaky_resolve),
            contextlib.redirect_stderr(err),
        ):
            refused, jobs = dk_enqueue.enqueue(ctx, [good, bad], "run", ask=False)
        self.assertEqual((refused, len(jobs)), (1, 1))
        self.assertIn("bad.mov", err.getvalue())

    def test_single_file_skips_library_setting_read(self) -> None:
        doc = settings_document(
            FOLDER,
            accepts={
                "folders": True,
                "extensions": [".mp3"],
                "expand": "albums",
                "album_extensions": [".mp3"],
                "library_setting": "work",
            },
        )
        manifest = dk_manifest.parse_manifest(doc, self.home / "tool")
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / dk_settings_values.SETTINGS_FILE).write_bytes(b"{broken")
        song = self.home / "song.mp3"
        song.write_bytes(b"")
        refused, jobs = dk_enqueue.enqueue(
            self._ctx(manifest, io.StringIO()), [song], "run", ask=False
        )
        self.assertEqual((refused, len(jobs)), (0, 1))


class ExpandUnlistableNoneFilenameTests(unittest.TestCase):
    """Unlistable handles OSError with filename=None without TypeError."""

    def test_unlistable_with_none_filename_raises_oserror_not_typeerror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp) / "Tapes"
            top.mkdir()
            accepts = dk_manifest.Accepts(
                folders=True, extensions=(".mov",), expand="files-recursive"
            )

            def fake_walk(_top: object, onerror: object = None) -> list[object]:
                assert callable(onerror)
                onerror(PermissionError(13, "denied", None))
                return []

            with (
                mock.patch.object(os, "walk", fake_walk),
                self.assertRaises(PermissionError),
            ):
                dk_expand.expand_items(accepts, [top])


class ScratchLstatErrorTests(unittest.TestCase):
    """Ensure remove_old_cache catches non-ENOENT OSError on lstat with warning."""

    def test_lstat_permission_error_warns_and_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with mock.patch.object(os, "lstat", side_effect=PermissionError("no")):
                removed = dk_app_scratch.remove_old_cache(Path(tmp), err)
            self.assertFalse(removed)
            self.assertIn("WARNING:", err.getvalue())
            self.assertIn("PermissionError", err.getvalue())


class RunningWatchWriteFailureTests(StateCase):
    """RunWatch.on_line updates self._running only after write succeeds."""

    def test_failed_write_does_not_suppress_retry_of_same_progress(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        job = dk_spool.Job(
            job_id="00000000000000000001-abcd1234",
            item=Path("/music/Album"),
            path=self.state / "pending" / "x.json",
            action="run",
        )
        warnings: list[str] = []
        watch = dk_running.RunWatch(
            self.state,
            job,
            "2026-01-01T00:00:00Z",
            lambda line: dk_running.ProgressReading(line, {}),
            warnings.append,
        )
        watch.on_start(1234)
        with mock.patch.object(dk_running, "write", side_effect=PermissionError):
            watch.on_line("step 1")
        self.assertEqual(len(warnings), 1)
        watch.on_line("step 1")
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.progress, "step 1")


@unittest.skipIf(sys.platform == "win32", "macOS app install requires POSIX")
class AppInstallStagingSymlinkTests(unittest.TestCase):
    """Ensure install_app refuses a symlink at the staging path."""

    def test_staging_symlink_is_refused(self) -> None:
        kit = make_app_kit(self)
        kit.state.mkdir(parents=True, exist_ok=True)
        (kit.state / f".staging-{kit.host.pid}").symlink_to(kit.base.home)
        with self.assertRaises(Refused):
            dk_app_install.install_app(
                kit.manifest,
                kit.entry,
                {"": sys.executable},
                kit.signing_config,
                kit.host,
                path_env=None,
            )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
