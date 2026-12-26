"""The manifest's settings against camsplit's own parser: every option has one setting.

Each option string of `split` and `categorize`, except the ones the job runner supplies
and help, is named by exactly one setting's `args`; each hint is the parser's default;
each choice setting offers the parser's choices; and no option belongs to both commands,
so the runner can never send one to the wrong command. A new camsplit option with no
setting fails here. The manifest is read as JSON, so these checks need no kit, except
`ArityTest`: it sets every setting, turns the values into argv with the kit, routes the
argv, and hands each half to camsplit's real parser, so a flag sent with a value, or an
option sent without one, fails here.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - beside this file; puts the dock and camsplit on sys.path

sys.path.insert(0, str(dock_case.DOCK))

import camsplit  # noqa: E402 - the project folder, on sys.path through dock_case
import cd_route  # noqa: E402 - the dock's src/, on sys.path through dock_case
import dock  # noqa: E402 - the entry file; its bootstrap puts the kit on sys.path
import dk_manifest  # noqa: E402 - on sys.path once dock is imported
import dk_settings_values  # noqa: E402 - on sys.path once dock is imported

#: The manifest beside the entry file.
MANIFEST: Final = dock_case.DOCK / "camsplit.dock.json"
#: The two commands a job runs.
COMMANDS: Final = ("split", "categorize")
#: Words a label spells in capitals (or as the unit is written), not in sentence case.
ACRONYMS: Final = {"rms": "RMS", "db": "dB", "y": "Y", "u": "U"}
#: Values each text setting's parser rule refuses, so its copied pattern must too.
REFUSED_TEXT: Final = {
    "--language": "EN",
    "--caption-model": "-model",
    "--audio-bitrate": "192",
    "--whisper-model": "model.bin",
    "--vad-model": "model.bin",
}


def settings() -> list[dict[str, Any]]:
    """The manifest's settings, in declaration order."""
    found: list[dict[str, Any]] = json.loads(MANIFEST.read_text(encoding="utf-8"))[
        "settings"
    ]
    return found


def commands() -> dict[str, argparse.ArgumentParser]:
    """camsplit's `split` and `categorize` parsers, by name."""
    [chooser] = [
        action
        for action in camsplit.build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    ]
    return {name: chooser.choices[name] for name in COMMANDS}


def settable(parser: argparse.ArgumentParser) -> Iterator[argparse.Action]:
    """Each action of *parser* a setting must cover: not help, not app-supplied."""
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        if set(action.option_strings) & cd_route.APP_SUPPLIED:
            continue
        yield action


def named_options(setting: dict[str, Any]) -> set[str]:
    """The option strings *setting*'s `args` names, in any of its three shapes."""
    args = setting["args"]
    if "map" in args:
        return {part for parts in args["map"].values() for part in parts[:1]}
    return {args.get("flag") or args["option"]}


def expected_hint(action: argparse.Action) -> str | None:
    """The hint for *action*: its default as argparse prints it, a path by its name.

    A path default sits under the home folder, so only its file or folder name is
    shown. No default, and a switch's off, show no hint.
    """
    default = action.default
    if default is None or isinstance(default, bool):
        return None
    return default.name if isinstance(default, Path) else str(default)


def expected_label(option: str) -> str:
    """A tuning option's label: its words in sentence case, acronyms and units kept."""
    words = [ACRONYMS.get(word, word) for word in option.removeprefix("--").split("-")]
    head = words[0]
    words[0] = head if head in ACRONYMS.values() else head.capitalize()
    return " ".join(words)


def owner(option: str) -> dict[str, Any]:
    """The one setting whose `args` names *option*."""
    [found] = [setting for setting in settings() if option in named_options(setting)]
    return found


class CoverageTest(unittest.TestCase):
    """Every settable option is named by exactly one setting, and nothing else is."""

    def test_every_settable_argument_is_an_option(self) -> None:
        # A positional argument has no option string a setting could name, so it would
        # pass every check below unseen; none may be added without a way to set it.
        for name, parser in commands().items():
            for action in settable(parser):
                with self.subTest(command=name, dest=action.dest):
                    self.assertTrue(action.option_strings)

    def test_each_option_is_named_by_exactly_one_setting(self) -> None:
        for name, parser in commands().items():
            for action in settable(parser):
                for option in action.option_strings:
                    with self.subTest(command=name, option=option):
                        named = [
                            setting["key"]
                            for setting in settings()
                            if option in named_options(setting)
                        ]
                        self.assertEqual(len(named), 1, named)

    def test_no_setting_names_an_option_camsplit_lacks(self) -> None:
        known = {
            option
            for parser in commands().values()
            for action in settable(parser)
            for option in action.option_strings
        }
        for setting in settings():
            with self.subTest(setting=setting["key"]):
                self.assertLessEqual(
                    named_options(setting) - cd_route.DOCK_OPTIONS,
                    known,
                )

    def test_an_exclusive_pair_is_one_choice_setting(self) -> None:
        for parser in commands().values():
            for group in parser._mutually_exclusive_groups:
                options = {
                    option
                    for action in group._group_actions
                    for option in action.option_strings
                }
                with self.subTest(options=sorted(options)):
                    keys = {owner(option)["key"] for option in options}
                    self.assertEqual(len(keys), 1)
                    self.assertEqual(owner(min(options))["kind"], "choice")

    def test_no_option_belongs_to_both_commands(self) -> None:
        split, categorize = (
            {o for a in settable(parser) for o in a.option_strings}
            for parser in commands().values()
        )
        self.assertEqual((split & categorize) - cd_route.SHARED_FLAGS, set())

    def test_the_work_setting_names_work(self) -> None:
        [work] = [setting for setting in settings() if setting["key"] == "work"]
        self.assertEqual(work["args"], {"option": cd_route.WORK_OPTION})
        self.assertIs(work["required"], True)
        self.assertEqual(work["kind"], "folder")


class DefaultsTest(unittest.TestCase):
    """Each hint, choice list, and copied pattern agrees with the parser."""

    def test_each_hint_is_the_parsers_default(self) -> None:
        for parser in commands().values():
            for action in settable(parser):
                setting = owner(action.option_strings[0])
                with self.subTest(setting=setting["key"]):
                    self.assertEqual(setting.get("default_hint"), expected_hint(action))

    def test_no_hint_names_a_home_folder(self) -> None:
        for setting in settings():
            with self.subTest(setting=setting["key"]):
                self.assertNotIn("/", setting.get("default_hint", ""))

    def test_each_choice_setting_offers_the_parsers_choices(self) -> None:
        for parser in commands().values():
            for action in settable(parser):
                if action.choices is None:
                    continue
                setting = owner(action.option_strings[0])
                if isinstance(action.choices, range):
                    # A whole-number range is a number setting's bounds, not a list.
                    bounds = (setting["min"], setting["max"])
                    self.assertEqual(bounds, (action.choices[0], action.choices[-1]))
                    continue
                with self.subTest(setting=setting["key"]):
                    self.assertEqual(setting["choices"], list(action.choices))
                    self.assertEqual(
                        setting["args"]["map"],
                        {
                            choice: [action.option_strings[0], choice]
                            for choice in action.choices
                        },
                    )

    def test_each_copied_pattern_takes_the_default_and_refuses_what_camsplit_does(
        self,
    ) -> None:
        for parser in commands().values():
            for action in settable(parser):
                option = action.option_strings[0]
                if option not in REFUSED_TEXT:
                    continue
                pattern = re.compile(owner(option)["pattern"])
                refused = REFUSED_TEXT[option]
                with self.subTest(option=option):
                    if action.type is Path and sys.platform == "win32":
                        # camsplit.dock.json validates macOS POSIX paths ('/.+'), while
                        # camsplit's parser default on Windows is a drive-letter path.
                        self.assertTrue(action.default.is_absolute())
                    else:
                        self.assertIsNotNone(pattern.fullmatch(str(action.default)))
                    self.assertIsNone(pattern.fullmatch(refused))
                    if action.type is not Path:
                        assert callable(action.type)  # narrows: each rule is a callable
                        with self.assertRaises(
                            (ValueError, argparse.ArgumentTypeError)
                        ):
                            action.type(refused)

    def test_the_language_rule_has_one_alternation(self) -> None:
        self.assertEqual(owner("--language")["pattern"].count("|"), 1)

    def test_each_number_setting_is_whole_when_camsplit_reads_an_int(self) -> None:
        for parser in commands().values():
            for action in settable(parser):
                setting = owner(action.option_strings[0])
                if setting["kind"] != "number":
                    continue
                with self.subTest(setting=setting["key"]):
                    self.assertEqual(setting.get("integer", False), action.type is int)


class TuningTest(unittest.TestCase):
    """The Cut detection group: the detector, then every other split tuning option."""

    def test_each_tuning_label_is_its_flags_words(self) -> None:
        tuning = [s for s in settings() if s["group"] == "Cut detection"][1:]
        self.assertTrue(tuning)
        for setting in tuning:
            option = setting["args"]["option"]
            with self.subTest(option=option):
                self.assertEqual(setting["label"], expected_label(option))
                self.assertEqual(setting["kind"], "number")
                self.assertEqual(setting["key"], option[2:].replace("-", "_"))
                self.assertNotIn("min", setting)
                self.assertNotIn("max", setting)

    def test_the_acronym_labels(self) -> None:
        labels = {s["key"]: s["label"] for s in settings()}
        self.assertEqual(labels["hiss_rms_db_min"], "Hiss RMS dB min")
        self.assertEqual(labels["black_y_max"], "Black Y max")
        self.assertEqual(labels["blue_u_min"], "Blue U min")
        self.assertEqual(labels["min_gap"], "Min gap")


def valid_value(
    setting: dict[str, Any], folder: Path, choice: int
) -> dk_settings_values.SettingValue:
    """A value *setting* accepts: on, its *choice*-th choice, its hint, or *folder*.

    A path text setting's hint is a file name, so it is given a full path's form.
    """
    kind, hint = setting["kind"], str(setting.get("default_hint"))
    if kind == "switch":
        return True
    if kind == "choice":
        choices: list[str] = setting["choices"]
        return choices[choice % len(choices)]
    if kind == "folder":
        return str(folder)
    if kind == "number":
        return int(hint) if setting.get("integer") else float(hint)
    return hint if setting["pattern"] != "/.+" else f"/models/{hint}"


def parse_or_fail(case: unittest.TestCase, argv: Sequence[str]) -> argparse.Namespace:
    """camsplit's real parse of *argv*; a failed parse fails *case* with argparse's reason."""
    errors = io.StringIO()
    try:
        with redirect_stderr(errors):
            return camsplit.build_parser().parse_args(argv)
    except SystemExit:
        case.fail(f"camsplit refused {list(argv)}: {errors.getvalue().strip()}")


class ArityTest(unittest.TestCase):
    """Every setting set, through the kit's argv and the router, parses as camsplit's."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name).resolve()
        self.specs = dk_manifest.load_manifest(dock.MANIFEST).settings

    def routed(self, choice: int) -> cd_route.Routed:
        """Every setting at a valid value, its *choice*-th choice for a choice setting."""
        values = {
            setting["key"]: valid_value(setting, self.folder, choice)
            for setting in settings()
        }
        # The values are the app's own: the kit's checks pass them all.
        self.assertIsNone(
            dk_settings_values.check_values(self.specs, values, lambda _path: True)
        )
        argv = dk_settings_values.settings_argv(self.specs, values)
        tables = cd_route.command_tables(camsplit.build_parser())
        return cd_route.route(argv, *tables)

    def test_each_half_parses_with_the_options_the_job_supplies(self) -> None:
        widest = max(len(s["choices"]) for s in settings() if s["kind"] == "choice")
        work, clips = str(self.folder), str(self.folder / "clips")
        for choice in range(widest):
            routed = self.routed(choice)
            with self.subTest(choice=choice):
                self.assertEqual(routed.work, self.folder)
                # The same parts, in the same order, cd_job.run_split and run_categorize give.
                split = parse_or_fail(self, ["split", "--input", "/tapes/a.mp4",
                    "--work", work, "--progress-lines", *routed.split])  # fmt: skip
                categorize = parse_or_fail(self, ["categorize", "--clips-dir", clips,
                    "--plan", f"{clips}/plan.json", "--splits", f"{clips}/splits.csv",
                    "--work", work, "--progress-lines", *routed.categorize])  # fmt: skip
                self.assertEqual(split.junk_hiss_rms_db_min, -40.0)
                self.assertEqual(categorize.ollama_models, self.folder)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
