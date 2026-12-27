"""Regression tests for cs_app body cap, strict bool, and skipped reasons."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parents[1]
_PROJECT = _HERE.parents[1]
for _p in (
    str(_HERE),
    str(_HERE / "src"),
    str(_PROJECT / "src"),
    str(_PROJECT / "dock" / "src"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_record  # noqa: E402 - bootstrap above
import cs_app  # noqa: E402 - bootstrap above
import cs_compile  # noqa: E402 - bootstrap above
import cs_keep  # noqa: E402 - bootstrap above
import csa_actions  # noqa: E402 - bootstrap above


class AuditCsAppFixesTest(unittest.TestCase):
    """Body cap, strict bool + keep categorize_run, and skipped reasons."""

    def test_max_request_bytes_is_2_mib(self) -> None:
        self.assertEqual(cs_app.MAX_REQUEST_BYTES, 2 * 1024 * 1024)

    def test_strict_bool_rejects_string_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "tape" / "run-01"
            clips_dir = run_dir / "clips"
            clips_dir.mkdir(parents=True)
            (clips_dir / "a.mp4").write_bytes(b"mp4")

            res_cmp = csa_actions.dispatch(
                "compare-clip",
                {"run_dir": str(run_dir), "work": str(root), "audio": "false"},
            )
            self.assertEqual(res_cmp["exit"], 2)

            res_keep = csa_actions.dispatch(
                "keep-outputs",
                {
                    "run_dir": str(run_dir),
                    "work": str(root),
                    "dest": str(root / "dest"),
                    "retire": "false",
                },
            )
            self.assertEqual(res_keep["exit"], 2)

            res_cat = csa_actions.dispatch(
                "categorize-clips",
                {"run_dir": str(run_dir), "work": str(root), "link": "false"},
            )
            self.assertEqual(res_cat["exit"], 1)

    def test_keep_outputs_includes_categorize_run_from_dock_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            work = root / "work"
            run_dir = work / "tape" / "run-01"
            cat_dir = work / "categorized" / "run-01"
            dest = root / "kept"
            run_dir.mkdir(parents=True)
            cat_dir.mkdir(parents=True)
            tape = root / "tape.mp4"
            rec: cd_record.DockRecord = {
                "schema": 1,
                "tape": str(tape),
                "split_run": "tape/run-01",
                "categorize_run": "categorized/run-01",
                "clips": [],
            }
            cd_record.write_record(work, tape, rec)
            fake_outcome = cs_keep.KeepOutcome(
                work=work, dest=dest, copied=(), marker=None
            )
            with mock.patch("cs_keep.keep", return_value=fake_outcome) as keep_mock:
                reply = csa_actions.dispatch(
                    "keep-outputs",
                    {
                        "run_dir": str(run_dir),
                        "work": str(work),
                        "dest": str(dest),
                        "retire": False,
                    },
                )
            self.assertEqual(reply["exit"], 0)
            sources = keep_mock.call_args.args[1]
            self.assertIn(run_dir, sources)
            self.assertIn(cat_dir, sources)

            # Direct tape lookup and edge cases for latest_categorize_run
            import csa_record

            self.assertEqual(
                csa_record.latest_categorize_run(work, run_dir, tape), cat_dir
            )
            empty_run = work / "empty" / "run-01"
            empty_run.mkdir(parents=True)
            self.assertIsNone(csa_record.latest_categorize_run(work, empty_run, None))
            bad_dock = empty_run.parent / cd_record.RECORD_DIR / "run-01"
            bad_dock.mkdir(parents=True)
            (bad_dock / cd_record.RECORD_FILE).write_text(
                "not-json", encoding="utf-8", newline="\n"
            )
            self.assertIsNone(csa_record.latest_categorize_run(work, empty_run, None))
            (bad_dock / cd_record.RECORD_FILE).write_text(
                '{"schema":1,"tape":"t","split_run":"s","categorize_run":"","clips":[]}',
                encoding="utf-8",
                newline="\n",
            )
            self.assertIsNone(csa_record.latest_categorize_run(work, empty_run, None))

    def test_compile_library_surfaces_all_skipped_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat_dir = Path(tmp) / "categorized"
            cat_dir.mkdir()
            fake_outcome = cs_compile.CompileOutcome(
                out_dir=cat_dir / "compilations",
                record_path=cat_dir / "compilations" / "compile.json",
                units=(),
                skipped=(
                    cs_compile.SkippedClip("a.mp4", "undated"),
                    cs_compile.SkippedClip("b.mp4", "missing-file"),
                ),
            )
            with mock.patch(
                "cs_compile.compile_categorized", return_value=fake_outcome
            ):
                reply = csa_actions.dispatch(
                    "compile-library",
                    {"categorized_dir": str(cat_dir)},
                )
            self.assertEqual(reply["exit"], 0)
            result = reply["result"]
            assert isinstance(result, dict)
            self.assertEqual(result["skipped_undated"], 1)
            self.assertEqual(result["skipped_count"], 2)
            self.assertEqual(
                result["skipped_by_reason"], {"undated": 1, "missing-file": 1}
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
