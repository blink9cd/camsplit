"""No ffmpeg or ffprobe input in src/ is opened without cs_probe.input_args ahead of it.

test_cs_input_args checks each reader known today; this scan finds a reader added later.
It reads every module under src/ as a syntax tree and looks at each list or tuple
literal holding an `ffmpeg_file(...)` call, the one form an argv names a file in:
`cs_proc.ffmpeg_file`, under any name `cs_proc` is imported as, or a bare name
imported with `from cs_proc import ffmpeg_file`. The rule is kept narrow, so an output
is never taken for an input:

- An element's text is its value when it is a str constant, or a name bound once at
  the module's top level to a str constant; any other element has no text.
- An `ffmpeg_file(x)` is an input when the element before it reads `"-i"` (ffmpeg's
  input flag), or when its literal also holds a flag only ffprobe takes (FFPROBE_FLAGS,
  or any starting FFPROBE_PREFIX): an ffprobe call, whose every file is an input.
- Outside an ffprobe call, an `ffmpeg_file(x)` with no element before it, or one with
  no text (a parameter, a local, a call, a starred list), is flagged: what it follows
  cannot be read, so whether it is an input cannot be told from an output. Such an
  argv is to be written with its flags as constants.
- An input must have, in the same literal, after the input before it, a starred
  `input_args(...)` call (`*cs_probe.input_args(x, ...)`, or `*input_args(x, ...)`
  inside cs_probe or under `from cs_probe import input_args`) whose first argument is
  the same expression `x`. So two whitelists ahead of two inputs cover only the first.
- Every element reading `"-i"` is followed by an `ffmpeg_file(...)` call or `"pipe:0"`,
  so no input slips past the rule above by being named some other way.
- An `ffmpeg_file(...)` outside any literal cannot be told from an output by its
  neighbors, so each one must be listed in OUTSIDE_A_LITERAL.

A file camsplit wrote itself is no tape and no clip, so the reads of those are listed in
OWN_OUTPUT_READS instead. Each entry of both lists names how many reads it covers, and
the scan must find exactly that many: a listed function that stops doing what it is
listed for, or does it once more, fails the scan, so neither list can silently grow.
"""

from __future__ import annotations

import ast
import sys
import unittest
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path[:0] = [str(SRC)]

Key = tuple[str, str]

#: Functions that read a file camsplit wrote itself, (module, function): how many such
#: reads each makes, and what it reads.
OWN_OUTPUT_READS: Mapping[Key, tuple[int, str]] = {
    # compare --audio's length probe and level measure: compare's own WAV, read as -f wav.
    ("cs_compare_audio", "duration_probe_argv"): (1, "compare's own WAV"),
    ("cs_compare_audio", "levels_argv"): (1, "compare's own WAV"),
    # compare's check of the side-by-side video it rendered itself.
    ("cs_compare", "stack_probe_argv"): (1, "compare's own side-by-side video"),
    # synth's encode, muxing in the WAV it wrote a moment before.
    ("cs_synth_write", "write_tape"): (1, "synth's own WAV"),
    # poster muxers reading the JPEG thumbnail camsplit extracted itself, as -f image2.
    ("cs_poster", "mux_poster_argv"): (1, "poster's own JPEG"),
    ("cs_compile_poster", "mux_chapters_argv"): (1, "compile's own poster JPEG"),
}
#: Functions whose `ffmpeg_file(...)` sits outside any literal, each an output: how many
#: such calls each makes, and what they write.
OUTSIDE_A_LITERAL: Mapping[Key, tuple[int, str]] = {
    # compare's still PNGs, appended one output at a time.
    ("cs_compare", "_still_outputs"): (1, "compare's still PNG outputs"),
}
#: Fewer whitelisted inputs than this means the scan matched nothing it should.
MIN_CHECKED_INPUTS = 12
#: The start of every ffprobe `-show_...` flag, each of which ffmpeg does not take.
FFPROBE_PREFIX = "-show_"
#: The other ffprobe flags that mark a literal as an ffprobe call.
FFPROBE_FLAGS = frozenset({"-count_frames", "-count_packets", "-read_intervals"})


class _Spellings:
    """How one module may name ffmpeg_file and input_args, and its str constants."""

    def __init__(self, module: str, tree: ast.Module) -> None:
        self.file_owners = {"cs_proc"}
        self.file_names = {"ffmpeg_file"} if module == "cs_proc" else set()
        self.args_owners = {"cs_probe"}
        self.args_names = {"input_args"} if module == "cs_probe" else set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "cs_proc":
                        self.file_owners.add(alias.asname or alias.name)
                    elif alias.name == "cs_probe":
                        self.args_owners.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if node.module == "cs_proc" and alias.name == "ffmpeg_file":
                        self.file_names.add(alias.asname or alias.name)
                    elif node.module == "cs_probe" and alias.name == "input_args":
                        self.args_names.add(alias.asname or alias.name)
        self.constants = _constants(tree)

    def text(self, node: ast.AST | None) -> str | None:
        """`node`'s str value, a constant's or a top-level name's; None otherwise."""
        if isinstance(node, ast.Name):
            return self.constants.get(node.id)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return None

    def is_file(self, node: ast.AST | None) -> bool:
        return _is_call_to(node, "ffmpeg_file", self.file_owners, self.file_names)

    def whitelists(self, node: ast.AST, target: ast.expr) -> bool:
        """Whether `node` is `*input_args(target, ...)` as this module may spell it."""
        if not isinstance(node, ast.Starred):
            return False
        call = node.value
        if not isinstance(call, ast.Call) or not call.args:
            return False
        spelled = _is_call_to(call, "input_args", self.args_owners, self.args_names)
        return spelled and ast.dump(call.args[0]) == ast.dump(target)


def _constants(tree: ast.Module) -> dict[str, str]:
    """Each name bound once at `tree`'s top level, and only to a str constant."""
    values: dict[str, str | None] = {}
    bound: Counter[str] = Counter()
    for stmt in tree.body:
        target: ast.expr
        value: ast.expr | None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign):
            target, value = stmt.target, stmt.value
        else:
            continue
        if isinstance(target, ast.Name):
            bound[target.id] += 1
            text = value.value if isinstance(value, ast.Constant) else None
            values[target.id] = text if isinstance(text, str) else None
    return {
        name: value
        for name, value in values.items()
        if value is not None and bound[name] == 1
    }


def _is_call_to(
    node: ast.AST | None, name: str, owners: set[str], bare: set[str]
) -> bool:
    """Whether `node` calls `owner.name` for an owner in `owners`, or a name in `bare`."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in bare
    return (
        isinstance(func, ast.Attribute)
        and func.attr == name
        and isinstance(func.value, ast.Name)
        and func.value.id in owners
    )


class _Found:
    """What the scan of every module turned up."""

    def __init__(self) -> None:
        self.checked: list[str] = []
        self.bad: list[str] = []
        self.listed_used: Counter[Key] = Counter()
        self.outside_used: Counter[Key] = Counter()


def _functions(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    """Each node of `tree` with the name of the function it sits in, or `<module>`."""
    stack: list[tuple[str, ast.AST]] = [("<module>", tree)]
    while stack:
        where, node = stack.pop()
        yield where, node
        inner = node.name if isinstance(node, ast.FunctionDef) else where
        stack += [(inner, child) for child in ast.iter_child_nodes(node)]


def _is_ffprobe(texts: list[str | None]) -> bool:
    return any(
        t is not None and (t.startswith(FFPROBE_PREFIX) or t in FFPROBE_FLAGS)
        for t in texts
    )


def _scan_literal(
    spell: _Spellings, at: Key, elts: list[ast.expr], found: _Found
) -> None:
    """Check one literal's inputs and its `-i` flags; `at` is (module, function)."""
    texts = [spell.text(e) for e in elts]
    ffprobe = _is_ffprobe(texts)
    last_input = -1
    for i, elt in enumerate(elts):
        label = f"{at[0]}.{at[1]} line {elt.lineno}"
        after = elts[i + 1] if i + 1 < len(elts) else None
        if texts[i] == "-i" and not (
            spell.is_file(after) or spell.text(after) == "pipe:0"
        ):
            found.bad.append(f"{label}: -i names its input some other way")
        if not spell.is_file(elt):
            continue
        before = texts[i - 1] if i else None
        if not ffprobe and before is None:
            found.bad.append(f"{label}: what ffmpeg_file follows cannot be read")
            continue
        if not (ffprobe or before == "-i"):
            continue
        assert isinstance(elt, ast.Call)
        window = elts[last_input + 1 : i]
        last_input = i
        if any(spell.whitelists(e, elt.args[0]) for e in window):
            found.checked.append(label)
        elif at in OWN_OUTPUT_READS:
            found.listed_used[at] += 1
        else:
            found.bad.append(f"{label}: an input with no input_args before it")


def _scan(module: str, tree: ast.Module, found: _Found) -> None:
    """Check every literal of one module, and every ffmpeg_file outside one."""
    spell = _Spellings(module, tree)
    in_literal: set[int] = set()
    calls: list[tuple[str, ast.AST]] = []
    for where, node in _functions(tree):
        if isinstance(node, ast.List | ast.Tuple):
            in_literal |= {id(e) for e in node.elts}
            _scan_literal(spell, (module, where), node.elts, found)
        elif spell.is_file(node):
            calls.append((where, node))
    for where, node in calls:
        if id(node) in in_literal:
            continue
        if (module, where) in OUTSIDE_A_LITERAL:
            found.outside_used[(module, where)] += 1
        else:
            line = getattr(node, "lineno", 0)
            found.bad.append(
                f"{module}.{where} line {line}: ffmpeg_file outside a list"
            )


def scan(src: Path = SRC) -> _Found:
    """The scan of every module under `src`."""
    found = _Found()
    for path in sorted(src.glob("*.py")):
        _scan(path.stem, ast.parse(path.read_text(encoding="utf-8")), found)
    return found


def allowlist_drift(found: _Found) -> list[str]:
    """Each list entry whose count of reads differs from the count the scan found."""
    drift = []
    for title, listed, used in (
        ("OWN_OUTPUT_READS", OWN_OUTPUT_READS, found.listed_used),
        ("OUTSIDE_A_LITERAL", OUTSIDE_A_LITERAL, found.outside_used),
    ):
        for key, (want, _why) in sorted(listed.items()):
            if used[key] != want:
                where = f"{key[0]}.{key[1]}"
                drift.append(f"{title} {where}: listed for {want}, found {used[key]}")
    return drift


class InputReadScanTests(unittest.TestCase):
    found: _Found

    @classmethod
    def setUpClass(cls) -> None:
        cls.found = scan()

    def test_every_input_has_input_args_before_it(self) -> None:
        self.assertEqual(self.found.bad, [])

    def test_the_scan_checks_the_readers_it_should(self) -> None:
        self.assertGreaterEqual(len(self.found.checked), MIN_CHECKED_INPUTS)
        self.assertIn("cs_probe.probe_argv line", " ".join(self.found.checked))

    def test_each_entry_of_either_list_covers_the_reads_it_names(self) -> None:
        self.assertEqual(allowlist_drift(self.found), [])


class RuleTests(unittest.TestCase):
    """The rule on small sources, so each case it tells apart is shown once."""

    def scan_text(self, text: str, module: str = "cs_x") -> _Found:
        found = _Found()
        _scan(module, ast.parse(text), found)
        return found

    def test_an_input_with_no_whitelist_is_flagged(self) -> None:
        found = self.scan_text("def f(p):\n    return ['-i', cs_proc.ffmpeg_file(p)]\n")
        self.assertEqual(
            found.bad, ["cs_x.f line 2: an input with no input_args before it"]
        )

    def test_the_whitelist_must_be_for_the_same_file(self) -> None:
        text = (
            "def f(p, q):\n"
            "    return [*cs_probe.input_args(q), '-i', cs_proc.ffmpeg_file(p)]\n"
        )
        self.assertEqual(len(self.scan_text(text).bad), 1)

    def test_a_whitelist_covers_only_the_next_input(self) -> None:
        both_first = (
            "def f(a, b):\n    return [*cs_probe.input_args(a), *cs_probe.input_args(b),"
            " '-i', cs_proc.ffmpeg_file(a), '-i', cs_proc.ffmpeg_file(b)]\n"
        )
        found = self.scan_text(both_first)
        self.assertEqual(len(found.checked), 1)
        self.assertEqual(
            found.bad, ["cs_x.f line 2: an input with no input_args before it"]
        )
        each_its_own = (
            "def f(a, b):\n    return [*cs_probe.input_args(a), '-i',"
            " cs_proc.ffmpeg_file(a), *cs_probe.input_args(b), '-i',"
            " cs_proc.ffmpeg_file(b)]\n"
        )
        found = self.scan_text(each_its_own)
        self.assertEqual((found.bad, len(found.checked)), ([], 2))

    def test_an_ffprobe_input_is_an_input_and_an_output_is_not(self) -> None:
        probe = "def f(p):\n    return ['-show_entries', 'x', cs_proc.ffmpeg_file(p)]\n"
        self.assertEqual(len(self.scan_text(probe).bad), 1)
        output = "def f(p):\n    return ['-y', cs_proc.ffmpeg_file(p)]\n"
        self.assertEqual(self.scan_text(output).bad, [])

    def test_every_ffprobe_flag_marks_an_ffprobe_call(self) -> None:
        flags = ("-show_streams", "-show_format", *sorted(FFPROBE_FLAGS))
        for flag in flags:
            with self.subTest(flag=flag):
                text = f"def f(p):\n    return ['{flag}', cs_proc.ffmpeg_file(p)]\n"
                self.assertEqual(
                    self.scan_text(text).bad,
                    ["cs_x.f line 2: an input with no input_args before it"],
                )

    def test_an_input_named_another_way_is_flagged(self) -> None:
        found = self.scan_text("def f(p):\n    return ['-i', str(p), '-i']\n")
        self.assertEqual(len(found.bad), 2)

    def test_a_bare_input_args_counts_inside_cs_probe_or_imported_from_it(self) -> None:
        text = "def f(p):\n    return [*input_args(p), cs_proc.ffmpeg_file(p), '-show_entries']\n"
        self.assertEqual(len(self.scan_text(text).bad), 1)
        self.assertEqual(self.scan_text(text, "cs_probe").bad, [])
        self.assertEqual(len(self.scan_text(text, "cs_probe").checked), 1)
        imported = self.scan_text("from cs_probe import input_args\n" + text)
        self.assertEqual((imported.bad, len(imported.checked)), ([], 1))

    def test_a_bare_ffmpeg_file_imported_from_cs_proc_is_matched(self) -> None:
        for spelling in ("ffmpeg_file", "ffmpeg_file as ff"):
            name = spelling.split()[-1]
            text = (
                f"from cs_proc import {spelling}\n"
                f"def f(p):\n    return ['-i', {name}(p)]\n"
                f"out.append({name}(p))\n"
            )
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    self.scan_text(text).bad,
                    [
                        "cs_x.f line 3: an input with no input_args before it",
                        "cs_x.<module> line 4: ffmpeg_file outside a list",
                    ],
                )
        aliased = "import cs_proc as proc\ndef f(p):\n    return ['-i', proc.ffmpeg_file(p)]\n"
        self.assertEqual(len(self.scan_text(aliased).bad), 1)
        # A bare ffmpeg_file not imported from cs_proc is some other function.
        self.assertEqual(
            self.scan_text("x = ['-i', ffmpeg_file(p)]\n").bad,
            ["cs_x.<module> line 1: -i names its input some other way"],
        )

    def test_a_flag_named_by_a_top_level_constant_is_read_as_its_value(self) -> None:
        flagged = "FLAG = '-i'\ndef f(p):\n    return [FLAG, cs_proc.ffmpeg_file(p)]\n"
        self.assertEqual(
            self.scan_text(flagged).bad,
            ["cs_x.f line 3: an input with no input_args before it"],
        )
        output = (
            "FMT = 'wav'\ndef f(p):\n    return ['-f', FMT, cs_proc.ffmpeg_file(p)]\n"
        )
        self.assertEqual(self.scan_text(output).bad, [])

    def test_an_ffmpeg_file_after_an_unreadable_element_is_flagged(self) -> None:
        # A parameter, a local, a name bound twice, a call, a starred list, or nothing at
        # all: each may be "-i", so the file after it may be an input.
        for before in ("flag", "TWICE", "str(q)", "*flags", "ONE_INT"):
            text = (
                "TWICE = '-y'\nTWICE = '-i'\nONE_INT = 1\n"
                f"def f(p, q, flag, flags):\n    return [{before}, cs_proc.ffmpeg_file(p)]\n"
            )
            with self.subTest(before=before):
                self.assertEqual(
                    self.scan_text(text).bad,
                    ["cs_x.f line 5: what ffmpeg_file follows cannot be read"],
                )
        first = self.scan_text("def f(p):\n    return [cs_proc.ffmpeg_file(p), '-y']\n")
        self.assertEqual(
            first.bad, ["cs_x.f line 2: what ffmpeg_file follows cannot be read"]
        )

    def test_a_call_outside_a_literal_is_flagged(self) -> None:
        found = self.scan_text("out.append(cs_proc.ffmpeg_file(p))\n")
        self.assertEqual(
            found.bad, ["cs_x.<module> line 1: ffmpeg_file outside a list"]
        )

    def test_a_listed_function_must_hold_exactly_its_count_of_reads(self) -> None:
        own = "def stack_probe_argv(p):\n    return ['-show_entries', cs_proc.ffmpeg_file(p)]\n"
        outside = "def _still_outputs(p):\n    out.append(cs_proc.ffmpeg_file(p))\n"
        found = scan_texts({"cs_compare": own + outside})
        self.assertEqual(found.bad, [])
        self.assertIn(
            "cs_compare_audio.levels_argv: listed for 1, found 0",
            " ".join(allowlist_drift(found)),
        )
        self.assertNotIn("stack_probe_argv", " ".join(allowlist_drift(found)))
        self.assertNotIn("_still_outputs", " ".join(allowlist_drift(found)))
        grown = scan_texts({"cs_compare": own + outside + own.replace("p)]", "q)]")})
        drift = " ".join(allowlist_drift(grown))
        self.assertIn(
            "OWN_OUTPUT_READS cs_compare.stack_probe_argv: listed for 1, found 2", drift
        )
        doubled = outside + "    out.append(cs_proc.ffmpeg_file(p))\n"
        drift = " ".join(allowlist_drift(scan_texts({"cs_compare": doubled})))
        self.assertIn(
            "OUTSIDE_A_LITERAL cs_compare._still_outputs: listed for 1, found 2", drift
        )


def scan_texts(modules: Mapping[str, str]) -> _Found:
    """The scan of small sources, each module's name with its text."""
    found = _Found()
    for module, text in modules.items():
        _scan(module, ast.parse(text), found)
    return found


if __name__ == "__main__":
    unittest.main()
