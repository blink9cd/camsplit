"""Tests for csa_library backend actions (`load-library`, `preview-recategorize`, `apply-recategorize`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_APP_DIR = Path(__file__).resolve().parents[2]
_PROJECT = _APP_DIR.parent
for _p in (
    str(_APP_DIR / "cs_app" / "src"),
    str(_PROJECT / "src"),
    str(_PROJECT / "dock" / "src"),
    str(_PROJECT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cs_compile  # noqa: E402 - import follows sys.path bootstrap
import cs_errors  # noqa: E402 - same bootstrap
import csa_actions  # noqa: E402 - same bootstrap
import csa_library  # noqa: E402 - same bootstrap
from test_cs_recategorize import _make_run  # noqa: E402 - same bootstrap


class LibraryActionsTests(unittest.TestCase):
    """End-to-end dispatch tests for the Review App Library / Re-date actions."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_manifest_declares_library_actions(self) -> None:
        manifest = json.loads(
            (_APP_DIR / "camsplit-review.page-app.json").read_text(encoding="utf-8")
        )
        for name in (
            "load-library",
            "preview-recategorize",
            "apply-recategorize",
            "compile-library",
        ):
            self.assertIn(name, manifest["actions"])
            self.assertIn(name, csa_actions.ACTIONS)

    def test_load_library_returns_clips_years_and_flag_counts(self) -> None:
        run_dir = _make_run(self.root)
        reply = csa_actions.dispatch("load-library", {"categorized_dir": str(run_dir)})
        self.assertEqual(reply["exit"], 0)
        res = reply["result"]
        assert isinstance(res, dict)
        self.assertEqual(res["years"], ["1986"])
        self.assertEqual(res["flag_counts"], {"no-stamp": 1, "reset-clock": 1})
        clips = res["clips"]
        assert isinstance(clips, list)
        self.assertEqual(len(clips), 3)
        self.assertEqual(clips[0]["tag"], "T3-1 c01")

    def test_load_library_error_on_missing_folder(self) -> None:
        reply = csa_actions.dispatch(
            "load-library", {"categorized_dir": str(self.root / "nope")}
        )
        self.assertEqual(reply["exit"], 2)

    def test_preview_and_apply_recategorize(self) -> None:
        run_dir = _make_run(self.root)
        preview = csa_actions.dispatch(
            "preview-recategorize",
            {
                "categorized_dir": str(run_dir),
                "overrides": {"T3-1 c03": {"day": "1995-07-04"}},
                "shifts": ["T3-1 c01:+8"],
            },
        )
        self.assertEqual(preview["exit"], 0)
        pres = preview["result"]
        assert isinstance(pres, dict)
        self.assertEqual(pres["changed_count"], 2)
        self.assertTrue((run_dir / "by_year" / "1986").is_dir())

        applied = csa_actions.dispatch(
            "apply-recategorize",
            {
                "categorized_dir": str(run_dir),
                "overrides": {"T3-1 c03": {"day": "1995-07-04"}},
                "shifts": ["T3-1 c01:+8"],
            },
        )
        self.assertEqual(applied["exit"], 0)
        ares = applied["result"]
        assert isinstance(ares, dict)
        self.assertEqual(ares["changed_count"], 2)
        self.assertIsNotNone(ares["backup_path"])
        lib = ares["library"]
        assert isinstance(lib, dict)
        self.assertEqual(lib["years"], ["1994", "1995"])
        self.assertTrue((run_dir / "by_year" / "1994").is_dir())
        self.assertTrue((run_dir / "by_year" / "1995").is_dir())

    def test_validation_rejects_bad_types(self) -> None:
        run_dir = _make_run(self.root)
        with self.assertRaises(csa_actions.BadRequest):
            csa_actions.dispatch(
                "preview-recategorize",
                {"categorized_dir": str(run_dir), "overrides": "bad"},
            )
        with self.assertRaises(csa_actions.BadRequest):
            csa_actions.dispatch(
                "preview-recategorize",
                {"categorized_dir": str(run_dir), "shifts": [123]},
            )
        reply = csa_actions.dispatch(
            "preview-recategorize",
            {"categorized_dir": str(run_dir), "overrides": {}, "shifts": []},
        )
        self.assertEqual(reply["exit"], 2)
        self.assertIsNotNone(csa_library)

    def test_compile_library_success_and_defaults(self) -> None:
        run_dir = _make_run(self.root)
        out_dir = run_dir / "compilations"
        fake_outcome = cs_compile.CompileOutcome(
            out_dir=out_dir,
            record_path=out_dir / "compile.json",
            units=(
                cs_compile.CompileUnitResult(
                    kind="day",
                    key="1986-11-09",
                    output=out_dir / "by_day" / "1986-11-09.mp4",
                    ok=True,
                    reason=None,
                    mode_used="reencode",
                    duration_s=14.0,
                    clips=("by_year/1986/clip1.mp4",),
                    chapters=(),
                ),
            ),
            skipped=(
                cs_compile.SkippedClip(label="clip3.mp4", reason="undated"),
                cs_compile.SkippedClip(label="clip4.mp4", reason="missing"),
            ),
        )
        with mock.patch.object(
            cs_compile, "compile_categorized", return_value=fake_outcome
        ) as patched:
            reply = csa_actions.dispatch(
                "compile-library", {"categorized_dir": str(run_dir)}
            )
        self.assertEqual(reply["exit"], 0)
        res = reply["result"]
        assert isinstance(res, dict)
        self.assertTrue(res["ok"])
        self.assertEqual(res["out_dir"], str(out_dir))
        self.assertEqual(res["passed"], 1)
        self.assertEqual(res["failed"], 0)
        self.assertEqual(res["skipped_undated"], 1)
        units = res["units"]
        assert isinstance(units, list)
        self.assertEqual(
            units,
            [
                {
                    "kind": "day",
                    "key": "1986-11-09",
                    "output": str(out_dir / "by_day" / "1986-11-09.mp4"),
                    "status": "ok",
                    "clips": ["by_year/1986/clip1.mp4"],
                    "error": None,
                }
            ],
        )
        settings = patched.call_args.args[1]
        self.assertEqual(settings.groups, ("day", "year"))
        self.assertEqual(settings.overlay, "date-card")
        self.assertTrue(settings.chapters)
        self.assertEqual(settings.years, ())

    def test_compile_library_options_partial_failure_and_error(self) -> None:
        run_dir = _make_run(self.root)
        out_dir = run_dir / "compilations"
        partial = cs_compile.CompileOutcome(
            out_dir=out_dir,
            record_path=out_dir / "compile.json",
            units=(
                cs_compile.CompileUnitResult(
                    kind="month",
                    key="1994-06",
                    output=out_dir / "by_month" / "1994-06.mp4",
                    ok=False,
                    reason="ffmpeg failed",
                    mode_used="reencode",
                    duration_s=None,
                    clips=("by_year/1994/c1.mp4",),
                    chapters=(),
                ),
            ),
            skipped=(),
        )
        with mock.patch.object(
            cs_compile, "compile_categorized", return_value=partial
        ) as patched:
            reply = csa_actions.dispatch(
                "compile-library",
                {
                    "categorized_dir": str(run_dir),
                    "groups": ["year", "month"],
                    "overlay": "corner-date",
                    "chapters": False,
                    "year": "1994",
                },
            )
        self.assertEqual(reply["exit"], 1)
        res = reply["result"]
        assert isinstance(res, dict)
        self.assertFalse(res["ok"])
        self.assertEqual(res["passed"], 0)
        self.assertEqual(res["failed"], 1)
        units = res["units"]
        assert isinstance(units, list)
        self.assertEqual(units[0]["status"], "failed")
        self.assertEqual(units[0]["error"], "ffmpeg failed")
        settings = patched.call_args.args[1]
        self.assertEqual(settings.groups, ("month", "year"))
        self.assertEqual(settings.overlay, "corner-date")
        self.assertFalse(settings.chapters)
        self.assertEqual(settings.years, ("1994",))

        with mock.patch.object(
            cs_compile,
            "compile_categorized",
            side_effect=cs_errors.UsageError("missing ffmpeg"),
        ):
            err_reply = csa_actions.dispatch(
                "compile-library",
                {"categorized_dir": str(run_dir), "year": ""},
            )
        self.assertEqual(err_reply["exit"], 2)

    def test_compile_library_validation_errors(self) -> None:
        run_dir = _make_run(self.root)
        bad_bodies: list[dict[str, object]] = [
            {"categorized_dir": str(run_dir), "groups": []},
            {"categorized_dir": str(run_dir), "groups": "day"},
            {"categorized_dir": str(run_dir), "groups": ["week"]},
            {"categorized_dir": str(run_dir), "overlay": "invalid"},
            {"categorized_dir": str(run_dir), "chapters": "yes"},
            {"categorized_dir": str(run_dir), "year": 1994},
            {"categorized_dir": str(run_dir), "year": "94"},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                with self.assertRaises(csa_actions.BadRequest):
                    csa_actions.dispatch("compile-library", body)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
