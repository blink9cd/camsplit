"""Tests for cs_categorize_tools.scene_service: the private server held open for one run.

cs_ollama_server.start and require_model are replaced here (their own suite starts a fake
`ollama`), so each test chooses what is missing; no test starts a process.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_categorize_tools  # noqa: E402 - import follows the sys.path bootstrap above
import cs_ollama_server  # noqa: E402 - same bootstrap
from cs_categorize_record import Settings  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import Need, Scene  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    MissingToolError,
    ServiceError,
    UsageError,
)

MODEL = "qwen2.5vl:3b"
MISSING = MissingToolError(cs_ollama_server.NOT_INSTALLED)
NOT_PULLED = MissingToolError(cs_ollama_server.NO_MODEL.format(model=MODEL))
NOTE = "stopping the server failed too: TimeoutExpired"
#: The models folder of `settings()`, as named, absolute, and resolved.
HIDDEN = (Path("o"), Path(os.path.abspath(Path("o"))), Path("o").resolve())


class SceneServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = mock.Mock(spec=cs_ollama_server.Server, port=4242)
        self.start = self.enterContext(
            mock.patch.object(
                cs_categorize_tools.cs_ollama_server, "start", return_value=self.server
            )
        )
        self.require_model = self.enterContext(
            mock.patch.object(cs_categorize_tools.cs_ollama_server, "require_model")
        )

    def settings(self, scene: Need = "auto", model: str = MODEL) -> Settings:
        return Settings(scene=scene, caption_model=model, ollama_models=Path("o"))

    def test_an_installed_model_is_served_for_the_run_then_stopped(self) -> None:
        with cs_categorize_tools.scene_service(self.settings()) as job:
            self.assertEqual(job, SceneJob(4242, MODEL, None, HIDDEN))
            self.server.stop.assert_not_called()
        self.server.stop.assert_called_once_with()
        self.assertEqual(self.start.call_args.args, (Path("o"),))
        log_dir = self.start.call_args.kwargs["log_dir"]
        self.assertTrue(log_dir.name.startswith(cs_categorize_tools.LOG_PREFIX))
        self.assertFalse(log_dir.exists())
        self.require_model.assert_called_once_with(4242, MODEL, HIDDEN)

    def test_the_server_is_stopped_when_the_run_raises(self) -> None:
        with (
            self.assertRaises(RuntimeError),
            cs_categorize_tools.scene_service(self.settings()),
        ):
            raise RuntimeError("a clip broke")
        self.server.stop.assert_called_once_with()

    def test_off_starts_nothing(self) -> None:
        with cs_categorize_tools.scene_service(self.settings("off")) as job:
            self.assertEqual(job.skip, cs_categorize_tools.SCENE_OFF)
        self.start.assert_not_called()

    def test_auto_without_ollama_skips_saying_so(self) -> None:
        self.start.side_effect = MISSING
        with cs_categorize_tools.scene_service(self.settings()) as job:
            self.assertEqual(
                job.skip, Scene("", "skipped", cs_ollama_server.NOT_INSTALLED, MODEL)
            )

    def test_auto_without_the_model_skips_and_stops_the_server(self) -> None:
        self.require_model.side_effect = NOT_PULLED
        with cs_categorize_tools.scene_service(self.settings()) as job:
            self.assertEqual(job.skip, Scene("", "skipped", str(NOT_PULLED), MODEL))
            self.server.stop.assert_called_once_with()
        self.server.stop.assert_called_once_with()

    def test_require_raises_what_is_missing(self) -> None:
        for where, error in (("start", MISSING), ("require_model", NOT_PULLED)):
            with self.subTest(where=where):
                getattr(self, where).side_effect = error
                with (
                    self.assertRaises(MissingToolError) as caught,
                    cs_categorize_tools.scene_service(self.settings("require")),
                ):
                    self.fail("the run went on")
                self.assertIs(caught.exception, error)
                getattr(self, where).side_effect = None

    def test_an_unexpected_error_checking_the_model_still_stops_the_server(
        self,
    ) -> None:
        self.require_model.side_effect = KeyboardInterrupt
        with (
            self.assertRaises(KeyboardInterrupt),
            cs_categorize_tools.scene_service(self.settings()),
        ):
            self.fail("the run went on")
        self.server.stop.assert_called_once_with()

    def fail_stops(self) -> None:
        self.server.stop.side_effect = subprocess.TimeoutExpired("ollama", 5.0)

    def test_a_failed_stop_after_a_clean_run_raises_once_the_run_is_done(
        self,
    ) -> None:
        self.fail_stops()
        finished: list[bool] = []
        with (
            self.assertRaises(ServiceError) as caught,
            cs_categorize_tools.scene_service(self.settings()),
        ):
            finished.append(True)
        self.assertEqual(finished, [True])
        self.assertEqual(
            str(caught.exception),
            "the Ollama server could not be stopped: TimeoutExpired",
        )
        self.server.stop.assert_called_once_with()

    def test_a_failed_stop_keeps_the_runs_own_error(self) -> None:
        self.fail_stops()
        changed = InputChangedError("an input changed")
        with (
            self.assertRaises(InputChangedError) as caught,
            cs_categorize_tools.scene_service(self.settings()),
        ):
            raise changed
        self.assertIs(caught.exception, changed)
        self.assertEqual(changed.__notes__, [NOTE])
        self.server.stop.assert_called_once_with()

    def test_a_failed_stop_keeps_the_require_refusal(self) -> None:
        self.fail_stops()
        refusal = MissingToolError(cs_ollama_server.NO_MODEL.format(model=MODEL))
        self.require_model.side_effect = refusal
        with (
            self.assertRaises(MissingToolError) as caught,
            cs_categorize_tools.scene_service(self.settings("require")),
        ):
            self.fail("the run went on")
        self.assertIs(caught.exception, refusal)
        self.assertEqual(refusal.__notes__, [NOTE])
        self.server.stop.assert_called_once_with()

    def test_a_failed_stop_under_auto_without_the_model_raises_before_the_run(
        self,
    ) -> None:
        self.fail_stops()
        self.require_model.side_effect = NOT_PULLED
        with (
            self.assertRaises(ServiceError),
            cs_categorize_tools.scene_service(self.settings()),
        ):
            self.fail("the run went on")
        self.server.stop.assert_called_once_with()

    def test_a_hosted_model_is_refused_before_anything_starts(self) -> None:
        needs: tuple[Need, ...] = ("auto", "require")
        for need in needs:
            with self.subTest(need=need), self.assertRaises(UsageError):
                with cs_categorize_tools.scene_service(
                    self.settings(need, "qwen3-vl:235b-cloud")
                ):
                    self.fail("the run went on")
        self.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
