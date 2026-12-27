"""Tests for cs_plan: the plan file round-trips, refuses bad edits, and knows its tape."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_plan  # noqa: E402 - import follows the sys.path bootstrap above
from _plan_fixtures import FACTS, HEX, TempCase, decision, sample_doc, sample_plan  # noqa: E402
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap


class DocCase(TempCase):
    """A case that edits the sample plan's JSON and loads it back from a file."""

    def doc(self) -> dict[str, Any]:
        """The JSON document of the sample plan, as a hand-editor sees it."""
        return sample_doc()

    def load(self, doc: object) -> cs_plan.Plan:
        """Write `doc` to a fresh file and load it."""
        path = self.dir / "edited.json"
        path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        return cs_plan.load_plan(path)


class BuildTests(unittest.TestCase):
    def test_build_maps_clip_fields_and_formats_the_stamp(self) -> None:
        clips = sample_plan().clips
        self.assertEqual(clips[0].first_stamp, "1997-06-14T15:41:07")
        self.assertIsNone(clips[1].first_stamp)
        self.assertEqual((clips[0].trim_head, clips[0].trim_tail), (0.25, 0.5))
        self.assertEqual(clips[1].flags, ("short",))

    def test_trims_default_to_zero(self) -> None:
        clip = cs_plan.PlanClip(1, 0.0, 1.0, (), None)
        self.assertEqual((clip.trim_head, clip.trim_tail), (0.0, 0.0))

    def test_build_plan_sorts_and_renumbers_out_of_order_clips(self) -> None:
        base = decision()
        reversed_decision = cs_plan.Decision(
            base.boundaries, base.rejected, tuple(reversed(base.clips)), base.dropped
        )
        plan = cs_plan.build_plan(
            sample_plan().tape, "slug", None, reversed_decision, {}, "0.1"
        )
        self.assertEqual(
            [(c.index, c.start, c.end) for c in plan.clips],
            [(1, 0.0, 10.0), (2, 11.5, 30.0)],
        )

    def test_plan_to_doc_sorts_and_renumbers_out_of_order_clips(self) -> None:
        base = sample_plan()
        scrambled = cs_plan.Plan(
            base.tape,
            base.slug,
            base.stamp_box,
            base.settings,
            base.boundaries,
            base.rejected,
            tuple(reversed(base.clips)),
            base.tool_version,
            base.dropped,
        )
        doc = cs_plan.plan_to_doc(scrambled)
        clips = doc["clips"]
        assert isinstance(clips, list)
        self.assertEqual(
            [(c["index"], c["start"], c["end"]) for c in clips],
            [(1, 0.0, 10.0), (2, 11.5, 30.0)],
        )


class RoundTripTests(DocCase):
    def test_save_then_load_is_unchanged(self) -> None:
        cs_plan.save_plan(self.path, sample_plan())
        self.assertEqual(cs_plan.load_plan(self.path), sample_plan())

    def test_layout_matches_the_documented_keys(self) -> None:
        cs_plan.save_plan(self.path, sample_plan())
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(doc["schema"], cs_plan.SCHEMA_VERSION)
        self.assertEqual(doc["stamp_box"], [40, 400, 220, 60])
        self.assertEqual(doc["clips"][0]["first_stamp"], "1997-06-14T15:41:07")
        self.assertEqual(doc["tape"]["head_sha256"], HEX)

    def test_dropped_spans_are_written_under_their_own_key(self) -> None:
        cs_plan.save_plan(self.path, sample_plan())
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(
            doc["dropped"],
            [
                {
                    "start": 10.2,
                    "end": 10.6,
                    "reason": "0.4 s long, under --min-clip 1 s",
                }
            ],
        )
        self.assertEqual(len(cs_plan.load_plan(self.path).dropped), 1)

    def test_a_plan_written_before_dropped_existed_loads_with_none(self) -> None:
        doc = self.doc()
        del doc["dropped"]
        self.assertEqual(self.load(doc).dropped, ())

    def test_null_stamp_box_round_trips(self) -> None:
        doc = self.doc()
        doc["stamp_box"] = None
        self.assertIsNone(self.load(doc).stamp_box)


class HandEditTests(DocCase):
    def test_deleting_a_clip_renumbers_the_rest(self) -> None:
        doc = self.doc()
        del doc["clips"][0]
        clips = self.load(doc).clips
        self.assertEqual([(c.index, c.start) for c in clips], [(1, 11.5)])

    def test_clips_are_renumbered_in_start_order(self) -> None:
        doc = self.doc()
        doc["clips"].reverse()
        clips = self.load(doc).clips
        self.assertEqual([(c.index, c.start) for c in clips], [(1, 0.0), (2, 11.5)])

    def test_moving_an_end_is_kept(self) -> None:
        doc = self.doc()
        doc["clips"][0]["end"] = 9
        self.assertEqual(self.load(doc).clips[0].end, 9.0)

    def test_trims_may_be_omitted(self) -> None:
        doc = self.doc()
        del doc["clips"][0]["trim_head"], doc["clips"][0]["trim_tail"]
        clip = self.load(doc).clips[0]
        self.assertEqual((clip.trim_head, clip.trim_tail), (0.0, 0.0))

    def test_date_boundary_kinds_load(self) -> None:
        for kind in ("cut+date", "date"):
            with self.subTest(kind=kind):
                doc = self.doc()
                doc["boundaries"][0]["kind"] = kind
                self.assertEqual(self.load(doc).boundaries[0].kind, kind)


def _leaf_paths(
    value: object, path: tuple[str | int, ...] = ()
) -> list[tuple[str | int, ...]]:
    """Every path from the document's root to a leaf, an empty list, or an empty object."""
    if isinstance(value, dict) and value:
        return [p for k, v in value.items() for p in _leaf_paths(v, (*path, k))]
    if isinstance(value, list) and value:
        return [p for i, v in enumerate(value) for p in _leaf_paths(v, (*path, i))]
    return [path]


_JSON = st.recursive(
    st.none() | st.booleans() | st.floats() | st.integers() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(), inner, max_size=3)
    ),
    max_leaves=10,
)


def _replace(doc: Any, path: tuple[str | int, ...], value: object) -> Any:
    """`doc` with the leaf at `path` replaced by `value`."""
    target = doc
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return doc


class FuzzTests(unittest.TestCase):
    @settings(max_examples=300, deadline=None)
    @given(st.sampled_from(_leaf_paths(sample_doc())), _JSON)
    def test_fuzz_plan_from_text(
        self, path: tuple[str | int, ...], value: object
    ) -> None:
        # One leaf of a valid plan becomes arbitrary JSON: the result is refused by name,
        # or it is a plan that writes out and reads back to itself.
        text = json.dumps(_replace(sample_doc(), path, value))
        try:
            plan = cs_plan.plan_from_text(text)
        except InputError:
            return
        again = cs_plan.plan_from_text(json.dumps(cs_plan.plan_to_doc(plan)))
        self.assertEqual(again, plan)

    @settings(max_examples=100, deadline=None)
    @given(_JSON)
    def test_arbitrary_json_is_refused(self, value: object) -> None:
        # Arbitrary JSON lacks the schema key, so it can only be refused, never crash.
        with self.assertRaises(InputError):
            cs_plan.plan_from_text(json.dumps(value))

    @settings(max_examples=100, deadline=None)
    @given(st.text())
    def test_any_unclosed_array_is_refused(self, text: str) -> None:
        with self.assertRaises(InputError):
            cs_plan.plan_from_text("[" + text)


class PublishTests(TempCase):
    """save_plan's own mapping of a taken name; the publish route is cs_publish's."""

    def assert_only(self, *names: str) -> None:
        """The scratch folder holds exactly `names`: no temp file was left behind."""
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(names))

    def test_save_refuses_an_existing_path(self) -> None:
        self.path.write_text("keep", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(UsageError, "a plan is never overwritten"):
            cs_plan.save_plan(self.path, sample_plan())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "keep")
        self.assert_only("plan.json")

    def test_target_created_after_the_temp_survives(self) -> None:
        real = os.link

        def race(src: Path, dst: Path) -> None:
            Path(dst).write_text("theirs", encoding="utf-8", newline="\n")
            real(src, dst)

        with mock.patch.object(os, "link", side_effect=race):
            with self.assertRaises(UsageError):
                cs_plan.save_plan(self.path, sample_plan())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "theirs")
        self.assert_only("plan.json")

    def test_fallback_refuses_an_existing_path(self) -> None:
        self.path.write_text("keep", encoding="utf-8", newline="\n")
        no_links = OSError(errno.EPERM, "hard links not supported")
        with mock.patch.object(os, "link", side_effect=no_links):
            with self.assertRaises(UsageError):
                cs_plan.save_plan(self.path, sample_plan())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "keep")
        self.assert_only("plan.json")

    def test_save_publishes_a_plan_that_loads_back(self) -> None:
        cs_plan.save_plan(self.path, sample_plan())
        self.assertEqual(cs_plan.load_plan(self.path), sample_plan())
        self.assert_only("plan.json")

    def test_unserializable_data_writes_nothing(self) -> None:
        with self.assertRaises(TypeError):
            cs_plan.write_json_atomic(self.path, {"a": object()})
        self.assert_only()


class TapeTests(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.tape = self.dir / "tape.mp4"
        self.tape.write_bytes(b"\x00\x01" * 1000)

    def test_tape_id_hashes_the_whole_short_file(self) -> None:
        tid = cs_plan.tape_id(self.tape, FACTS)
        expected = hashlib.sha256(self.tape.read_bytes()).hexdigest()
        self.assertEqual(tid, cs_plan.TapeId("tape.mp4", 2000, 30.0, expected))

    def test_tape_id_hashes_only_the_head(self) -> None:
        with mock.patch.object(cs_plan, "HEAD_HASH_BYTES", 10):
            tid = cs_plan.tape_id(self.tape, FACTS)
        self.assertEqual(
            tid.head_sha256, hashlib.sha256(self.tape.read_bytes()[:10]).hexdigest()
        )

    def plan_for_tape(self) -> cs_plan.Plan:
        """A plan whose tape identity is this case's tape."""
        tid = cs_plan.tape_id(self.tape, FACTS)
        return cs_plan.build_plan(tid, "s", None, decision(), {}, "0.1.0")

    def test_matching_tape_passes_within_one_frame(self) -> None:
        near = ProbeFacts(30.0 + 0.9 / 25.0, 25.0, 720, 576, True)
        cs_plan.check_plan_matches(self.plan_for_tape(), self.tape, near)

    def test_duration_beyond_one_frame_is_a_different_tape(self) -> None:
        far = ProbeFacts(30.0 + 1.5 / 25.0, 25.0, 720, 576, True)
        with self.assertRaisesRegex(InputError, "plan is for a different tape"):
            cs_plan.check_plan_matches(self.plan_for_tape(), self.tape, far)

    def test_size_change_is_a_different_tape(self) -> None:
        plan = self.plan_for_tape()
        self.tape.write_bytes(b"\x00\x01" * 1001)
        with self.assertRaisesRegex(InputError, "plan is for a different tape"):
            cs_plan.check_plan_matches(plan, self.tape, FACTS)

    def test_head_change_is_a_different_tape(self) -> None:
        plan = self.plan_for_tape()
        self.tape.write_bytes(b"\x02\x01" * 1000)
        with self.assertRaisesRegex(InputError, "plan is for a different tape"):
            cs_plan.check_plan_matches(plan, self.tape, FACTS)

    def test_renamed_tape_still_matches(self) -> None:
        plan = self.plan_for_tape()
        renamed = self.dir / "renamed.mp4"
        os.link(self.tape, renamed)
        cs_plan.check_plan_matches(plan, renamed, FACTS)

    def test_bad_frame_rates_are_refused(self) -> None:
        for fps in (0.0, -25.0, float("nan"), float("inf")):
            with self.subTest(fps=fps):
                bad = ProbeFacts(30.0, fps, 720, 576, True)
                with self.assertRaisesRegex(InputError, "frame rate"):
                    cs_plan.check_plan_matches(self.plan_for_tape(), self.tape, bad)

    def test_non_finite_duration_is_refused(self) -> None:
        for duration in (float("nan"), float("inf")):
            with self.subTest(duration=duration):
                bad = ProbeFacts(duration, 25.0, 720, 576, True)
                with self.assertRaisesRegex(InputError, "duration"):
                    cs_plan.check_plan_matches(self.plan_for_tape(), self.tape, bad)


class ReadRegularBytesTests(TempCase):
    """Hardening checks for cs_plan.read_regular_bytes."""

    def test_rejects_windows_reparse_point(self) -> None:
        target = self.dir / "reparse.json"
        target.write_bytes(b"{}")
        fake_lstat = SimpleNamespace(
            st_mode=stat.S_IFREG | 0o644,
            st_file_attributes=0x400,
            st_dev=1,
            st_ino=10,
        )
        with (
            mock.patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, create=True),
            mock.patch.object(os, "lstat", return_value=fake_lstat),
            self.assertRaises(OSError) as ctx,
        ):
            cs_plan.read_regular_bytes(target, max_bytes=64)
        self.assertEqual(ctx.exception.errno, errno.ELOOP)

    def test_rejects_zero_inode_when_o_nofollow_absent(self) -> None:
        target = self.dir / "zero-ino.json"
        target.write_bytes(b"{}")
        for l_ino, f_ino in ((0, 10), (10, 0), (0, 0)):
            with self.subTest(l_ino=l_ino, f_ino=f_ino):
                fake_lstat = SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644,
                    st_file_attributes=0,
                    st_dev=1,
                    st_ino=l_ino,
                )
                fake_fstat = SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644, st_dev=1, st_ino=f_ino
                )
                with (
                    mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
                    mock.patch.object(os, "lstat", return_value=fake_lstat),
                    mock.patch.object(os, "fstat", return_value=fake_fstat),
                    self.assertRaises(OSError) as ctx,
                ):
                    cs_plan.read_regular_bytes(target, max_bytes=64)
                self.assertEqual(ctx.exception.errno, errno.ELOOP)

    def test_rejects_dev_ino_swap_when_o_nofollow_absent(self) -> None:
        target = self.dir / "swapped.json"
        target.write_bytes(b"{}")
        for l_id, f_id in (((1, 10), (1, 99)), ((1, 10), (2, 10))):
            with self.subTest(l_id=l_id, f_id=f_id):
                fake_lstat = SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644,
                    st_file_attributes=0,
                    st_dev=l_id[0],
                    st_ino=l_id[1],
                )
                fake_fstat = SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644, st_dev=f_id[0], st_ino=f_id[1]
                )
                with (
                    mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
                    mock.patch.object(os, "lstat", return_value=fake_lstat),
                    mock.patch.object(os, "fstat", return_value=fake_fstat),
                    self.assertRaises(OSError) as ctx,
                ):
                    cs_plan.read_regular_bytes(target, max_bytes=64)
                self.assertEqual(ctx.exception.errno, errno.ELOOP)

    def test_rejects_non_regular_at_lstat_and_fstat(self) -> None:
        with self.assertRaises(OSError) as ctx:
            cs_plan.read_regular_bytes(self.dir, max_bytes=64)
        self.assertEqual(ctx.exception.errno, errno.EINVAL)

        target = self.dir / "swapped-fifo.json"
        target.write_bytes(b"{}")
        fake_fstat = SimpleNamespace(st_mode=stat.S_IFIFO | 0o644, st_dev=1, st_ino=10)
        with (
            mock.patch.object(os, "fstat", return_value=fake_fstat),
            self.assertRaises(OSError) as ctx2,
        ):
            cs_plan.read_regular_bytes(target, max_bytes=64)
        self.assertEqual(ctx2.exception.errno, errno.EINVAL)


if __name__ == "__main__":
    unittest.main()
