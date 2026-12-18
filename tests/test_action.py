import json
import os
import unittest
from unittest.mock import patch

from spec_kit_github_flow.__main__ import main


class ActionTests(unittest.TestCase):
    def setUp(self):
        env = {
            "GITHUB_REPOSITORY": "demo/tools",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GH_TOKEN": "dummy",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_PATH": "event",
            "GITHUB_WORKSPACE": "workspace",
            "PROJECT_NUMBER": "7",
        }
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.event = self.enterContext(
            patch(
                "pathlib.Path.read_text",
                return_value=json.dumps({"repository": {"full_name": "demo/tools"}}),
            )
        )
        self.sync = self.enterContext(patch("spec_kit_github_flow.__main__.sync"))
        self.catalog = self.enterContext(patch("spec_kit_github_flow.__main__.catalog"))

    def test_reject_wrong_target_or_non_main_before_sync(self):
        for field in ("GITHUB_REF", "GITHUB_REPOSITORY"):
            with (
                patch.dict(os.environ, {field: "untrusted"}),
                self.assertRaises(ValueError),
            ):
                main()
        self.sync.assert_not_called()

    def test_missing_project_secret_only_allows_catalog(self):
        main()
        self.sync.assert_called_once()
        self.assertIsNone(self.sync.call_args.args[1])
        with (
            patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request_target"}),
            self.assertRaises(RuntimeError),
        ):
            main()

    @patch("spec_kit_github_flow.__main__.react")
    @patch("spec_kit_github_flow.__main__.Board")
    def test_events_do_not_read_checkout(self, board, react):
        with patch.dict(
            os.environ,
            {
                "GITHUB_EVENT_NAME": "pull_request_target",
                "PROJECT_TOKEN": "board-token",
            },
        ):
            main()
        self.catalog.assert_not_called()
        board.assert_called_once()
        react.assert_called_once()
        self.assertIsNot(board.call_args.args[0], react.call_args.args[0])
