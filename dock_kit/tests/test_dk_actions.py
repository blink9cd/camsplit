"""dk_actions: a manifest's named actions parsed, Phase 1 mapped to them, and argv built.

Every manifest document is invented (see ``_dk_fixtures`` and ``_dk_phase2_fixtures``);
`parse_actions` reads only the document, and the manifests loaded whole are written into
a temporary folder.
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
from _dk_phase2_fixtures import (  # noqa: E402
    ACTIONS,
    action_with,
    actions_document,
    phase2_document,
    write_icons,
)
import dk_actions  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_argv  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported

_KIT = Path(__file__).resolve().parent.parent


def _refused(fields: dict[str, Any]) -> str:
    """The ManifestError message `parse_actions` refuses *fields* with."""
    try:
        dk_actions.parse_actions(fields)
    except dk_manifest.ManifestError as error:
        return str(error)
    raise AssertionError(f"not refused: {fields!r}")


def _refused_actions(actions: object) -> str:
    """The message a manifest whose `actions` is *actions* is refused with."""
    return _refused({"actions": actions})


class ParseActionsTests(unittest.TestCase):
    """The example's actions parse whole, every field typed."""

    def setUp(self) -> None:
        self.actions = dk_actions.parse_actions({"actions": copy.deepcopy(ACTIONS)})

    def test_names_in_order(self) -> None:
        self.assertEqual(list(self.actions), ["run", "undo", "sync"])
        self.assertEqual(self.actions[dk_actions.RUN].name, "run")

    def test_the_run_action(self) -> None:
        run = self.actions["run"]
        self.assertEqual(run.label, "Find lyrics")
        self.assertEqual(run.command, tuple(ACTIONS["run"]["command"]))
        self.assertEqual(run.timeout_seconds, 3600.0)
        self.assertIsInstance(run.timeout_seconds, float)
        self.assertEqual(run.summary.template, SAMPLE["summary"]["template"])
        assert run.progress is not None
        self.assertEqual(run.progress.template, "track {done} of {total}")
        self.assertEqual(
            run.progress.pattern.search("track 3 of 11").groupdict(),  # type: ignore[union-attr]
            {"done": "3", "total": "11"},
        )
        self.assertEqual(
            run.stop, dk_actions.StopSpec(dk_actions.StopSignal.SIGINT, 360.0)
        )
        self.assertIsNone(run.confirm)
        self.assertIsNone(run.offer_when)

    def test_the_undo_and_sync_actions(self) -> None:
        undo, sync = self.actions["undo"], self.actions["sync"]
        self.assertEqual(undo.confirm, ACTIONS["undo"]["confirm"])
        self.assertEqual(undo.stop, dk_actions.StopSpec())
        self.assertIsNone(undo.progress)
        self.assertEqual(sync.offer_when, ("unsynced", 0))
        self.assertEqual(sync.label, "Sync timing")

    def test_actions_are_read_only(self) -> None:
        with self.assertRaises(TypeError):
            self.actions["new"] = self.actions["run"]  # type: ignore[index]

    def test_a_stop_may_name_only_the_signal(self) -> None:
        actions = action_with("run", stop={"signal": "SIGTERM"}, timeout_seconds=10)
        stop = dk_actions.parse_actions({"actions": actions})["run"].stop
        self.assertEqual(stop, dk_actions.StopSpec(dk_actions.StopSignal.SIGTERM, 10.0))

    def test_names_and_roles_may_be_32_characters(self) -> None:
        longest = "a" * 32
        actions = actions_document(**{longest: copy.deepcopy(ACTIONS["sync"])})
        actions[longest]["command"][0] = "{python:" + longest + "}"
        parsed = dk_actions.parse_actions({"actions": actions})
        self.assertIn(longest, dk_actions.python_roles(parsed))

    def test_offer_when_may_name_a_sum(self) -> None:
        offer = {"field": "look", "above": 2}
        actions = action_with("sync", offer_when=offer)
        sync = dk_actions.parse_actions({"actions": actions})["sync"]
        self.assertEqual(sync.offer_when, ("look", 2))


class PhaseOneTests(ManifestCase):
    """A Phase 1 manifest's top-level keys read as a `run` and an `undo` action."""

    def test_sample_maps_to_run_and_undo(self) -> None:
        actions = dk_actions.parse_actions(copy.deepcopy(SAMPLE))
        run, undo = actions["run"], actions["undo"]
        self.assertEqual((run.label, undo.label), ("Run", "Undo"))
        self.assertEqual(run.command, tuple(SAMPLE["command"]))
        self.assertEqual(undo.command, tuple(SAMPLE["undo"]))
        self.assertEqual((run.timeout_seconds, undo.timeout_seconds), (3600.0, 3600.0))
        self.assertEqual(run.summary.template, SAMPLE["summary"]["template"])
        self.assertEqual(run.stop, dk_actions.StopSpec())
        self.assertIsNone(run.progress)

    def test_undo_renders_as_a_run_with_no_pattern(self) -> None:
        undo = dk_actions.parse_actions(copy.deepcopy(SAMPLE))["undo"]
        self.assertIsNone(undo.summary.pattern.search("synced 3 · anything"))
        self.assertEqual(dict(undo.summary.sums), {})

    def test_no_undo(self) -> None:
        fields = sample_document(undo=None)
        self.assertEqual(list(dk_actions.parse_actions(fields)), ["run"])

    def test_a_short_timeout_bounds_the_default_grace(self) -> None:
        fields = sample_document(timeout_seconds=0.5)
        self.assertEqual(
            dk_actions.parse_actions(fields)["run"].stop.grace_seconds, 0.5
        )

    def test_the_shipped_sample_loads(self) -> None:
        manifest = dk_manifest.load_manifest(_KIT / "samples" / "manifest.json")
        # The sample names its actions: a run with progress, an undo with a confirm.
        self.assertEqual(list(manifest.actions), ["run", "undo"])
        self.assertIsNotNone(manifest.actions["run"].progress)
        self.assertIsNotNone(manifest.actions["undo"].confirm)
        self.assertIsNotNone(manifest.record)
        self.assertIsNotNone(manifest.tracks)
        # And an app section, so install-app has a sample to build from.
        assert manifest.app is not None
        self.assertEqual(manifest.app.display_name, "Example Tool")

    def test_manifest_properties_read_the_run_action(self) -> None:
        manifest = self.load(SAMPLE)
        self.assertIs(manifest.summary, manifest.actions["run"].summary)
        self.assertEqual(manifest.undo, tuple(SAMPLE["undo"]))

    def test_a_part_merely_starting_with_python_is_plain(self) -> None:
        command = ["{pythonista}", "{item}"]
        manifest = self.load(sample_document(command=command, undo=None))
        item = Path("/item")
        argv = dk_manifest.item_argv(manifest, item, "py")
        self.assertEqual(argv, ["{pythonista}", str(item)])
        self.assertEqual(dk_actions.python_roles(manifest.actions), frozenset())


class Phase2ManifestTests(ManifestCase):
    """A manifest holding `actions` loads, and its Phase 1 properties read them."""

    def setUp(self) -> None:
        super().setUp()
        write_icons(self.tool_dir)

    def test_properties_over_actions(self) -> None:
        manifest = self.load(phase2_document())
        self.assertEqual(manifest.command, tuple(ACTIONS["run"]["command"]))
        self.assertEqual(manifest.timeout_seconds, 3600.0)
        self.assertEqual(manifest.undo, tuple(ACTIONS["undo"]["command"]))
        argv = dk_manifest.item_argv(manifest, Path("/item"), "py")
        self.assertEqual(argv[0], "py")
        self.assertEqual(argv[-1], "--progress-lines")

    def test_no_undo_action(self) -> None:
        actions = actions_document()
        del actions["undo"]
        self.assertIsNone(self.load(phase2_document(actions=actions)).undo)

    def test_actions_and_phase_one_keys_clash(self) -> None:
        for key in ("command", "timeout_seconds", "summary", "undo"):
            with self.subTest(key=key):
                document = phase2_document(**{key: SAMPLE[key]})
                message = self.refused(document)
                self.assertIn("both", message)
                self.assertIn(key, message)


class RefusalTests(unittest.TestCase):
    """Each rule on an action, refused with a message naming it."""

    def assert_refusals(self, cases: list[tuple[object, str]]) -> None:
        """Each `actions` value in *cases* is refused with its message part."""
        for actions, message in cases:
            with self.subTest(actions=actions):
                self.assertIn(message, _refused_actions(actions))

    def test_phase_one_keys_missing(self) -> None:
        message = _refused({})
        self.assertIn("missing key(s): command, summary, timeout_seconds", message)
        self.assertIn("actions", message)

    def test_actions_shape(self) -> None:
        run = ACTIONS["run"]
        self.assert_refusals(
            [
                ([], "actions must be a JSON object"),
                ({}, "actions must hold run"),
                ({"sync": ACTIONS["sync"]}, "actions must hold run"),
                ({"run": run, "Sync": run}, "not an action name: 'Sync'"),
                ({"run": run, "1x": run}, "not an action name"),
                ({"run": run, "a" * 33: run}, "not an action name"),
                ({"run": run, "": run}, "not an action name"),
                ({"run": run, "a\n": run}, "not an action name"),
                ({"run": 3}, "actions.run must be a JSON object"),
            ]
        )

    def test_action_keys_and_types(self) -> None:
        missing = copy.deepcopy(ACTIONS)
        del missing["run"]["label"]
        self.assert_refusals(
            [
                (missing, "actions.run is missing key(s): label"),
                (action_with("run", extra=1), "actions.run has unknown key(s): extra"),
                (action_with("run", label=3), "actions.run.label must be a string"),
                (action_with("run", label=""), "actions.run.label is empty"),
                (action_with("run", command="x"), "actions.run.command must be a list"),
                (
                    action_with("run", timeout_seconds="1"),
                    "timeout_seconds must be a number",
                ),
                (action_with("run", timeout_seconds=0), "must be positive and finite"),
                (action_with("run", summary=[]), "actions.run.summary must be a JSON"),
            ]
        )

    def test_a_summary_names_its_action(self) -> None:
        summary = dict(ACTIONS["undo"]["summary"], pattern="(")
        self.assert_refusals(
            [(action_with("undo", summary=summary), "actions.undo.summary.pattern")]
        )

    def test_python_roles(self) -> None:
        def run_command(*parts: str) -> dict[str, Any]:
            return action_with("run", command=[*parts, "{item}"])

        self.assert_refusals(
            [
                (run_command("{python:}"), "not a role: ''"),
                (run_command("{python:Sync}"), "not a role: 'Sync'"),
                (run_command("{python:1}"), "not a role"),
                (run_command("{python:" + "a" * 33 + "}"), "not a role"),
                (run_command("x{python:sync}"), "{python} must be a whole argv part"),
                (run_command("{python:sync}x"), "whole argv part"),
                (run_command("{python:a}{python:b}"), "whole argv part"),
                (run_command("python{python}"), "whole argv part"),
                (run_command("{python}", "{python:sync}"), "{python} at most once"),
                (run_command("--album={item}"), "{item} must be a whole argv part"),
            ]
        )

    def test_stop_rules(self) -> None:
        def stop(value: object) -> dict[str, Any]:
            return action_with("run", stop=value)

        self.assert_refusals(
            [
                (stop([]), "actions.run.stop must be a JSON object"),
                (stop({"x": 1}), "actions.run.stop has unknown key(s): x"),
                (
                    stop({"signal": "SIGKILL"}),
                    "stop.signal must be one of SIGINT, SIGTERM",
                ),
                (stop({"signal": 15}), "stop.signal must be one of"),
                (stop({"grace_seconds": 0}), "grace_seconds must be positive"),
                (stop({"grace_seconds": -1}), "grace_seconds must be positive"),
                (stop({"grace_seconds": float("inf")}), "positive and finite"),
                (stop({"grace_seconds": True}), "grace_seconds must be a number"),
                (stop({"grace_seconds": 3601}), "no more than timeout_seconds"),
            ]
        )

    def test_progress_rules(self) -> None:
        def progress(value: object) -> dict[str, Any]:
            return action_with("run", progress=value)

        self.assert_refusals(
            [
                (progress("x"), "actions.run.progress must be a JSON object"),
                (progress({"pattern": "x"}), "progress is missing key(s): template"),
                (
                    progress({"pattern": "(", "template": "x"}),
                    "actions.run.progress.pattern does not compile",
                ),
                (
                    progress({"pattern": "(?P<done>\\d+)", "template": "{total}"}),
                    "progress.template names neither a group nor a sum: total",
                ),
                (
                    progress({"pattern": "(?P<done>\\d+)", "template": "{done!r}"}),
                    "progress.template allows only",
                ),
            ]
        )

    def test_confirm_rules(self) -> None:
        def confirm(value: object) -> dict[str, Any]:
            return action_with("undo", confirm=value)

        self.assert_refusals(
            [
                (confirm(3), "actions.undo.confirm must be a string"),
                (confirm(""), "actions.undo.confirm is empty"),
                (confirm("Undo {item}?"), "confirm names only {item_name}"),
                (confirm("Undo {item_name:a|b}?"), "confirm names only {item_name}"),
                (confirm("Undo {item_name!r}?"), "confirm names only {item_name}"),
                (confirm("Undo {}?"), "confirm names only {item_name}"),
                (confirm("Undo {item_name"), "confirm is not a valid template"),
            ]
        )

    def test_offer_when_rules(self) -> None:
        def offer(value: object) -> dict[str, Any]:
            return action_with("sync", offer_when=value)

        self.assert_refusals(
            [
                (offer([]), "actions.sync.offer_when must be a JSON object"),
                (offer({"field": "unsynced"}), "offer_when is missing key(s): above"),
                (offer({"field": 3, "above": 0}), "offer_when.field must be a string"),
                (
                    offer({"field": "timed", "above": 0}),
                    "offer_when.field names neither a group nor a sum of run's summary",
                ),
                (offer({"field": "got", "above": -1}), "above must be a whole number"),
                (offer({"field": "got", "above": 1.5}), "above must be a whole number"),
                (
                    offer({"field": "got", "above": True}),
                    "above must be a whole number",
                ),
            ]
        )

    def test_phase_one_undo_follows_the_command_rules(self) -> None:
        self.assertIn("undo", _refused(sample_document(undo=["{python}", "x"])))
        self.assertIn("undo must be a list", _refused(sample_document(undo="x")))


class PythonRolesTests(unittest.TestCase):
    """Every interpreter role an action names, "" for the plain placeholder."""

    def test_roles_of_the_example(self) -> None:
        actions = dk_actions.parse_actions({"actions": copy.deepcopy(ACTIONS)})
        self.assertEqual(dk_actions.python_roles(actions), frozenset({"", "sync"}))

    def test_no_python(self) -> None:
        fields = sample_document(command=["/bin/echo", "{item}"], undo=None)
        actions = dk_actions.parse_actions(fields)
        self.assertEqual(dk_actions.python_roles(actions), frozenset())


class ActionArgvTests(unittest.TestCase):
    """An action's command becomes argv, each role filled from the interpreters given."""

    def setUp(self) -> None:
        self.actions = dk_actions.parse_actions({"actions": copy.deepcopy(ACTIONS)})
        self.tool_dir = Path("/tools/kit/dock")
        self.item = Path("/Music/Album")

    def test_each_role_is_filled(self) -> None:
        pythons = {"": "/py/default", "sync": "/py/sync"}
        script = str(self.tool_dir.parent / "lyricstool.py")
        run = dk_argv.action_argv(
            self.actions["run"], self.tool_dir, self.item, pythons
        )
        sync = dk_argv.action_argv(
            self.actions["sync"], self.tool_dir, self.item, pythons
        )
        self.assertEqual(run[:2], ["/py/default", script])
        self.assertEqual(run[4], str(self.item))
        self.assertEqual(
            sync,
            ["/py/sync", script, "sync", "--album", str(self.item)],
        )

    def test_a_missing_role_is_named(self) -> None:
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_argv.action_argv(
                self.actions["sync"], self.tool_dir, self.item, {"": "/py"}
            )
        self.assertIn("'sync'", str(caught.exception))

    def test_a_missing_default_is_named(self) -> None:
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            dk_argv.action_argv(
                self.actions["run"], self.tool_dir, self.item, {"sync": "/py"}
            )
        self.assertIn("{python}", str(caught.exception))


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)

#: The keys an action may hold, the three that name other actions, and one name that is
#: not a key.
_ACTION_KEYS = sorted(
    {
        *ACTIONS["run"],
        *ACTIONS["undo"],
        *ACTIONS["sync"],
        "offered_on",
        "pictures",
        "extra",
    }
)
#: Values near the shapes of the keys that name other actions, so a mutation reaches past
#: the first type check into the cross-action rules.
_NAMES = st.lists(st.sampled_from([*ACTIONS, "nope"]), max_size=4)
_LINKED = (
    _JSON
    | _NAMES
    | st.lists(
        st.fixed_dictionaries(
            {"label": st.text(max_size=4), "files": _NAMES, "action": _NAMES}
        ).map(lambda entry: {**entry, "action": (entry["action"] or ["sync"])[0]}),
        max_size=3,
    )
)


def _action_mutations() -> st.SearchStrategy[dict[str, Any]]:
    """ACTIONS with one key of one action replaced by arbitrary JSON, or removed.

    The key `because` is sync's `offer_when.because`, the one nested key that names fields.
    """

    def mutate(name: str, key: str, value: object, drop: bool) -> dict[str, Any]:
        actions = actions_document()
        target = actions["sync"]["offer_when"] if key == "because" else actions[name]
        if drop:
            target.pop(key, None)
        else:
            target[key] = value
        return {"actions": actions}

    names = st.sampled_from(sorted(ACTIONS))
    keys = st.sampled_from([*_ACTION_KEYS, "because"])
    return st.builds(mutate, names, keys, _LINKED, st.booleans())


def _top_level() -> st.SearchStrategy[dict[str, Any]]:
    """A top level of arbitrary JSON under the keys parse_actions reads."""
    keys = st.sampled_from(["actions", "command", "timeout_seconds", "summary", "undo"])
    return st.dictionaries(keys, _JSON, max_size=5)


class ParseActionsFuzzTests(unittest.TestCase):
    """`parse_actions` never raises anything but ManifestError on any JSON value."""

    @given(
        st.one_of(
            _top_level(), _action_mutations(), _JSON.map(lambda v: {"actions": v})
        )
    )
    def test_fuzz_parse_actions(self, fields: dict[str, Any]) -> None:
        try:
            actions = dk_actions.parse_actions(fields)
        except dk_manifest.ManifestError:
            return
        # What it keeps holds the action rules.
        self.assertIn(dk_actions.RUN, actions)
        for action in actions.values():
            self.assertEqual(action.command.count("{item}"), 1)
            self.assertLessEqual(action.stop.grace_seconds, action.timeout_seconds)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest/pytest
    unittest.main()
