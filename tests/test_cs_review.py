"""Tests for interactive cut review plan editing and atomic state updates."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_ROOT / "src")]

import cs_plan  # noqa: E402 - follows sys.path setup above
import cs_review  # noqa: E402 - follows sys.path setup above
from cs_errors import InputError, UsageError  # noqa: E402 - same
from cs_plan import Plan, PlanClip, TapeId  # noqa: E402 - same
from cs_types import Boundary, Dropped, Rejected  # noqa: E402 - same


def _sample_plan() -> Plan:
    """Build a deterministic plan with two boundaries, one rejected, one dropped."""
    return Plan(
        tape=TapeId(
            name="holiday.mp4",
            size=1024,
            duration=60.0,
            head_sha256="a" * 64,
        ),
        slug="holiday",
        stamp_box=(10, 20, 100, 30),
        settings={"short_clip": 2.0},
        boundaries=(
            Boundary(10.0, 10.0, "cut", "high", "hard cut"),
            Boundary(30.0, 32.0, "gap", "high", "snow gap"),
        ),
        rejected=(Rejected(20.0, "low score"),),
        clips=(
            PlanClip(1, 0.0, 10.0, (), "2001-06-15T12:00:00", 0.0, 0.0),
            PlanClip(2, 10.0, 30.0, (), "2001-06-15T12:05:00", 0.0, 0.0),
            PlanClip(3, 32.0, 60.0, (), "2001-06-15T12:10:00", 0.0, 0.0),
        ),
        tool_version="0.3.0",
        dropped=(Dropped(58.5, 59.0, "0.5 s long"),),
    )


class RebuildClipsTests(unittest.TestCase):
    """Pure clip rebuilding from active boundaries."""

    def test_deleting_boundary_merges_adjacent_clips(self) -> None:
        plan = _sample_plan()
        edited = cs_review.apply_boundary_edits(plan, delete_indices=[0])
        self.assertEqual(len(edited.boundaries), 1)
        self.assertEqual(len(edited.clips), 2)
        self.assertEqual((edited.clips[0].start, edited.clips[0].end), (0.0, 30.0))
        self.assertEqual((edited.clips[1].start, edited.clips[1].end), (32.0, 60.0))
        self.assertEqual(edited.clips[0].first_stamp, "2001-06-15T12:00:00")

    def test_toggling_boundary_demotes_it_to_rejected(self) -> None:
        plan = _sample_plan()
        edited = cs_review.apply_boundary_edits(plan, toggle_indices=[0])
        self.assertEqual(len(edited.boundaries), 1)
        self.assertEqual(len(edited.rejected), 2)
        self.assertIn(10.0, [r.t for r in edited.rejected])
        self.assertEqual(len(edited.clips), 2)

    def test_promoting_rejected_splits_containing_clip(self) -> None:
        plan = _sample_plan()
        edited = cs_review.apply_boundary_edits(plan, promote_indices=[0])
        self.assertEqual(len(edited.boundaries), 3)
        self.assertEqual(edited.rejected, ())
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips],
            [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0), (32.0, 60.0)],
        )
        # First half of split clip keeps original first_stamp; second half does not copy it.
        self.assertEqual(edited.clips[1].first_stamp, "2001-06-15T12:05:00")
        self.assertIsNone(edited.clips[2].first_stamp)

    def test_overlapping_and_out_of_span_gaps_and_trim_preservation(self) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": float("nan")},
            boundaries=(
                Boundary(0.0, 2.0, "gap", "high", "leading gap"),
                Boundary(10.0, 15.0, "gap", "high", "gap 1"),
                Boundary(12.0, 18.0, "gap", "high", "overlapping gap 2"),
                Boundary(55.0, 60.0, "gap", "high", "trailing gap"),
            ),
            rejected=(),
            clips=(
                PlanClip(1, 5.0, 10.0, (), "2001-06-15T12:00:00", 0.5, 0.25),
                PlanClip(2, 18.0, 50.0, (), "2001-06-15T12:05:00", 0.1, 0.2),
            ),
            tool_version=base.tool_version,
            dropped=(),
        )
        edited = cs_review.apply_boundary_edits(plan)
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips], [(5.0, 10.0), (18.0, 50.0)]
        )
        self.assertEqual(
            (edited.clips[0].trim_head, edited.clips[0].trim_tail), (0.5, 0.25)
        )
        self.assertEqual(
            (edited.clips[1].trim_head, edited.clips[1].trim_tail), (0.1, 0.2)
        )

    def test_empty_list_index_error_message_is_clean(self) -> None:
        base = _sample_plan()
        empty = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(),
            clips=(),
            tool_version=base.tool_version,
            dropped=(),
        )
        with self.assertRaisesRegex(InputError, "no items available"):
            cs_review.apply_boundary_edits(empty, delete_indices=[0])

    def test_promoting_near_edge_flags_short_clip(self) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=base.stamp_box,
            settings={"short_clip": 5.0},
            boundaries=base.boundaries,
            rejected=(Rejected(1.0, "early cut"),),
            clips=base.clips,
            tool_version=base.tool_version,
            dropped=(),
        )
        edited = cs_review.apply_boundary_edits(plan, promote_indices=[0])
        self.assertEqual(edited.clips[0].flags, ("short",))

    def test_empty_clips_uses_full_tape_duration(self) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(Rejected(25.0, "manual"),),
            clips=(),
            tool_version=base.tool_version,
            dropped=(),
        )
        edited = cs_review.apply_boundary_edits(plan, promote_indices=[0])
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips], [(0.0, 25.0), (25.0, 60.0)]
        )

    def test_invalid_indices_raise_input_error(self) -> None:
        plan = _sample_plan()
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, delete_indices=[-1])
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, delete_indices=[5])
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, toggle_indices=[9])
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, promote_indices=[3])
        with self.assertRaises(InputError):
            cs_review.apply_boundary_edits(plan, delete_indices=[0], toggle_indices=[0])

    def test_edited_plan_round_trips_through_plan_from_text(self) -> None:
        plan = _sample_plan()
        edited = cs_review.apply_boundary_edits(
            plan, toggle_indices=[1], promote_indices=[0]
        )
        text = json.dumps(cs_plan.plan_to_doc(edited), indent=2)
        parsed = cs_plan.plan_from_text(text)
        self.assertEqual(parsed.clips, edited.clips)
        self.assertEqual(parsed.boundaries, edited.boundaries)

    def test_editing_unrelated_boundary_does_not_resurrect_dropped_short_span(
        self,
    ) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=base.stamp_box,
            settings={"short_clip": 2.0},
            boundaries=(
                Boundary(10.0, 10.0, "cut", "high", "cut 1"),
                Boundary(10.5, 10.5, "cut", "high", "cut 2"),
                Boundary(30.0, 30.0, "cut", "high", "cut 3"),
            ),
            rejected=(),
            clips=(
                PlanClip(1, 0.0, 10.0, (), "2001-06-15T12:00:00", 0.0, 0.0),
                PlanClip(2, 10.5, 30.0, (), "2001-06-15T12:05:00", 0.0, 0.0),
                PlanClip(3, 30.0, 60.0, (), "2001-06-15T12:10:00", 0.0, 0.0),
            ),
            tool_version=base.tool_version,
            dropped=(Dropped(10.0, 10.5, "0.5 s long, under --min-clip 1 s"),),
        )
        edited = cs_review.apply_boundary_edits(plan, delete_indices=[2])
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips], [(0.0, 10.0), (10.5, 60.0)]
        )
        self.assertEqual(edited.dropped, plan.dropped)

        # Edge-trimmed dropped span between two gaps must not be resurrected either.
        trimmed_plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": 2.0},
            boundaries=(
                Boundary(10.0, 12.0, "gap", "high", "gap 1"),
                Boundary(13.0, 15.0, "gap", "high", "gap 2"),
                Boundary(30.0, 30.0, "cut", "high", "cut 3"),
            ),
            rejected=(),
            clips=(
                PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),
                PlanClip(2, 15.0, 30.0, (), None, 0.0, 0.0),
                PlanClip(3, 30.0, 60.0, (), None, 0.0, 0.0),
            ),
            tool_version=base.tool_version,
            dropped=(Dropped(12.3, 12.8, "0.5 s long, under --min-clip 1 s"),),
        )
        edited_trimmed = cs_review.apply_boundary_edits(
            trimmed_plan, delete_indices=[2]
        )
        self.assertEqual(
            [(c.start, c.end) for c in edited_trimmed.clips],
            [(0.0, 10.0), (15.0, 60.0)],
        )

    def test_out_of_range_promotions_expand_content_span(self) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": 2.0},
            boundaries=(),
            rejected=(
                Rejected(2.0, "at the tape's edge"),
                Rejected(55.0, "at the tape's edge"),
            ),
            clips=(PlanClip(1, 5.0, 50.0, (), "2001-06-15T12:00:00", 0.0, 0.0),),
            tool_version=base.tool_version,
            dropped=(),
        )
        early = cs_review.apply_boundary_edits(plan, promote_indices=[0])
        self.assertEqual(
            [(c.start, c.end) for c in early.clips], [(0.0, 2.0), (2.0, 50.0)]
        )
        late = cs_review.apply_boundary_edits(plan, promote_indices=[1])
        self.assertEqual(
            [(c.start, c.end) for c in late.clips], [(5.0, 55.0), (55.0, 60.0)]
        )
        both = cs_review.apply_boundary_edits(plan, promote_indices=[0, 1])
        self.assertEqual(
            [(c.start, c.end) for c in both.clips],
            [(0.0, 2.0), (2.0, 55.0), (55.0, 60.0)],
        )


class AtomicStateAndReportTests(unittest.TestCase):
    """Atomic plan.json writes, review state loading, and report refresh."""

    def test_save_plan_atomic_replaces_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            original = _sample_plan()
            cs_plan.save_plan(plan_path, original)
            edited = cs_review.apply_boundary_edits(original, delete_indices=[0])
            cs_review.save_plan_atomic(plan_path, edited)
            reloaded = cs_plan.load_plan(plan_path)
            self.assertEqual(len(reloaded.boundaries), 1)
            self.assertEqual(len(reloaded.clips), 2)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_save_plan_atomic_refuses_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text("{}", encoding="utf-8", newline="\n")
            link = Path(tmp) / "plan.json"
            link.symlink_to(real)
            with self.assertRaises(UsageError):
                cs_review.save_plan_atomic(link, _sample_plan())

    def test_save_plan_atomic_cleans_temp_on_replace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            with (
                mock.patch("os.replace", side_effect=OSError("disk full")),
                self.assertRaises(OSError),
            ):
                cs_review.save_plan_atomic(plan_path, _sample_plan())
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_load_review_state_reads_plan_and_thumbnails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _sample_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            jpeg_bytes = b"\xff\xd8\xff\xe0fakejpeg"
            (thumbs / "b01_before.jpg").write_bytes(jpeg_bytes)
            outside = Path(tmp) / "secret.jpg"
            outside.write_bytes(b"secret")
            (thumbs / "b01_after.jpg").symlink_to(outside)

            state = cs_review.load_review_state(run_dir)
            self.assertEqual(state["slug"], "holiday")
            boundaries = state["boundaries"]
            assert isinstance(boundaries, list)
            expected_uri = "data:image/jpeg;base64," + base64.b64encode(
                jpeg_bytes
            ).decode("ascii")
            self.assertEqual(boundaries[0]["thumb_before"], expected_uri)
            # Symlinked thumbnail must never be read.
            self.assertIsNone(boundaries[0]["thumb_after"])
            self.assertIs(state["has_clips_dir"], False)

    def test_load_review_state_rejects_bad_run_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            with self.assertRaises(InputError):
                cs_review.load_review_state(missing)
            empty = Path(tmp) / "empty"
            empty.mkdir()
            with self.assertRaises(InputError):
                cs_review.load_review_state(empty)

    def test_promoting_already_prefixed_and_tiny_span(self) -> None:
        base = _sample_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={},
            boundaries=(Boundary(10.0, 10.0, "cut", "high", "cut"),),
            rejected=(
                Rejected(10.0000001, "promoted: already"),
                Rejected(20.0, "toggled off: old"),
            ),
            clips=base.clips,
            tool_version=base.tool_version,
            dropped=(),
        )
        edited = cs_review.apply_boundary_edits(plan, promote_indices=[0, 1])
        self.assertEqual(edited.boundaries[1].reason, "promoted: already")
        self.assertEqual(edited.boundaries[2].reason, "promoted: old")

    def test_load_review_state_skips_oversize_and_unreadable_thumbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            cs_plan.save_plan(run_dir / "plan.json", _sample_plan())
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"x" * 16)
            (thumbs / "b01_after.jpg").mkdir()
            with mock.patch.object(cs_review, "MAX_THUMB_BYTES", 8):
                state = cs_review.load_review_state(run_dir)
            boundaries = state["boundaries"]
            assert isinstance(boundaries, list)
            self.assertIsNone(boundaries[0]["thumb_before"])
            self.assertIsNone(boundaries[0]["thumb_after"])

            with mock.patch(
                "cs_review.read_regular_bytes", side_effect=OSError("io error")
            ):
                self.assertIsNone(cs_review._read_thumb_data_uri(run_dir, "b01_before"))

    def test_symlinked_thumbs_dir_and_iterdir_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir()
            plan = _sample_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            real_thumbs = Path(tmp) / "real_thumbs"
            real_thumbs.mkdir()
            (real_thumbs / "b01_before.jpg").write_bytes(b"img")
            (run_dir / "thumbs").symlink_to(real_thumbs)

            state = cs_review.load_review_state(run_dir)
            boundaries = state["boundaries"]
            assert isinstance(boundaries, list)
            self.assertIsNone(boundaries[0]["thumb_before"])
            cs_review.remap_thumbnails_atomic(run_dir, plan, plan)
            report = cs_review.refresh_report_atomic(run_dir, plan)
            self.assertNotIn(
                "thumbs/b01_before.jpg", report.read_text(encoding="utf-8")
            )

            with mock.patch.object(Path, "iterdir", side_effect=OSError("denied")):
                self.assertFalse(cs_review._has_clips_dir(run_dir))

    def test_remap_thumbnails_preserves_exact_bytes_across_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _sample_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"B1-BEFORE")
            (thumbs / "b01_after.jpg").write_bytes(b"B1-AFTER")
            (thumbs / "b02_before.jpg").write_bytes(b"B2-BEFORE")
            (thumbs / "b02_after.jpg").write_bytes(b"B2-AFTER")
            (thumbs / "r01_before.jpg").write_bytes(b"REJ1-BEFORE")
            (thumbs / "r01_after.jpg").write_bytes(b"REJ1-AFTER")

            # Toggle boundary 0 off (moves to rejected at t=10.0 -> r01),
            # promote rejected 0 (moves to boundary at t=20.0 -> b01, before b02 at 30..32).
            edited = cs_review.apply_boundary_edits(
                plan, toggle_indices=[0], promote_indices=[0]
            )
            cs_review.remap_thumbnails_atomic(
                run_dir,
                plan,
                edited,
                delete_indices=[],
                toggle_indices=[0],
                promote_indices=[0],
            )
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"REJ1-BEFORE")
            self.assertEqual((thumbs / "b01_after.jpg").read_bytes(), b"REJ1-AFTER")
            self.assertEqual((thumbs / "b02_before.jpg").read_bytes(), b"B2-BEFORE")
            self.assertEqual((thumbs / "b02_after.jpg").read_bytes(), b"B2-AFTER")
            self.assertEqual((thumbs / "r01_before.jpg").read_bytes(), b"B1-BEFORE")
            self.assertEqual((thumbs / "r01_after.jpg").read_bytes(), b"B1-AFTER")

            # Now delete boundary 0 after removing b01_after.jpg to cover missing-source & stale branches.
            (thumbs / "b01_after.jpg").unlink()
            (thumbs / "b02_after.jpg").unlink()
            edited2 = cs_review.apply_boundary_edits(edited, delete_indices=[0])
            cs_review.remap_thumbnails_atomic(
                run_dir, edited, edited2, delete_indices=[0]
            )
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"B2-BEFORE")
            self.assertFalse((thumbs / "b02_before.jpg").exists())

    def test_refresh_report_atomic_writes_updated_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _sample_plan()
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"\xff\xd8\xff")
            report = run_dir / "report.html"
            report.write_text("old", encoding="utf-8", newline="\n")
            updated = cs_review.refresh_report_atomic(run_dir, plan)
            self.assertEqual(updated, report)
            html_text = report.read_text(encoding="utf-8")
            self.assertIn("holiday.mp4", html_text)
            self.assertIn("thumbs/b01_before.jpg", html_text)

    def test_refresh_report_atomic_refuses_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            other = run_dir / "other.html"
            other.write_text("keep", encoding="utf-8", newline="\n")
            (run_dir / "report.html").symlink_to(other)
            with self.assertRaises(UsageError):
                cs_review.refresh_report_atomic(run_dir, _sample_plan())


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
