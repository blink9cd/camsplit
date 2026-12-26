"""Regression tests for loopback review keep-outputs defaults and fail-closed guards."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))
if str(_DOCK_DIR / "tests") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "tests"))

import cd_cli  # noqa: E402 - sibling src/ inserted above
import cd_review_server  # noqa: E402 - sibling src/ inserted above
import cd_review_tape  # noqa: E402 - sibling src/ inserted above
import cd_route  # noqa: E402 - sibling src/ inserted above
import dock_case  # noqa: E402 - sibling tests/ inserted above


class ReviewKeepDefaultsTest(dock_case.JobCase):
    """keep_retire is threaded from Dock settings and unset keep_dest fails closed (403)."""

    def setUp(self) -> None:
        super().setUp()
        self.split_run = self.work / "tape" / "run-01"
        self.split_run.mkdir(parents=True)

    def test_global_defaults_threads_keep_retire(self) -> None:
        routed_default = cd_route.Routed(
            self.work, [], [], keep_dest=self.root / "kept"
        )
        self.assertIs(cd_cli._global_defaults(routed_default)["keep_retire"], True)
        routed_no_retire = cd_route.Routed(
            self.work, [], [], keep_dest=self.root / "kept", keep_retire=False
        )
        self.assertIs(cd_cli._global_defaults(routed_no_retire)["keep_retire"], False)

    def test_handle_action_pins_keep_retire_and_fails_closed_without_keep_dest(
        self,
    ) -> None:
        fake_dispatch = mock.MagicMock(
            return_value={"schema": 1, "exit": 0, "report": "", "warnings": []}
        )
        defaults: dict[str, object] = {
            "work": str(self.work),
            "keep_dest": str(self.root / "kept"),
            "keep_retire": False,
        }
        status, _ = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "1",
                "action": "keep-outputs",
                "request": {
                    "run_dir": str(self.split_run),
                    "dest": "/evil",
                    "retire": True,
                },
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults=defaults,
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            fake_dispatch.call_args.args[1]["dest"], str(self.root / "kept")
        )
        self.assertIs(fake_dispatch.call_args.args[1]["retire"], False)

        fake_dispatch.reset_mock()
        for missing_defaults in (None, {"work": str(self.work)}):
            status_403, body_403 = cd_review_server.handle_action(
                token="t",
                given_token="t",
                payload={
                    "id": "2",
                    "action": "keep-outputs",
                    "request": {"run_dir": str(self.split_run), "dest": "/evil"},
                },
                dispatcher=fake_dispatch,
                run_dir=self.split_run,
                tape=self.tape,
                global_defaults=missing_defaults,
            )
            self.assertEqual(status_403, 403)
            self.assertFalse(body_403["ok"])
            fake_dispatch.assert_not_called()

    def test_apply_session_defaults_partial_keep_keys(self) -> None:
        only_retire = cd_review_tape.apply_session_defaults(
            "keep-outputs",
            {"run_dir": str(self.split_run), "retire": True},
            {"keep_retire": False},
        )
        self.assertIs(only_retire["retire"], False)
        self.assertNotIn("dest", only_retire)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
