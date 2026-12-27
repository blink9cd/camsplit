"""The manifest as the kit reads it: what a drop accepts, the icons, and the lines it reads.

The manifest loads with the kit's own loader; its extensions are camsplit's own list;
its summary, progress, and record rules
read the lines the job runner really prints (run on the fake camsplit); and a dropped
folder of tapes runs through the kit's real queue as one job per tape, each refused when
a stored setting fails its check.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - beside this file; puts the dock and camsplit on sys.path
from dock_case import SLUG, entry  # noqa: E402 - same

sys.path.insert(0, str(dock_case.DOCK))

import cd_cli  # noqa: E402 - the dock's src/, on sys.path through dock_case
import cs_area  # noqa: E402 - camsplit's src/, on sys.path through dock_case
import cs_discover  # noqa: E402 - camsplit's src/, on sys.path through dock_case
import cs_evaluate  # noqa: E402 - camsplit's src/, on sys.path through dock_case
import dock  # noqa: E402 - the entry file; its bootstrap puts the kit on sys.path
import dk_drain  # noqa: E402 - on sys.path once dock is imported
import dk_manifest  # noqa: E402 - on sys.path once dock is imported
import dk_settings_values  # noqa: E402 - on sys.path once dock is imported
import dk_spool  # noqa: E402 - on sys.path once dock is imported
import dk_stream  # noqa: E402 - on sys.path once dock is imported

#: The stand-in for dock.py the drain runs, so the job runs the fake camsplit.
FAKE_DOCK: Final = Path(__file__).resolve().parent / "fake_dock.py"
#: The two tapes of the dropped folder, by name, and the slug each is filed under.
TAPES: Final = {"Morning.mp4": "morning", "Night.MOV": "night"}


def load() -> dk_manifest.Manifest:
    """The manifest, read by the kit's own loader."""
    return dk_manifest.load_manifest(dock.MANIFEST)


class ManifestTest(unittest.TestCase):
    """The manifest loads and takes camsplit's tapes."""

    def test_it_loads_with_the_kit(self) -> None:
        manifest = load()
        self.assertEqual(manifest.name, "camsplit")
        self.assertEqual(
            list(manifest.actions),
            [
                "run",
                "show",
                "report",
                "review",
                "analyze",
                "cut",
                "clean",
                "categorize",
                "replan",
                "compare",
                "compare-audio",
                "keep",
                "doctor",
                "setup-models",
                "library",
            ],
        )
        assert manifest.app is not None  # narrows: the manifest declares its app
        self.assertEqual(manifest.app.display_name, "Camsplit")
        self.assertEqual(manifest.app.choose_label, "Choose Tapes\u2026")

    def test_it_takes_camsplits_own_tape_extensions(self) -> None:
        accepts = json.loads(dock.MANIFEST.read_text(encoding="utf-8"))["accepts"]
        self.assertEqual(accepts["extensions"], sorted(cs_evaluate.VIDEO_SUFFIXES))
        self.assertIs(accepts["folders"], True)
        self.assertEqual(accepts["expand"], "files-recursive")

    def test_it_passes_over_the_folders_camsplit_writes(self) -> None:
        accepts = json.loads(dock.MANIFEST.read_text(encoding="utf-8"))["accepts"]
        self.assertEqual(
            accepts["skip_folders_holding"], sorted(cs_discover.OWN_OUTPUT_ARTIFACTS)
        )

    def test_min_confidence_lower_bound_and_audio_bitrate_length_bound(self) -> None:
        raw = json.loads(dock.MANIFEST.read_text(encoding="utf-8"))["settings"]
        by_key = {item["key"]: item for item in raw}
        self.assertGreater(by_key["min_confidence"]["min"], 0)
        self.assertEqual(by_key["audio_bitrate"]["pattern"], "[1-9][0-9]{0,5}k")


class LinesTest(dock_case.JobCase):
    """The rules read what the job runner and the open commands really print."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = load()
        self.script("split", self.cut())
        self.script("clean", self.cleaned())
        self.script(
            "categorize",
            self.categorized([entry("a.mp4"), entry("b.mp4", ok=False, reason="x")]),
        )

    def test_the_summary_reads_the_counts_line(self) -> None:
        out = self.job().out
        values = dk_manifest.summary_values(self.manifest, out)
        self.assertEqual(values, {"clips": "2", "dated": "1", "look": "1"})
        self.assertEqual(
            dk_manifest.render_summary(self.manifest, out, 0),
            "2 clips, 1 dated, 1 needs a look",
        )

    def test_doctor_and_setup_models_summaries_match_manifest(self) -> None:
        doc_out = "[OK] ffmpeg: /usr/bin/ffmpeg\ndoctor: 5 ok · 2 warn · 0 fail\n"
        self.assertEqual(
            dk_manifest.render_summary(self.manifest, doc_out, 0, action="doctor"),
            "5 ok, 2 warnings, 0 failures",
        )
        setup_out = "present ggml-large-v3-turbo.bin: ok\nmodels: 3 ready · 0 failed\n"
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest, setup_out, 0, action="setup-models"
            ),
            "3 models ready, 0 failed",
        )

    def test_the_progress_reads_each_steps_line(self) -> None:
        out = self.job().out
        spec = self.manifest.actions["run"].progress
        assert spec is not None  # narrows: run declares its progress
        readings = [dk_stream.read_progress(spec, line) for line in out.splitlines()]
        texts = [reading.text for reading in readings if reading is not None]
        self.assertEqual(
            texts,
            ["tape: 1 of 2", "tape: 2 of 2", "clips: 1 of 2", "clips: 2 of 2"],
        )
        cut_reading = dk_stream.read_progress(spec, "cut: clip 1 of 2")
        assert cut_reading is not None
        self.assertEqual(cut_reading.text, "cut: 1 of 2")

    def test_the_record_rule_reads_the_record_line(self) -> None:
        out = self.job().out
        found = dk_stream.record_path(self.manifest.record_for("run"), out)
        self.assertEqual(found, f"{SLUG}/dock/run-01/record.json")
        self.assertTrue((self.work / str(found)).is_file())

    def test_show_and_report_lines_fill_their_summaries(self) -> None:
        self.assertEqual(self.job().code, 0)
        for action, text in (("show", "1 folder shown"), ("report", "1 report opened")):
            with self.subTest(action=action):
                out = io.StringIO()
                with redirect_stdout(out):
                    code = cd_cli.main(
                        [action, "--item", str(self.tape), "--work", str(self.work)],
                        opener=lambda argv: None,
                    )
                self.assertEqual(code, 0)
                rendered = dk_manifest.render_summary(
                    self.manifest, out.getvalue(), code, action=action
                )
                self.assertEqual(rendered, text)


def _on_fake(
    argv: Sequence[str],
    timeout: float,
    on_start: dk_stream.OnStart,
    on_line: dk_stream.OnLine,
) -> dk_stream.StreamedRun:
    """The kit's real run of *argv*, with `fake_dock.py` in place of the entry file."""
    if Path(argv[1]).name != "dock.py":
        raise AssertionError(f"not the entry file: {argv[1]}")
    swapped = [argv[0], str(FAKE_DOCK), *argv[2:]]
    return dk_drain.real_run_item(swapped, timeout, on_start, on_line)


class DrainTest(dock_case.JobCase):
    """A dropped folder of tapes, through the kit's real queue and drainer."""

    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "home"
        self.drop = self.root / "drop"
        self.drop.mkdir()
        for name in TAPES:
            (self.drop / name).write_bytes(b"tape")
        (self.drop / "notes.txt").write_bytes(b"not a tape")
        self.script("split", self.cut())
        self.script("clean", self.cleaned())
        self.script("categorize", self.categorized([entry("a.mp4")]))

    def store(self, **values: int) -> None:
        """Store *values* as the app's Settings window would, the work folder first."""
        state = dk_spool.state_dir("camsplit", self.home)
        dk_spool.make_private_dir(state)
        dk_settings_values.write_values(state, {"work": str(self.work), **values})

    def dock(self, *argv: str) -> tuple[int, str]:
        """Run the entry file's kit side in this process; its exit code and stdout."""
        seams = dock.dock_kit.real_seams()
        seams = dk_drain.Seams(
            run_item=_on_fake,
            notify=lambda argv: 0,
            clock_ns=seams.clock_ns,
            now_iso=seams.now_iso,
        )
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = dock.main(list(argv), home=self.home, seams=seams)
        return code, out.getvalue()

    def history(self) -> list[dict[str, Any]]:
        """The status document's history rows, oldest first."""
        code, out = self.dock("--mode", "status", "--format", "json")
        self.assertEqual(code, 0)
        rows: list[dict[str, Any]] = json.loads(out)["history"]
        return rows[::-1]

    def test_a_dropped_folder_runs_one_job_per_tape(self) -> None:
        self.store()
        code, _out = self.dock("--mode", "enqueue-and-drain", "--items", str(self.drop))
        self.assertEqual(code, 0)
        rows = self.history()
        self.assertEqual(
            [Path(row["item"]).name for row in rows], sorted(TAPES, key=str.lower)
        )
        for row in rows:
            slug = TAPES[Path(row["item"]).name]
            with self.subTest(tape=slug):
                self.assertEqual(row["summary"], "1 clip, 1 dated, 0 need a look")
                self.assertEqual(row["record"], f"{slug}/dock/run-01/record.json")
                self.assertEqual(row["record_base"], os.path.realpath(self.work))
                self.assertEqual(row["exit_code"], 0)

    def test_a_dropped_tree_queues_every_tape_but_none_of_camsplits_own(self) -> None:
        deep = self.drop / "1994" / "Summer"
        deep.mkdir(parents=True)
        (deep / "Beach.mp4").write_bytes(b"tape")
        work = self.drop / "work"
        cs_area.mark_work_root(work)
        (work / "beach" / "clips").mkdir(parents=True)
        (work / "beach" / "clips" / "clip-01.mp4").write_bytes(b"clip")
        code, _out = self.dock("--mode", "enqueue", "--items", str(self.drop))
        self.assertEqual(code, 0)
        state = dk_spool.state_dir("camsplit", self.home)
        queued = [job.item for job in dk_spool.pending(state)]
        top = self.drop.resolve()
        self.assertEqual(
            queued,
            sorted([deep.resolve() / "Beach.mp4", *(top / name for name in TAPES)]),
        )

    def test_a_stored_value_out_of_bounds_refuses_the_job(self) -> None:
        self.store(crf=99)
        tape = self.drop / "Morning.mp4"
        code, _out = self.dock("--mode", "enqueue-and-drain", "--items", str(tape))
        self.assertEqual(code, 1)
        [row] = self.history()
        self.assertEqual(
            row["summary"], 'refused: setting "Quality": must be at most 51'
        )
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
