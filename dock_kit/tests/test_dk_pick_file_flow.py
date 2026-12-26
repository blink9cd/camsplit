"""End-to-end flow for `pick_file` / `--file` / `{file}`, `run_errors`, and empty reason path.

Exercises spooling, argv building, draining, CLI option checks, view_spec parsing,
and status JSON emission for the K1 extensions.
"""

from __future__ import annotations

import copy
import io
import json
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import (  # noqa: E402 - puts the kit's sibling libraries on sys.path
    FAKE_PID,
    FAKE_PYTHON,
    FakeNotifier,
    counting_clock,
    counting_iso,
)
from _dk_phase2_fixtures import (  # noqa: E402 - puts the kit on the path
    TRACKS,
    phase2_document,
    write_icons,
)
from _dk_state import StateCase  # noqa: E402
import dk_argv  # noqa: E402
import dk_drain  # noqa: E402
import dk_drain_reasons  # noqa: E402
import dk_manifest  # noqa: E402
import dk_spool  # noqa: E402
import dk_status  # noqa: E402
import dk_stream  # noqa: E402
import dk_view_spec  # noqa: E402
import dock_kit  # noqa: E402

_JOB_ID = "00000000000000000042-0123abcd"
_PICK_ACTION: dict[str, Any] = {
    "label": "Choose cover",
    "command": ["{python}", "./tool.py", "--item", "{item}", "--cover", "{file}"],
    "timeout_seconds": 60,
    "summary": {
        "pattern": "^done (?P<done>\\d+)",
        "sums": {},
        "template": "{done} done",
    },
    "pick_file": {
        "extensions": ["jpg", "png"],
        "prompt": "Choose cover image",
    },
}


class _CapturingRunner:
    """Fake run_item recording every argv and returning a fixed StreamedRun."""

    def __init__(self, stdout: str = "done 1\n") -> None:
        self._stdout = stdout
        self.calls: list[list[str]] = []

    def __call__(
        self,
        argv: Sequence[str],
        _timeout: float,
        on_start: dk_stream.OnStart,
        on_line: dk_stream.OnLine,
    ) -> dk_stream.StreamedRun:
        self.calls.append(list(argv))
        on_start(FAKE_PID)
        for line in self._stdout.splitlines():
            on_line(line)
        return dk_stream.StreamedRun(0, self._stdout, "", 0)


class SpoolFileTests(StateCase):
    """Optional `"file"` key on queued jobs in `dk_spool`."""

    def test_file_round_trips_and_is_omitted_when_none(self) -> None:
        cover = self.home / "cover.jpg"
        cover.write_bytes(b"img")
        (with_file,) = dk_spool.enqueue(
            self.state,
            [self.item("album")],
            counting_clock(),
            action="choose",
            file=cover,
        )
        self.assertEqual(with_file.file, cover.resolve())
        doc = json.loads(with_file.path.read_bytes())
        self.assertEqual(doc["file"], str(cover.resolve()))
        self.assertEqual(dk_spool.pending(self.state), [with_file])

        (plain,) = dk_spool.enqueue(
            self.state, [self.item("album2")], counting_clock(2000), action="run"
        )
        self.assertIsNone(plain.file)
        self.assertNotIn("file", json.loads(plain.path.read_bytes()))

    def test_bad_file_values_are_rejected(self) -> None:
        path = Path("/state/pending") / f"{_JOB_ID}.json"
        for bad in (3, None, "", "relative.jpg", "/has\x00nul.jpg"):
            raw = json.dumps({"item": "/a", "action": "choose", "file": bad}).encode()
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    dk_spool.JobError, "file must be an absolute"
                ):
                    dk_spool.parse_job(path, raw)

    def test_enqueue_converts_resolve_errors_to_job_error(self) -> None:
        album = self.item("album")
        # Python 3.12 raises RuntimeError on symlink loops in Path.resolve();
        # OSError covers ELOOP/EACCES on all versions.
        for exc in (RuntimeError("Symlink loop"), OSError("cannot resolve")):
            with (
                self.subTest(exc=type(exc).__name__, target="file"),
                mock.patch.object(Path, "resolve", side_effect=exc),
                self.assertRaisesRegex(
                    dk_spool.JobError, "file path could not be resolved"
                ),
            ):
                dk_spool.enqueue(
                    self.state, [album], counting_clock(), action="choose", file=album
                )
            with (
                self.subTest(exc=type(exc).__name__, target="item"),
                mock.patch.object(Path, "resolve", side_effect=exc),
                self.assertRaisesRegex(
                    dk_spool.JobError, "item path could not be resolved"
                ),
            ):
                dk_spool.enqueue(self.state, [album], counting_clock(), action="run")


class ArgvAndDrainFileTests(StateCase):
    """`{file}` substitution in `dk_argv` and file validation in `dk_drain`."""

    def setUp(self) -> None:
        super().setUp()
        self.tool = self.home / "tool" / "dock"
        self.tool.mkdir(parents=True)
        write_icons(self.tool)
        doc = phase2_document()
        doc["actions"]["choose"] = dict(_PICK_ACTION)
        doc["actions"]["pick-in"] = {
            **_PICK_ACTION,
            "pick_file": {**_PICK_ACTION["pick_file"], "in_item": True},
        }
        doc["actions"]["sweep"] = {
            "label": "Sweep",
            "scope": "global",
            "command": ["{python}", "./tool.py", "--sweep"],
            "timeout_seconds": 60,
            "summary": {
                "pattern": "^done (?P<done>\\d+)",
                "sums": {},
                "template": "{done} done",
            },
        }
        path = self.tool / "manifest.json"
        path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        self.cover = self.home / "cover.jpg"
        self.cover.write_bytes(b"img")
        self.album = self.home / "Album"
        self.album.mkdir()

    def test_action_argv_substitutes_file_and_rejects_missing_file(self) -> None:
        action = self.manifest.actions["choose"]
        argv = dk_argv.action_argv(
            action, self.tool, self.album, {"": FAKE_PYTHON}, file=self.cover
        )
        self.assertIn(str(self.cover), argv)
        with self.assertRaisesRegex(
            dk_manifest.ManifestError, r"no file given for \{file\}"
        ):
            dk_argv.action_argv(action, self.tool, self.album, {"": FAKE_PYTHON})

    def test_drain_passes_file_and_refuses_mismatches(self) -> None:
        runner = _CapturingRunner()
        seams = dk_drain.Seams(runner, FakeNotifier(), counting_clock(), counting_iso())
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(1000),
            action="choose",
            file=self.cover,
        )
        dk_spool.enqueue(
            self.state, [self.album], counting_clock(2000), action="choose"
        )
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(3000),
            action="run",
            file=self.cover,
        )
        records = dk_drain.drain_records(self.manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(
            [r.exit_code for r in records],
            [0, dk_drain.REFUSED_EXIT, dk_drain.REFUSED_EXIT],
        )
        self.assertEqual(len(runner.calls), 1)
        self.assertIn(str(self.cover.resolve()), runner.calls[0])
        self.assertIn("needs a file", records[1].summary)
        self.assertIn("takes no file", records[2].summary)

    def test_drain_in_item_accepts_inside_and_refuses_outside_or_equal(self) -> None:
        inside = self.album / "01.mp3"
        inside.write_bytes(b"mp3")
        escape_link = self.album / "escape.mp3"
        escape_link.symlink_to(self.cover)
        runner = _CapturingRunner()
        seams = dk_drain.Seams(runner, FakeNotifier(), counting_clock(), counting_iso())
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(1000),
            action="pick-in",
            file=inside,
        )
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(2000),
            action="pick-in",
            file=self.cover,
        )
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(3000),
            action="pick-in",
            file=self.album,
        )
        dk_spool.enqueue(
            self.state,
            [self.album],
            counting_clock(4000),
            action="pick-in",
            file=escape_link,
        )
        records = dk_drain.drain_records(self.manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(
            [r.exit_code for r in records],
            [
                0,
                dk_drain.REFUSED_EXIT,
                dk_drain.REFUSED_EXIT,
                dk_drain.REFUSED_EXIT,
            ],
        )
        self.assertEqual(len(runner.calls), 1)
        self.assertIn(str(inside.resolve()), runner.calls[0])
        self.assertIn("must be inside Album", records[1].summary)
        self.assertIn("must be inside Album", records[2].summary)
        self.assertIn("must be inside Album", records[3].summary)
        global_with_file = dk_spool.Job(
            job_id=_JOB_ID,
            path=self.state / "pending" / f"{_JOB_ID}.json",
            item=None,
            action="sweep",
            file=self.cover,
        )
        self.assertEqual(
            dk_drain_reasons.job_refusal(self.manifest, global_with_file),
            "sweep takes no file",
        )

    def test_in_item_refuses_resolve_errors_cleanly(self) -> None:
        job = dk_spool.Job(
            job_id=_JOB_ID,
            path=self.state / "pending" / f"{_JOB_ID}.json",
            item=self.album,
            action="pick-in",
            file=self.album / "01.mp3",
        )
        # Python 3.12 raises RuntimeError on symlink loops in Path.resolve();
        # OSError covers ELOOP/EACCES on all versions.
        for exc in (RuntimeError("Symlink loop"), OSError("cannot resolve")):
            with (
                self.subTest(exc=type(exc).__name__),
                mock.patch.object(Path, "resolve", side_effect=exc),
            ):
                self.assertEqual(
                    dk_drain_reasons.job_refusal(self.manifest, job),
                    "pick-in file must be inside Album",
                )


class CliFileTests(StateCase):
    """CLI `--file` option checks and enqueue-and-drain flow."""

    def setUp(self) -> None:
        super().setUp()
        self.tool = self.home / "tool" / "dock"
        self.tool.mkdir(parents=True)
        write_icons(self.tool)
        doc = phase2_document()
        doc["actions"]["choose"] = dict(_PICK_ACTION)
        self.manifest_path = self.tool / "manifest.json"
        self.manifest_path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        self.entry = self.tool / "entry.py"
        self.entry.write_text("", encoding="utf-8", newline="\n")
        self.cover = self.home / "cover.jpg"
        self.cover.write_bytes(b"img")
        self.album = self.home / "Album"
        self.album.mkdir()

    def _run_cli(
        self, argv: Sequence[str], runner: _CapturingRunner | None = None
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        seams = dk_drain.Seams(
            runner or _CapturingRunner(),
            FakeNotifier(),
            counting_clock(),
            counting_iso(),
        )
        with redirect_stdout(out), redirect_stderr(err):
            code = dock_kit.main(
                argv,
                manifest=self.manifest_path,
                entry=self.entry,
                home=self.home,
                seams=seams,
            )
        return code, out.getvalue(), err.getvalue()

    def test_enqueue_and_drain_with_file_succeeds(self) -> None:
        runner = _CapturingRunner()
        code, out, _err = self._run_cli(
            [
                "--mode",
                "enqueue-and-drain",
                "--action",
                "choose",
                "--items",
                str(self.album),
                "--file",
                str(self.cover),
            ],
            runner=runner,
        )
        self.assertEqual(code, 0)
        self.assertIn("1 done", out)
        self.assertIn(str(self.cover.resolve()), runner.calls[0])

    def test_cli_refuses_file_misuse(self) -> None:
        bad_invocations = [
            ["--mode", "status", "--file", str(self.cover)],
            ["--mode", "enqueue", "--action", "choose", "--items", str(self.album)],
            [
                "--mode",
                "enqueue",
                "--action",
                "run",
                "--items",
                str(self.album),
                "--file",
                str(self.cover),
            ],
        ]
        for argv in bad_invocations:
            with self.subTest(argv=argv):
                err = io.StringIO()
                with redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                    dock_kit.main(
                        argv,
                        manifest=self.manifest_path,
                        entry=self.entry,
                        home=self.home,
                    )
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("--file", err.getvalue())

    def test_cli_exits_cleanly_on_file_resolve_runtime_error(self) -> None:
        orig_resolve = Path.resolve
        target = self.cover

        def _resolve_with_loop(path: Path, strict: bool = False) -> Path:
            if path == target:
                raise RuntimeError("Symlink loop")
            return orig_resolve(path, strict=strict)

        with mock.patch.object(Path, "resolve", _resolve_with_loop):
            code, _out, err = self._run_cli(
                [
                    "--mode",
                    "enqueue",
                    "--action",
                    "choose",
                    "--items",
                    str(self.album),
                    "--file",
                    str(self.cover),
                ]
            )
        self.assertEqual(code, dock_kit.EXIT_COULD_NOT_RUN)
        self.assertIn("could not run:", err)


class TracksRunErrorsAndRootReasonTests(StateCase):
    """`tracks.run_errors` and `ReasonSource(path="")` in `dk_view_spec` and `dk_status`."""

    def test_run_errors_and_empty_reason_path_parse(self) -> None:
        raw = copy.deepcopy(TRACKS)
        raw["run_errors"] = "step_errors"
        raw["reasons"] = [{"path": "", "text": "{error}"}]
        tracks = dk_view_spec.parse_tracks(raw)
        self.assertEqual(tracks.run_errors, "step_errors")
        self.assertEqual(tracks.reasons, (dk_view_spec.ReasonSource("", "{error}"),))

    def test_bad_run_errors_and_bad_reason_paths_refused(self) -> None:
        bad_errors = copy.deepcopy(TRACKS)
        bad_errors["run_errors"] = "1bad"
        with self.assertRaisesRegex(dk_manifest.ManifestError, "tracks.run_errors"):
            dk_view_spec.parse_tracks(bad_errors)
        for bad_path in (3, None, "a..b"):
            bad_reason = copy.deepcopy(TRACKS)
            bad_reason["reasons"] = [{"path": bad_path, "text": "{error}"}]
            with self.subTest(bad_path=bad_path):
                with self.assertRaisesRegex(
                    dk_manifest.ManifestError, "tracks.reasons"
                ):
                    dk_view_spec.parse_tracks(bad_reason)

    def test_status_emits_run_errors_only_when_present(self) -> None:
        tool = self.home / "tool" / "dock"
        tool.mkdir(parents=True)
        write_icons(tool)
        doc = phase2_document()
        path = tool / "manifest.json"
        path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        plain = dk_status.status_document(
            dk_manifest.load_manifest(path), self.state, 5
        )
        plain_tracks = plain["tracks"]
        assert isinstance(plain_tracks, dict)
        self.assertNotIn("run_errors", plain_tracks)

        doc["tracks"]["run_errors"] = "step_errors"
        doc["tracks"]["reasons"] = [{"path": "", "text": "{error}"}]
        path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        with_errors = dk_status.status_document(
            dk_manifest.load_manifest(path), self.state, 5
        )
        tracks_out = with_errors["tracks"]
        assert isinstance(tracks_out, dict)
        self.assertEqual(tracks_out["run_errors"], "step_errors")
        self.assertEqual(tracks_out["reasons"], [{"path": "", "text": "{error}"}])


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
