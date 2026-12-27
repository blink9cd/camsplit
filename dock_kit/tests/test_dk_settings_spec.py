"""dk_settings_spec: a manifest's declared tool settings, accepted per kind or refused.

Every manifest is the shared invented sample (``_dk_fixtures``) with a `settings` list
added and `{settings}` put into its command, written into a temporary folder.
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_fixtures import SAMPLE, ManifestCase, sample_document  # noqa: E402
from _dk_settings_fixtures import (  # noqa: E402
    ALL,
    CHOICE,
    COMMAND,
    FILE,
    FOLDER,
    NUMBER,
    SWITCH,
    TEXT,
    changed,
    settings_document,
    without,
)
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_settings_spec  # noqa: E402 - on sys.path once _dk_fixtures is imported


class AcceptTests(ManifestCase):
    """One declaration of each kind loads into its SettingSpec."""

    def test_a_switch(self) -> None:
        (spec,) = self.load(settings_document(SWITCH)).settings
        self.assertEqual(
            spec,
            dk_settings_spec.SettingSpec(
                key="link",
                label="Link the clips",
                group="Output",
                kind="switch",
                args=(("flag", ("--link",)),),
            ),
        )

    def test_a_choice(self) -> None:
        (spec,) = self.load(settings_document(CHOICE)).settings
        self.assertEqual(spec.kind, "choice")
        self.assertEqual(spec.choices, ("auto", "on", "off"))
        self.assertEqual(
            spec.args,
            (("auto", ()), ("on", ("--scene",)), ("off", ("--no-scene", "x.y"))),
        )

    def test_a_number(self) -> None:
        (spec,) = self.load(settings_document(NUMBER)).settings
        self.assertEqual(spec.kind, "number")
        self.assertEqual((spec.minimum, spec.maximum, spec.integer), (0.0, 51.0, True))
        self.assertEqual(spec.default_hint, "23")
        self.assertEqual(spec.args, (("option", ("--crf",)),))

    def test_a_number_without_bounds(self) -> None:
        bare = without(without(without(NUMBER, "min"), "max"), "integer")
        (spec,) = self.load(settings_document(bare)).settings
        self.assertEqual(
            (spec.minimum, spec.maximum, spec.integer), (None, None, False)
        )

    def test_a_folder(self) -> None:
        (spec,) = self.load(settings_document(FOLDER)).settings
        self.assertEqual((spec.kind, spec.required), ("folder", True))
        self.assertEqual(spec.args, (("option", ("--work",)),))

    def test_a_file(self) -> None:
        (spec,) = self.load(settings_document(FILE)).settings
        self.assertEqual((spec.kind, spec.required), ("file", False))
        self.assertEqual(spec.args, (("option", ("--cookies",)),))

    def test_a_text(self) -> None:
        (spec,) = self.load(settings_document(TEXT)).settings
        self.assertEqual(spec.kind, "text")
        assert spec.pattern is not None
        self.assertEqual(spec.pattern.pattern, "[a-z]+")

    def test_every_kind_together_in_order(self) -> None:
        manifest = self.load(settings_document(*ALL))
        self.assertEqual(
            [spec.key for spec in manifest.settings],
            ["link", "scene", "crf", "work", "prefix"],
        )

    def test_without_settings_the_manifest_has_none(self) -> None:
        manifest = self.load(sample_document())
        self.assertEqual((manifest.settings, manifest.collapsed_groups), ((), ()))

    def test_null_settings_reads_as_none(self) -> None:
        self.assertEqual(self.load(sample_document(settings=None)).settings, ())

    def test_collapsed_groups_are_kept(self) -> None:
        document = settings_document(*ALL, collapsed_groups=["Encode"])
        self.assertEqual(self.load(document).collapsed_groups, ("Encode",))

    def test_groups_follow_their_first_appearance(self) -> None:
        manifest = self.load(settings_document(*ALL))
        self.assertEqual(
            dk_settings_spec.group_titles(manifest.settings),
            ("Output", "Split", "Encode"),
        )

    def test_the_placeholder(self) -> None:
        self.assertEqual(dk_settings_spec.SETTINGS_PLACEHOLDER, "{settings}")


class RefusalTests(ManifestCase):
    """Each rule a declaration breaks is refused with its own message."""

    def assert_refused(self, document: dict[str, Any], message: str) -> None:
        """*document* is refused with exactly *message*."""
        self.assertEqual(self.refused(document), message)

    def test_settings_must_be_a_list(self) -> None:
        message = "settings must be a list of 1 to 64 settings"
        self.assert_refused(settings_document(), message)
        self.assert_refused(sample_document(command=COMMAND, settings={}), message)
        many = [changed(SWITCH, key=f"k{index}") for index in range(65)]
        self.assert_refused(settings_document(*many), message)

    def test_an_entry_must_be_an_object(self) -> None:
        document = sample_document(command=COMMAND, settings=["link"])
        self.assert_refused(document, "settings[0] must be a JSON object")

    def test_a_missing_key_is_named(self) -> None:
        self.assert_refused(
            settings_document(without(SWITCH, "args")),
            "settings[0] is missing key(s): args",
        )

    def test_the_key_pattern(self) -> None:
        for key in ("Link", "", "9a", "a" * 41, 7):
            with self.subTest(key=key):
                self.assert_refused(
                    settings_document(changed(SWITCH, key=key)),
                    f"settings[0].key must match [a-z][a-z0-9_]{{0,39}}: {key!r}",
                )

    def test_a_repeated_key(self) -> None:
        self.assert_refused(
            settings_document(SWITCH, changed(TEXT, key="link")),
            "settings[1].key repeats 'link'",
        )

    def test_an_unknown_kind(self) -> None:
        for kind in ("toggle", 3):
            with self.subTest(kind=kind):
                self.assert_refused(
                    settings_document(changed(SWITCH, kind=kind)),
                    "settings[0].kind must be one of choice, file, folder, number, switch, text",
                )

    def test_a_key_of_another_kind(self) -> None:
        cases = (
            (changed(SWITCH, choices=["a"]), "choices", "choice"),
            (changed(TEXT, min=1), "min", "number"),
            (changed(FOLDER, max=1), "max", "number"),
            (changed(CHOICE, integer=True), "integer", "number"),
            (changed(NUMBER, pattern="x"), "pattern", "text"),
        )
        for declaration, key, kind in cases:
            with self.subTest(key=key):
                self.assert_refused(
                    settings_document(declaration),
                    f"settings[0].{key} is only for a {kind} setting",
                )

    def test_choices_must_be_argv_safe_words(self) -> None:
        message = "settings[0].choices must be 1 to 32 distinct argv-safe words"
        for choices in (
            [],
            "auto",
            ["a", "a"],
            ["two words"],
            ["x" * 41],
            [3],
            [f"c{index}" for index in range(33)],
        ):
            with self.subTest(choices=choices):
                self.assert_refused(
                    settings_document(changed(CHOICE, choices=choices)), message
                )
        self.assert_refused(settings_document(without(CHOICE, "choices")), message)

    def test_min_above_max(self) -> None:
        self.assert_refused(
            settings_document(changed(NUMBER, min=60)),
            "settings[0].min is above its max",
        )

    def test_a_bound_must_be_a_finite_number(self) -> None:
        for bound in (True, "1", 10**400):
            with self.subTest(bound=bound):
                self.assert_refused(
                    settings_document(changed(NUMBER, max=bound)),
                    "settings[0].max must be a finite number",
                )

    def test_integer_and_required_must_be_true_or_false(self) -> None:
        self.assert_refused(
            settings_document(changed(NUMBER, integer=1)),
            "settings[0].integer must be true or false",
        )
        self.assert_refused(
            settings_document(changed(FOLDER, required="yes")),
            "settings[0].required must be true or false",
        )

    def test_a_pattern_that_does_not_compile(self) -> None:
        message = self.refused(settings_document(changed(TEXT, pattern="(")))
        self.assertTrue(message.startswith("settings[0].pattern does not compile: "))

    def test_args_shape_by_kind(self) -> None:
        cases = (
            (changed(SWITCH, args={"option": "--link"}), "switch", _FLAG_SHAPE),
            (changed(SWITCH, args={"flag": ["--link"]}), "switch", _FLAG_SHAPE),
            (changed(SWITCH, args="--link"), "switch", _FLAG_SHAPE),
            (changed(NUMBER, args={"flag": "--crf"}), "number", _OPT_SHAPE),
            (
                changed(FOLDER, args={"option": "--a", "flag": "--b"}),
                "folder",
                _OPT_SHAPE,
            ),
            (changed(FILE, args={"flag": "--cookies"}), "file", _OPT_SHAPE),
            (changed(CHOICE, args={"option": "--a"}), "choice", _MAP_SHAPE),
            (changed(CHOICE, args={"map": []}), "choice", _MAP_SHAPE),
            (
                changed(CHOICE, args={"map": {"auto": "x", "on": [], "off": []}}),
                "choice",
                _MAP_SHAPE,
            ),
            (
                changed(
                    CHOICE,
                    args={
                        "map": {"auto": ["a", "b", "c", "d", "e"], "on": [], "off": []}
                    },
                ),
                "choice",
                _MAP_SHAPE,
            ),
            (
                changed(CHOICE, args={"map": {"auto": [1], "on": [], "off": []}}),
                "choice",
                _MAP_SHAPE,
            ),
        )
        for declaration, kind, shape in cases:
            with self.subTest(args=declaration["args"]):
                self.assert_refused(
                    settings_document(declaration),
                    f"settings[0].args must be {shape} for a {kind} setting",
                )

    def test_a_map_must_give_every_choice_once(self) -> None:
        message = "settings[0].args.map must give every choice exactly once"
        mappings: tuple[dict[str, list[str]], ...] = (
            {"auto": [], "on": []},
            {"auto": [], "on": [], "off": [], "extra": []},
        )
        for mapping in mappings:
            with self.subTest(mapping=mapping):
                self.assert_refused(
                    settings_document(changed(CHOICE, args={"map": mapping})), message
                )

    def test_args_must_name_options(self) -> None:
        cases = (
            (changed(SWITCH, args={"flag": "-l"}), "-l"),
            (changed(SWITCH, args={"flag": "--Link"}), "--Link"),
            (changed(NUMBER, args={"option": "crf"}), "crf"),
            (changed(TEXT, args={"option": "--"}), "--"),
            (
                changed(CHOICE, args={"map": {"auto": [], "on": ["a b"], "off": []}}),
                "a b",
            ),
        )
        for declaration, part in cases:
            with self.subTest(part=part):
                self.assert_refused(
                    settings_document(declaration),
                    f"settings[0].args names no option: {part!r}",
                )

    def test_required_is_not_for_a_switch(self) -> None:
        self.assert_refused(
            settings_document(changed(SWITCH, required=True)),
            "settings[0].required is not for a switch",
        )

    def test_label_group_and_hint_lines(self) -> None:
        cases = (
            (
                changed(SWITCH, label="x" * 81),
                "settings[0].label is over 80 characters",
            ),
            (
                changed(SWITCH, group="x" * 61),
                "settings[0].group is over 60 characters",
            ),
            (changed(SWITCH, label="a\nb"), "settings[0].label holds a line break"),
            (changed(SWITCH, group=""), "settings[0].group is empty"),
            (
                changed(NUMBER, default_hint="x" * 201),
                "settings[0].default_hint is over 200 characters",
            ),
        )
        for declaration, message in cases:
            with self.subTest(message=message):
                self.assert_refused(settings_document(declaration), message)

    def test_an_unknown_key(self) -> None:
        self.assert_refused(
            settings_document(changed(SWITCH, extra=1)),
            "settings[0] has unknown key(s): extra",
        )

    def test_collapsed_groups_must_name_a_group(self) -> None:
        self.assert_refused(
            settings_document(SWITCH, collapsed_groups=["Encode"]),
            "collapsed_groups names no group: 'Encode'",
        )
        self.assert_refused(
            sample_document(collapsed_groups=["Output"]),
            "collapsed_groups names no group: 'Output'",
        )

    def test_collapsed_groups_must_be_strings(self) -> None:
        self.assert_refused(
            settings_document(SWITCH, collapsed_groups="Output"),
            "collapsed_groups must be a list of strings",
        )


#: The `args` shapes each setting kind's refusal names.
_FLAG_SHAPE = '{"flag": "--name"}'
_OPT_SHAPE = '{"option": "--name"}'
_MAP_SHAPE = '{"map": {"<choice>": [<0 to 4 parts>]}}'


class CommandTests(ManifestCase):
    """`{settings}` in commands: required by declared settings, refused without them."""

    def actions_document(
        self, run: list[str], undo: list[str] | None = None, **changes: object
    ) -> dict[str, Any]:
        """The sample in the `actions` shape, its run and optional undo commands given."""
        summary = copy.deepcopy(SAMPLE["summary"])
        actions: dict[str, Any] = {
            "run": {
                "label": "Run",
                "command": run,
                "timeout_seconds": 60,
                "summary": summary,
            }
        }
        if undo is not None:
            actions["undo"] = {
                "label": "Undo",
                "command": undo,
                "timeout_seconds": 60,
                "summary": summary,
            }
        document = sample_document(actions=actions, **changes)
        for key in ("command", "timeout_seconds", "summary", "undo"):
            del document[key]
        return document

    def test_declared_settings_need_the_run_placeholder(self) -> None:
        document = self.actions_document(
            ["/bin/tool", "{item}"],
            ["/bin/tool", "{item}", "{settings}"],
            settings=[SWITCH],
        )
        self.assertEqual(
            self.refused(document),
            "actions.run.command must hold {settings} when settings are declared",
        )

    def test_the_placeholder_without_settings(self) -> None:
        document = self.actions_document(
            ["/bin/tool", "{item}"], ["/bin/tool", "{item}", "{settings}"]
        )
        self.assertEqual(
            self.refused(document),
            "actions.undo.command: {settings} needs declared settings",
        )

    def test_the_placeholder_without_settings_in_a_phase_one_command(self) -> None:
        document = sample_document(command=COMMAND)
        self.assertEqual(
            self.refused(document), "command: {settings} needs declared settings"
        )
        undo = [*SAMPLE["undo"], "{settings}"]
        self.assertEqual(
            self.refused(sample_document(undo=undo)),
            "undo: {settings} needs declared settings",
        )

    def test_the_placeholder_must_be_whole_and_single(self) -> None:
        for run in (
            ["/bin/tool", "{item}", "--x={settings}"],
            ["/bin/tool", "{item}", "{settings}", "{settings}"],
        ):
            with self.subTest(run=run):
                self.assertEqual(
                    self.refused(self.actions_document(run, settings=[SWITCH])),
                    "actions.run.command: {settings} must be a whole argv part,"
                    " at most once",
                )

    def test_other_actions_may_use_the_placeholder(self) -> None:
        document = self.actions_document(
            ["/bin/tool", "{item}", "{settings}"],
            ["/bin/tool", "{item}", "{settings}"],
            settings=[SWITCH],
        )
        manifest = self.load(document)
        self.assertEqual(manifest.actions["undo"].command[-1], "{settings}")

    def test_check_settings_part_alone(self) -> None:
        dk_settings_spec.check_settings_part(("a", "{settings}"), "label")
        with self.assertRaises(dk_manifest.ManifestError):
            dk_settings_spec.check_settings_part(("{settings}x",), "label")


#: Arbitrary JSON, as a manifest's settings entries might hold.
_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)
#: Every key a declaration may hold, plus one it may not.
_DECLARATION_KEYS = sorted(
    {key for declaration in ALL for key in declaration} | {"required", "extra"}
)


def _settings_mutations() -> st.SearchStrategy[object]:
    """ALL with one key of one declaration replaced by arbitrary JSON, or removed."""

    def mutate(index: int, key: str, value: object, drop: bool) -> object:
        settings = copy.deepcopy(list(ALL))
        if drop:
            settings[index].pop(key, None)
        else:
            settings[index][key] = value
        return settings

    indexes = st.integers(min_value=0, max_value=len(ALL) - 1)
    keys = st.sampled_from(_DECLARATION_KEYS)
    return st.builds(mutate, indexes, keys, _JSON, st.booleans())


class ParseSettingsFuzzTests(unittest.TestCase):
    """`parse_settings` never raises anything but ManifestError on any JSON value."""

    @given(st.one_of(_settings_mutations(), _JSON))
    def test_fuzz_parse_settings(self, value: object) -> None:
        try:
            specs = dk_settings_spec.parse_settings(value)
        except dk_manifest.ManifestError:
            return
        # What it keeps holds the declaration rules.
        keys = [spec.key for spec in specs]
        self.assertEqual(len(keys), len(set(keys)))
        for spec in specs:
            self.assertIn(
                spec.kind, ("switch", "choice", "number", "folder", "file", "text")
            )
            if spec.minimum is not None and spec.maximum is not None:
                self.assertLessEqual(spec.minimum, spec.maximum)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
