"""dk_quick_action.script_line: the quoted entry, the baked PATH, and every dropped item.

The behavioral test runs the generated script line through a real ``/bin/zsh`` the way
the Run Shell Script action does, under Finder's minimal PATH, against a fake entry that
only records its argv and its PATH.
"""

from __future__ import annotations

import json
import plistlib
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_state  # noqa: E402, F401 - puts src/ and atomic_write on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402 - shared fixture
import dk_quick_action  # noqa: E402 - on sys.path once _dk_state is imported

_ZSH = Path("/bin/zsh")
#: How long the behavioral run of the script line may take.
_RUN_TIMEOUT_SECONDS = 30
#: The arguments the script line appends after the entry, before the dropped items.
_ENQUEUE_ARGS = ["--mode", "enqueue-and-drain", "--via-app", "--items"]
#: What ends the line, split as a shell would split it: every item, then the `|| true`
#: that keeps a failed run from raising Automator's own alert.
_ITEMS_AND_TRUE = ["$@", "||", "true"]
#: A fake entry that fails the way a refused or failed drop does.
_FAILING_ENTRY = "import sys\nprint('a reason', file=sys.stderr)\nsys.exit(1)\n"
#: A fake entry: writes its argv (less its own path) and its PATH as JSON to $ARGV_OUT.
_FAKE_ENTRY = (
    "import json, os, sys\n"
    "with open(os.environ['ARGV_OUT'], 'w', encoding='utf-8') as out:\n"
    "    json.dump({'argv': sys.argv[1:], 'path': os.environ.get('PATH')}, out)\n"
)
#: The PATH Finder is believed to give a Quick Action's shell step.
_FINDER_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
#: An installing shell's PATH holding a space and both quotes, to survive the baking.
_INSTALL_PATH = '/opt/it\'s a "tool"/bin:/usr/local/bin:/usr/bin:/bin'


def command_of(files: dict[str, bytes]) -> str:
    """The script line of a built bundle's one Run Shell Script action."""
    document: dict[str, Any] = plistlib.loads(files["Contents/document.wflow"])
    (step,) = document["actions"]
    line: str = step["action"]["ActionParameters"]["COMMAND_STRING"]
    return line


class ScriptLineTests(ManifestCase):
    """The script line quotes the baked entry and passes every dropped item through."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(sample_document())
        self.entry_argv = ["/usr/bin/python3", str(self.root / "tool" / "entry.py")]

    def test_the_line_splits_back_into_its_argv(self) -> None:
        argv = ["/opt/py thon/bin/python3", "/srv/it's here/entry.py"]
        line = dk_quick_action.script_line(argv)
        self.assertEqual(shlex.split(line), [*argv, *_ENQUEUE_ARGS, *_ITEMS_AND_TRUE])
        self.assertTrue(line.endswith(' --items "$@" || true'))

    def test_the_script_line_asks_for_the_app(self) -> None:
        line = dk_quick_action.script_line(self.entry_argv)
        self.assertIn('--mode enqueue-and-drain --via-app --items "$@"', line)
        self.assertEqual(tuple(_ENQUEUE_ARGS), dk_quick_action.ENQUEUE_ARGS)

    def test_the_install_path_is_baked_before_the_entry(self) -> None:
        argv = ["/opt/py thon/bin/python3", "/srv/entry.py"]
        line = dk_quick_action.script_line(argv, path_env=_INSTALL_PATH)
        self.assertEqual(
            shlex.split(line),
            [f"PATH={_INSTALL_PATH}", *argv, *_ENQUEUE_ARGS, *_ITEMS_AND_TRUE],
        )

    def test_an_empty_or_missing_path_bakes_nothing(self) -> None:
        argv = ["/usr/bin/python3", "/srv/entry.py"]
        for path_env in (None, ""):
            with self.subTest(path_env=path_env):
                line = dk_quick_action.script_line(argv, path_env=path_env)
                self.assertTrue(line.startswith(shlex.join(argv) + " "))

    def test_the_workflow_carries_the_baked_path(self) -> None:
        files = dk_quick_action.build_workflow(
            self.manifest, self.entry_argv, path_env=_INSTALL_PATH
        )
        line = command_of(files)
        self.assertEqual(
            line, dk_quick_action.script_line(self.entry_argv, path_env=_INSTALL_PATH)
        )

    @unittest.skipUnless(_ZSH.exists(), "needs /bin/zsh, the shell the action runs")
    def test_zsh_passes_the_entry_and_items_through_whole(self) -> None:
        with TemporaryDirectory() as scratch:
            folder = Path(scratch) / 'it\'s a "tool" folder'
            folder.mkdir()
            entry = folder / "entry point.py"
            entry.write_text(_FAKE_ENTRY, encoding="utf-8", newline="\n")
            items = [str(folder / "an album's name"), "$HOME `x` \\ $(y)", "-n"]
            files = dk_quick_action.build_workflow(
                self.manifest, [sys.executable, str(entry)], path_env=_INSTALL_PATH
            )
            line = command_of(files)
            out = Path(scratch) / "argv.json"
            # The Run Shell Script action runs `<shell> -c <script> - <items...>` under
            # Finder's minimal PATH. HOME is the scratch folder, so zsh reads no real
            # startup file; nothing is captured, since the fake entry writes to a file.
            subprocess.run(
                [str(_ZSH), "-c", line, "-", *items],
                check=True,
                timeout=_RUN_TIMEOUT_SECONDS,
                env={"PATH": _FINDER_PATH, "HOME": scratch, "ARGV_OUT": str(out)},
            )
            seen = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(seen["argv"], [*_ENQUEUE_ARGS, *items])
        self.assertEqual(seen["path"], _INSTALL_PATH)

    @unittest.skipUnless(_ZSH.exists(), "needs /bin/zsh, the shell the action runs")
    def test_a_failing_entry_still_exits_zero(self) -> None:
        with TemporaryDirectory() as scratch:
            entry = Path(scratch) / "entry.py"
            entry.write_text(_FAILING_ENTRY, encoding="utf-8", newline="\n")
            line = dk_quick_action.script_line([sys.executable, str(entry)])
            errors = Path(scratch) / "stderr.txt"
            # Automator raises its own alert for a non-zero exit, so the line never
            # gives one; the drop's notification already says what went wrong. Stderr
            # goes to a file, not a pipe, so no grandchild can hold the run open.
            with errors.open("wb") as handle:
                # reliability: ignore[RL005] stderr is a file, not a pipe: nothing to re-read
                done = subprocess.run(
                    [str(_ZSH), "-c", line, "-", "an item"],
                    check=False,
                    stderr=handle,
                    timeout=_RUN_TIMEOUT_SECONDS,
                    env={"PATH": _FINDER_PATH, "HOME": scratch},
                )
            written = errors.read_bytes()
        self.assertEqual(done.returncode, 0)
        self.assertEqual(written, b"a reason\n")
