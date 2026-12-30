#!/usr/bin/env python3
"""The private layers ``read_tool_table`` and ``read_path_lists`` are built from.

These are tested directly rather than only through the public entry points because
each one owns a distinct decision that fails SILENTLY when wrong: the real seams pin
the UTF-8 decode, the validator pins that a wrong-shaped value stops the gate, and
the table/list extractors pin that absent tables yield empty while wrong-shaped
``[tool]`` or ``[tool.<name>]`` entries fail closed with :class:`ConfigError`.
Reaching them through the walk alone would leave several
of those branches provable only by inference.
"""

from __future__ import annotations

import os
import stat
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import pyproject_config as pc
from _fixtures import OTHER_TABLE as _OTHER_TABLE
from _fixtures import TABLE as _TABLE
from _fixtures import never_a_file as _never_a_file
from _fixtures import unreadable as _unreadable


class DefaultSeamsTest(unittest.TestCase):
    """The real filesystem implementations of the injected seams.

    These exist so a consumer never re-types ``read_text(encoding="utf-8")`` and
    gets the encoding wrong on a non-UTF-8 locale. They are tested against real
    temp files rather than pragma'd out: they are public API here, and the whole
    point of owning them centrally is that their behavior is pinned once.
    """

    def test_is_file_true_for_a_file_and_false_for_a_dir(self) -> None:
        with TemporaryDirectory() as tmp:
            here = Path(tmp)
            target = here / "pyproject.toml"
            target.write_text("", encoding="utf-8", newline="")
            self.assertTrue(pc.default_is_file(target))
            self.assertFalse(pc.default_is_file(here))
            self.assertFalse(pc.default_is_file(here / "absent.toml"))

    def test_is_dir_true_for_a_dir_and_false_for_a_file(self) -> None:
        with TemporaryDirectory() as tmp:
            here = Path(tmp)
            target = here / "f.txt"
            target.write_text("", encoding="utf-8", newline="")
            self.assertTrue(pc.default_is_dir(here))
            self.assertFalse(pc.default_is_dir(target))

    def test_read_text_decodes_as_utf8(self) -> None:
        """Explicitly UTF-8, not the locale code page: a pyproject may hold any text."""
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "pyproject.toml"
            target.write_bytes('name = "café"\n'.encode())
            self.assertEqual(pc.default_read_text(target), 'name = "café"\n')


class RequireStringListTest(unittest.TestCase):
    """The list-of-strings validator refuses every other shape."""

    def test_valid_list_passes_through(self) -> None:
        self.assertEqual(
            pc._require_string_list(
                ["a"], key="allow", pyproject=Path("p"), table=_TABLE
            ),
            ["a"],
        )

    def test_not_a_list_raises(self) -> None:
        with self.assertRaises(pc.ConfigError):
            pc._require_string_list("x", key="allow", pyproject=Path("p"), table=_TABLE)

    def test_non_string_element_raises(self) -> None:
        with self.assertRaises(pc.ConfigError):
            pc._require_string_list(
                ["a", 3], key="allow", pyproject=Path("p"), table=_TABLE
            )

    def test_message_names_the_table_the_key_and_the_file(self) -> None:
        """The diagnostic must point at the exact table/key/file to edit."""
        with self.assertRaises(pc.ConfigError) as caught:
            pc._require_string_list(
                3, key="allow", pyproject=Path("/proj/pyproject.toml"), table=_TABLE
            )
        message = str(caught.exception)
        self.assertIn(f"[tool.{_TABLE}]", message)
        self.assertIn("allow", message)
        self.assertIn("pyproject.toml", message)


class ToolTableTest(unittest.TestCase):
    """Extracting [tool.<name>] returns {} when absent and fails closed on non-tables."""

    def test_data_not_a_dict(self) -> None:
        self.assertEqual(pc._tool_table(3, _TABLE), {})

    def test_tool_absent(self) -> None:
        self.assertEqual(pc._tool_table({}, _TABLE), {})

    def test_tool_not_a_dict_raises(self) -> None:
        with self.assertRaises(pc.ConfigError):
            pc._tool_table({"tool": 3}, _TABLE)

    def test_table_not_a_dict_raises(self) -> None:
        with self.assertRaises(pc.ConfigError):
            pc._tool_table({"tool": {_TABLE: 3}}, _TABLE)

    def test_table_absent(self) -> None:
        self.assertEqual(
            pc._tool_table({"tool": {_OTHER_TABLE: {"k": []}}}, _TABLE), {}
        )

    def test_present_table_is_returned(self) -> None:
        self.assertEqual(
            pc._tool_table({"tool": {_TABLE: {"allow": ["a"]}}}, _TABLE),
            {"allow": ["a"]},
        )


class ResolvedListTest(unittest.TestCase):
    """One key resolved against the pyproject's own directory."""

    def test_absent_key_is_empty(self) -> None:
        self.assertEqual(
            pc._resolved_list(
                {}, "allow", base=Path("/base"), pyproject=Path("p"), table=_TABLE
            ),
            [],
        )

    def test_present_key_resolves_against_base(self) -> None:
        base = Path("/base")
        self.assertEqual(
            pc._resolved_list(
                {"allow": ["a/b"]},
                "allow",
                base=base,
                pyproject=Path("p"),
                table=_TABLE,
            ),
            [(base / "a/b").resolve()],
        )

    def test_malformed_value_raises(self) -> None:
        with self.assertRaises(pc.ConfigError):
            pc._resolved_list(
                {"allow": [1]},
                "allow",
                base=Path("/base"),
                pyproject=Path("p"),
                table=_TABLE,
            )


class ReasonTest(unittest.TestCase):
    """``_reason``: what a ConfigError quotes of the underlying error."""

    def test_an_os_error_without_strerror_names_its_type(self) -> None:
        self.assertEqual(pc._reason(PermissionError()), "PermissionError")

    def test_any_other_error_is_quoted_whole(self) -> None:
        self.assertEqual(pc._reason(ValueError("bad value")), "bad value")


class MalformedTableAndOptionalReadTest(unittest.TestCase):
    """Non-table [tool] / [tool.<name>] fail closed, and optional reads detect absence."""

    def test_non_table_tool_raises_config_error(self) -> None:
        base = Path("/proj").resolve()
        with self.assertRaises(pc.ConfigError) as caught:
            pc.read_tool_table(
                Path("/proj"),
                table=_TABLE,
                is_file=lambda p: p == base / "pyproject.toml",
                read_text=lambda _p: "tool = []\n",
            )
        self.assertIn("[tool]", str(caught.exception))

    def test_non_table_tool_entry_raises_config_error(self) -> None:
        base = Path("/proj").resolve()
        with self.assertRaises(pc.ConfigError) as caught:
            pc.read_tool_table(
                Path("/proj"),
                table="sample_tool",
                is_file=lambda p: p == base / "pyproject.toml",
                read_text=lambda _p: '[tool]\nsample_tool = "oops"\n',
            )
        self.assertIn("[tool.sample_tool]", str(caught.exception))

    def test_read_path_lists_if_present_handles_missing_empty_and_populated(
        self,
    ) -> None:
        base = Path("/proj").resolve()
        self.assertIsNone(
            pc.read_path_lists_if_present(
                Path("/proj"),
                table=_TABLE,
                keys=("allow",),
                is_file=_never_a_file,
                read_text=_unreadable,
            )
        )
        self.assertIsNone(
            pc.read_path_lists_if_present(
                Path("/proj"),
                table=_TABLE,
                keys=("allow",),
                is_file=lambda p: p == base / "pyproject.toml",
                read_text=lambda _p: f"[tool.{_OTHER_TABLE}]\nallow = []\n",
            )
        )
        self.assertEqual(
            pc.read_path_lists_if_present(
                Path("/proj"),
                table=_TABLE,
                keys=("allow",),
                is_file=lambda p: p == base / "pyproject.toml",
                read_text=lambda _p: f"[tool.{_TABLE}]\n",
            ),
            {"allow": []},
        )
        self.assertEqual(
            pc.read_path_lists_if_present(
                Path("/proj"),
                table=_TABLE,
                keys=("allow",),
                is_file=lambda p: p == base / "pyproject.toml",
                read_text=lambda _p: f'[tool.{_TABLE}]\nallow = ["sub"]\n',
            ),
            {"allow": [(base / "sub").resolve()]},
        )


class DownwardWalkJunctionPruneTest(unittest.TestCase):
    """Downward ``.gates.toml`` discovery skips junctions, reparse points, and vanished dirs."""

    def test_walk_descendant_gates_skips_junctions_reparse_and_vanished_dirs(
        self,
    ) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve() / "repo"
            kept = repo / "kept"
            junc = repo / "junc"
            rep = repo / "rep"
            for d in (kept, junc, rep):
                d.mkdir(parents=True)
                (d / ".gates.toml").write_text(
                    '[widget_gate]\nexclude = ["x"]\n',
                    encoding="utf-8",
                    newline="\n",
                )
            (repo / ".git").mkdir()
            real_lstat = os.lstat

            def fake_lstat(path: object, *args: object, **kwargs: object) -> object:
                if Path(str(path)) == rep:
                    return types.SimpleNamespace(
                        st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400
                    )
                return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

            with (
                mock.patch.object(
                    os.path,
                    "isjunction",
                    side_effect=lambda p: Path(str(p)) == junc,
                    create=True,
                ),
                mock.patch.object(os, "lstat", side_effect=fake_lstat),
            ):
                sources = pc.read_gate_sources("widget_gate", repo)
            self.assertEqual([s.path for s in sources], [kept / ".gates.toml"])
            import pjcfg_ops

            with mock.patch.object(os, "lstat", side_effect=OSError("gone")):
                self.assertTrue(pjcfg_ops._is_dir_link_or_reparse(kept))

    def test_walk_descendant_gates_skips_symlink_reparse_and_vanished_files(
        self,
    ) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve() / "repo"
            kept = repo / "kept"
            sym = repo / "sym"
            rep = repo / "rep"
            gone = repo / "gone"
            for d in (kept, sym, rep, gone):
                d.mkdir(parents=True)
                (d / ".gates.toml").write_text(
                    '[widget_gate]\nexclude = ["x"]\n',
                    encoding="utf-8",
                    newline="\n",
                )
            (repo / ".git").mkdir()
            real_lstat = os.lstat

            def fake_lstat(path: object, *args: object, **kwargs: object) -> object:
                target = Path(str(path))
                if target == sym / ".gates.toml":
                    return types.SimpleNamespace(
                        st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0
                    )
                if target == rep / ".gates.toml":
                    return types.SimpleNamespace(
                        st_mode=stat.S_IFREG | 0o644, st_file_attributes=0x400
                    )
                if target == gone / ".gates.toml":
                    raise OSError("vanished")
                return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

            with mock.patch.object(os, "lstat", side_effect=fake_lstat):
                sources = pc.read_gate_sources("widget_gate", repo)
            self.assertEqual([s.path for s in sources], [kept / ".gates.toml"])


class StripCoveringForTest(unittest.TestCase):
    """``strip_covering_for`` and ``strip_covering_excludes`` control boundary stripping."""

    def test_strip_covering_for_drops_covering_excludes_while_keeping_narrower(
        self,
    ) -> None:
        root = Path("/proj").resolve()
        parent = root / "parent"
        child = parent / "child"
        bodies = {
            parent / ".gates.toml": (
                '[widget_gate]\nexclude = ["child", "other", "child/inner", "."]\n'
            ),
            child / ".gates.toml": '[widget_gate]\nexclude = ["local"]\n',
        }
        inner_res = pc.read_gate_path_lists(
            "widget_gate",
            child / "inner",
            keys=("exclude",),
            stop=root,
            strip_covering_for=child,
            is_file=bodies.__contains__,
            read_text=bodies.__getitem__,
        )
        self.assertEqual(
            inner_res["exclude"],
            (
                (parent / "other").resolve(),
                (parent / "child" / "inner").resolve(),
                (child / "local").resolve(),
            ),
        )
        unstripped = pc.read_gate_path_lists(
            "widget_gate",
            child,
            keys=("exclude",),
            stop=root,
            strip_covering_excludes=False,
            is_file=bodies.__contains__,
            read_text=bodies.__getitem__,
        )
        self.assertIn(child, unstripped["exclude"])
