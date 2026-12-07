"""Every relative path a samples command line names exists where the line is run from.

The samples docs' command lines run from the root of the repository holding camsplit:
its source repository's root, or the exported clone's root, whose anchored edits
rewrite each `projects/camsplit/...` path to the clone's own. A line added without its
edit names a path that one of the two trees lacks, so this check reads every shell
command line of every `samples/*.md` and
asserts each path it names exists, relative to the folder `test_cs_samples` runs the
README's lines from: its `REPO_ROOT`, which the export's edits already move to the
clone's root, so this suite needs no edit of its own and runs unchanged in both trees.

Which tokens count as paths is narrow on purpose, so the check never guesses:

- a line is a shell command line when it sits in a fenced `bash`, `sh`, or `shell`
  block and is not blank or a `#` comment; it is split as the shell would quote it
  (`shlex`, POSIX mode), so quotes are stripped;
- a token that holds `$` anywhere depends on a variable or a substitution (`$DEMO`,
  `"$PY"`, `$(...)`), so it is not checked;
- a token starting with `-` is an option, and is not checked; neither is the value
  after it unless that value passes every rule here on its own;
- a token holding `://` is a URL, not a path;
- a token holding anything but letters, digits, `.`, `_`, `-`, and `/` is an option
  value or code (a filter graph, JSON, a `-c` script), not a path;
- of the tokens left, one counts as a path only if it holds a `/` or ends in a file
  suffix (`camsplit.py`): a bare word (`mkdir`, `libx264`, `yuv420p`) is a command or
  an option value, not a file.
"""

from __future__ import annotations

import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

from test_cs_samples import REPO_ROOT  # noqa: E402 - follows the sys.path bootstrap above

SAMPLES = ROOT / "samples"
#: A fenced shell block's body.
SHELL_BLOCK = re.compile(r"^```(?:bash|sh|shell)\n(.*?)^```", re.DOTALL | re.MULTILINE)
#: The only characters a checked path may hold.
PATH_CHARS = re.compile(r"[A-Za-z0-9._/-]+")
#: A file suffix ending a bare name: a dot, then a letter, then letters or digits.
SUFFIX = re.compile(r"\.[A-Za-z][A-Za-z0-9]*$")


def command_lines(text: str) -> list[str]:
    """Every command line of `text`'s fenced shell blocks, in order.

    Blank lines and `#` comments are left out, and a line ending in a backslash is
    joined to the next, as the shell would read it.
    """
    lines: list[str] = []
    for block in SHELL_BLOCK.findall(text):
        pending = ""
        for raw in block.splitlines():
            line = pending + raw
            if line.endswith("\\"):
                pending = line[:-1]
                continue
            pending = ""
            if line.strip() and not line.lstrip().startswith("#"):
                lines.append(line)
    return lines


def is_path(token: str) -> bool:
    """Whether `token`, already unquoted, is a relative path by the module's rule."""
    if "$" in token or token.startswith("-") or "://" in token:
        return False
    if not PATH_CHARS.fullmatch(token):
        return False
    return "/" in token or bool(SUFFIX.search(token))


def path_tokens(line: str) -> list[str]:
    """The tokens of the command line `line` that count as relative paths."""
    return [token for token in shlex.split(line, comments=True) if is_path(token)]


def missing_paths(text: str, run_root: Path) -> list[str]:
    """Each path `text`'s command lines name that `run_root` does not hold."""
    return [
        token
        for line in command_lines(text)
        for token in path_tokens(line)
        if not (run_root / token).exists()
    ]


class PathRuleTest(unittest.TestCase):
    """The rule for which tokens count as paths, on lines written for it."""

    def test_a_missing_path_is_reported(self) -> None:
        doc = '```bash\n"$PY" projects/camsplit/no_such_file.py split --input "$DEMO/x"\n```\n'
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                missing_paths(doc, Path(tmp)), ["projects/camsplit/no_such_file.py"]
            )

    def test_a_present_path_passes(self) -> None:
        doc = '```sh\n"$PY" tool.py --truth samples/a.json\n```\n'
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "samples").mkdir()
            (Path(tmp) / "samples" / "a.json").write_text(
                "{}", encoding="utf-8", newline="\n"
            )
            (Path(tmp) / "tool.py").write_text("", encoding="utf-8", newline="\n")
            self.assertEqual(missing_paths(doc, Path(tmp)), [])

    def test_variables_options_values_and_bare_words_are_not_paths(self) -> None:
        line = (
            'PY="$HOME/bin/python" ; ffmpeg -v error -i "$DEMO/in.mp4" -vf "a=b:c,d" '
            '-c:v libx264 -crf 18 --variants \'[{"name": "x"}]\' https://example.com/a.py '
            '"$DEMO"/work/*.mp4 2 0.25'
        )
        self.assertEqual(path_tokens(line), [])

    def test_only_shell_blocks_are_read(self) -> None:
        doc = (
            "```text\nmissing/file.txt\n```\n"
            "```bash\n# missing/comment.py\n\nls a/b \\\n  c.py\n```\n"
        )
        self.assertEqual(command_lines(doc), ["ls a/b   c.py"])
        self.assertEqual(path_tokens(command_lines(doc)[0]), ["a/b", "c.py"])


class SamplesPathsTest(unittest.TestCase):
    """The committed samples docs, against the tree this suite runs in."""

    def test_every_samples_doc_names_only_paths_that_exist(self) -> None:
        docs = sorted(SAMPLES.glob("*.md"))
        self.assertTrue(docs, f"no samples docs under {SAMPLES}")
        for doc in docs:
            with self.subTest(doc=doc.name):
                text = doc.read_text(encoding="utf-8")
                self.assertEqual(missing_paths(text, REPO_ROOT), [])

    def test_the_check_reads_the_lines_that_name_paths(self) -> None:
        # A vacuous pass is no pass: the README's lines name the entry file and the
        # committed boundary list, so the check must find both.
        text = (SAMPLES / "README.md").read_text(encoding="utf-8")
        tokens = {token for line in command_lines(text) for token in path_tokens(line)}
        self.assertTrue(any(token.endswith("camsplit.py") for token in tokens), tokens)
        self.assertTrue(
            any(token.endswith("samples/demo.boundaries.json") for token in tokens)
        )

    def test_every_doc_with_a_shell_block_names_the_entry_file(self) -> None:
        # Each doc's lines run camsplit, so a doc whose lines yield no checked path, or
        # not the entry file, is one the rule above stopped reading. The entry file is
        # matched by its end, as the export rewrites the folders before it.
        checked = 0
        for doc in sorted(SAMPLES.glob("*.md")):
            text = doc.read_text(encoding="utf-8")
            if not SHELL_BLOCK.search(text):
                continue
            checked += 1
            with self.subTest(doc=doc.name):
                tokens = [t for line in command_lines(text) for t in path_tokens(line)]
                self.assertTrue(any(t.endswith("camsplit.py") for t in tokens), tokens)
        self.assertGreaterEqual(checked, 2)


if __name__ == "__main__":
    unittest.main()
