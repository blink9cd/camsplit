"""Additional edge-case tests for cs_review thumbnail rollback and symlink guards."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_ROOT / "src")]

import cs_plan  # noqa: E402 - follows sys.path setup above
import cs_review  # noqa: E402 - same
from cs_errors import UsageError  # noqa: E402 - same
from cs_plan import Plan, PlanClip, TapeId  # noqa: E402 - same
from cs_types import Boundary, Dropped, Rejected  # noqa: E402 - same


def _two_boundary_plan() -> Plan:
    """Build a minimal plan with two boundaries and one rejected candidate."""
    return Plan(
        tape=TapeId("tape.mp4", 1024, 60.0, "a" * 64),
        slug="tape",
        stamp_box=None,
        settings={"short_clip": 2.0},
        boundaries=(
            Boundary(10.0, 10.0, "cut", "high", "cut 1"),
            Boundary(30.0, 30.0, "cut", "high", "cut 2"),
        ),
        rejected=(Rejected(20.0, "low score"),),
        clips=(
            PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),
            PlanClip(2, 10.0, 30.0, (), None, 0.0, 0.0),
            PlanClip(3, 30.0, 60.0, (), None, 0.0, 0.0),
        ),
        tool_version="0.4.0",
        dropped=(),
    )


class RemapThumbnailsRollbackTests(unittest.TestCase):
    """Symlink refusal before mutation and rollback on partial write failure."""

    def test_symlink_destination_refuses_before_writing_any_thumbnail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _two_boundary_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"B1")
            (thumbs / "b02_before.jpg").write_bytes(b"B2")
            (thumbs / "r01_before.jpg").write_bytes(b"REJ1")
            outside = run_dir / "outside.jpg"
            outside.write_bytes(b"OUTSIDE")
            # Promote r01 (t=20) -> b01 while b01_after is a symlink; b01_before must not change.
            (thumbs / "r01_after.jpg").write_bytes(b"REJ1-AFTER")
            (thumbs / "b01_after.jpg").symlink_to(outside)

            edited = cs_review.apply_boundary_edits(
                plan, toggle_indices=[0], promote_indices=[0]
            )
            with self.assertRaises(UsageError):
                cs_review.remap_thumbnails_atomic(
                    run_dir, plan, edited, toggle_indices=[0], promote_indices=[0]
                )
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"B1")
            self.assertEqual(outside.read_bytes(), b"OUTSIDE")

    def test_partial_write_failure_restores_overwritten_and_unlinks_new_thumbs(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _two_boundary_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            # b01_before exists (will be overwritten), r01_after exists (will create new b01_after),
            # b02_before exists (will fail on write).
            (thumbs / "b01_before.jpg").write_bytes(b"ORIG-B1")
            (thumbs / "b02_before.jpg").write_bytes(b"ORIG-B2")
            (thumbs / "r01_before.jpg").write_bytes(b"NEW-REJ1-BEFORE")
            (thumbs / "r01_after.jpg").write_bytes(b"NEW-REJ1-AFTER")

            edited = cs_review.apply_boundary_edits(
                plan, toggle_indices=[0], promote_indices=[0]
            )
            real_write = cs_review._atomic_write_bytes
            calls = 0

            def _fail_third(target: Path, payload: bytes, *, prefix: str) -> None:
                nonlocal calls
                if prefix == ".thumb-":
                    calls += 1
                    if calls == 3:
                        raise OSError("disk full")
                real_write(target, payload, prefix=prefix)

            with (
                mock.patch.object(
                    cs_review, "_atomic_write_bytes", side_effect=_fail_third
                ),
                self.assertRaises(OSError),
            ):
                cs_review.remap_thumbnails_atomic(
                    run_dir, plan, edited, toggle_indices=[0], promote_indices=[0]
                )
            # Both overwritten b01_before and newly created b01_after are rolled back.
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"ORIG-B1")
            self.assertFalse((thumbs / "b01_after.jpg").exists())
            self.assertEqual((thumbs / "b02_before.jpg").read_bytes(), b"ORIG-B2")

    def test_oversize_or_unreadable_existing_thumb_aborts_before_any_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = _two_boundary_plan()
            cs_plan.save_plan(run_dir / "plan.json", plan)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"ORIG-B1")
            (thumbs / "b01_after.jpg").write_bytes(b"X" * 32)
            (thumbs / "b02_before.jpg").write_bytes(b"ORIG-B2")
            (thumbs / "r01_before.jpg").write_bytes(b"REJ1-B")
            (thumbs / "r01_after.jpg").write_bytes(b"REJ1-A")

            edited = cs_review.apply_boundary_edits(
                plan, toggle_indices=[0], promote_indices=[0]
            )
            with (
                mock.patch.object(cs_review, "MAX_THUMB_BYTES", 16),
                self.assertRaises(UsageError),
            ):
                cs_review.remap_thumbnails_atomic(
                    run_dir, plan, edited, toggle_indices=[0], promote_indices=[0]
                )
            # No write occurred, and the oversize pre-existing thumbnail was not deleted.
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"ORIG-B1")
            self.assertEqual((thumbs / "b01_after.jpg").read_bytes(), b"X" * 32)

            # Unreadable / non-regular existing destination (a directory) also aborts cleanly.
            (thumbs / "b01_after.jpg").unlink()
            (thumbs / "b01_after.jpg").mkdir()
            with self.assertRaises(OSError):
                cs_review.remap_thumbnails_atomic(
                    run_dir, plan, edited, toggle_indices=[0], promote_indices=[0]
                )
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"ORIG-B1")
            self.assertTrue((thumbs / "b01_after.jpg").is_dir())


class DroppedSpanEdgeTests(unittest.TestCase):
    """Dropped-span containment rules when clips are empty or adjacent drops merge."""

    def test_empty_clips_with_dropped_span_keeps_large_promoted_clip(self) -> None:
        base = _two_boundary_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(Rejected(25.0, "manual"),),
            clips=(),
            tool_version=base.tool_version,
            dropped=(Dropped(10.0, 10.5, "0.5 s long"),),
        )
        edited = cs_review.apply_boundary_edits(plan, promote_indices=[0])
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips], [(0.0, 25.0), (25.0, 60.0)]
        )

    def test_merging_two_adjacent_dropped_spans_creates_a_clip(self) -> None:
        base = _two_boundary_plan()
        plan = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": 2.0},
            boundaries=(
                Boundary(10.0, 10.0, "cut", "high", "cut 1"),
                Boundary(10.5, 10.5, "cut", "high", "cut 2"),
                Boundary(11.0, 11.0, "cut", "high", "cut 3"),
            ),
            rejected=(),
            clips=(
                PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),
                PlanClip(2, 11.0, 60.0, (), None, 0.0, 0.0),
            ),
            tool_version=base.tool_version,
            dropped=(
                Dropped(10.0, 10.5, "0.5 s long"),
                Dropped(10.5, 11.0, "0.5 s long"),
            ),
        )
        edited = cs_review.apply_boundary_edits(plan, delete_indices=[1])
        self.assertEqual(
            [(c.start, c.end) for c in edited.clips],
            [(0.0, 10.0), (10.0, 11.0), (11.0, 60.0)],
        )

    def test_dropped_span_honors_edge_cap_setting_and_fallback(self) -> None:
        base = _two_boundary_plan()
        common_boundaries = (
            Boundary(10.0, 12.0, "gap", "high", "gap 1"),
            Boundary(13.0, 15.0, "gap", "high", "gap 2"),
            Boundary(30.0, 30.0, "cut", "high", "cut 3"),
        )
        common_clips = (
            PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),
            PlanClip(2, 15.0, 30.0, (), None, 0.0, 0.0),
            PlanClip(3, 30.0, 60.0, (), None, 0.0, 0.0),
        )
        dropped = (Dropped(12.3, 12.8, "0.5 s long"),)
        # Tight edge_cap (0.2 s) rejects [12.0, 13.0] as dropped because head margin is 0.3 s.
        tight = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": 2.0, "edge_cap": 0.2},
            boundaries=common_boundaries,
            rejected=(),
            clips=common_clips,
            tool_version=base.tool_version,
            dropped=dropped,
        )
        edited_tight = cs_review.apply_boundary_edits(tight, delete_indices=[2])
        self.assertEqual(
            [(c.start, c.end) for c in edited_tight.clips],
            [(0.0, 10.0), (12.0, 13.0), (15.0, 60.0)],
        )
        # Invalid edge_cap (bool) falls back to 1.5 s, so [12.0, 13.0] stays dropped.
        bad_cap = Plan(
            tape=base.tape,
            slug=base.slug,
            stamp_box=None,
            settings={"short_clip": 2.0, "edge_cap": True},
            boundaries=common_boundaries,
            rejected=(),
            clips=common_clips,
            tool_version=base.tool_version,
            dropped=dropped,
        )
        edited_bad = cs_review.apply_boundary_edits(bad_cap, delete_indices=[2])
        self.assertEqual(
            [(c.start, c.end) for c in edited_bad.clips],
            [(0.0, 10.0), (15.0, 60.0)],
        )

    def test_validate_indices_rejects_bool_index(self) -> None:
        import cs_review_edits
        from cs_errors import InputError

        with self.assertRaises(InputError):
            cs_review_edits.validate_indices([True], 3, "delete")


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
