import json
import os
import unittest
from io import StringIO
from itertools import product
from unittest.mock import ANY, patch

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
        self.output = self.enterContext(patch("sys.stdout", new_callable=StringIO))

    def tearDown(self):
        self.assertNotIn("dummy", self.output.getvalue())
        self.assertNotIn("board-token", self.output.getvalue())

    @patch("spec_kit_github_flow.__main__.Client._api")
    def test_reject_wrong_target_or_non_main_before_remote_reads(self, api):
        os.environ["PROJECT_TOKEN"] = "board-token"
        for field in ("GITHUB_REF", "GITHUB_REPOSITORY"):
            with (
                patch.dict(os.environ, {field: "untrusted"}),
                self.assertRaises(ValueError),
            ):
                main()
        api.assert_not_called()
        self.sync.assert_not_called()

    @patch("spec_kit_github_flow.__main__.react")
    @patch("spec_kit_github_flow.__main__.Board")
    def test_repository_only_sync_and_pr_without_project_token(self, board, react):
        repo = {"full_name": "demo/tools"}
        payload = {
            "repository": repo,
            "action": "opened",
            "pull_request": {
                "number": 20,
                "head": {"ref": "task/001-T001", "repo": repo},
                "base": {"ref": "main"},
                "draft": False,
            },
        }
        self.event.return_value = json.dumps(payload)
        events = ("workflow_dispatch", "pull_request_target")
        for token, number, event in product((None, ""), (None, "7"), events):
            with (
                self.subTest(token=token, number=number, event=event),
                patch.dict(os.environ, GITHUB_EVENT_NAME=event),
            ):
                if token is not None:
                    os.environ["PROJECT_TOKEN"] = token
                if number is None:
                    del os.environ["PROJECT_NUMBER"]
                self.sync.reset_mock()
                react.reset_mock()
                start = self.output.tell()
                main()
                self.assertRegex(
                    self.output.getvalue()[start:],
                    r"(?i)::warning::(?=.*(?:board|projects?) updates)(?=.*skip)",
                )
                board.assert_not_called()
                if event == "workflow_dispatch":
                    self.sync.assert_called_once_with(
                        ANY, None, self.catalog.return_value
                    )
                    react.assert_not_called()
                else:
                    react.assert_called_once_with(ANY, None, event, payload)
                    self.sync.assert_not_called()

    @patch("spec_kit_github_flow.__main__.Client.graphql")
    def test_configured_token_requires_valid_project_number(self, graphql):
        os.environ["PROJECT_TOKEN"] = "board-token"
        for number in (None, "", "invalid", "0", "-1"):
            with self.subTest(number=number):
                if number is None:
                    del os.environ["PROJECT_NUMBER"]
                else:
                    os.environ["PROJECT_NUMBER"] = number
                with self.assertRaisesRegex(ValueError, "(?i)project[ _]number") as err:
                    main()
                self.assertNotIn("board-token", str(err.exception))
        graphql.assert_not_called()
        self.sync.assert_not_called()

    @patch("spec_kit_github_flow.__main__.Client.graphql", return_value={"user": None})
    def test_inaccessible_project_does_not_fall_back_to_repository_only(self, graphql):
        os.environ["PROJECT_TOKEN"] = "board-token"
        with self.assertRaisesRegex(RuntimeError, "accessible") as err:
            main()
        self.assertNotIn("board-token", str(err.exception))
        graphql.assert_called_once()
        self.sync.assert_not_called()

    @patch("spec_kit_github_flow.__main__.react")
    @patch("spec_kit_github_flow.__main__.Board")
    def test_start_with_one_page_and_skip_checkout_for_lifecycle_events(
        self, board, react
    ):
        os.environ["PROJECT_TOKEN"] = "board-token"
        for event, ref, lifecycle in (
            ("workflow_dispatch", "refs/heads/main", False),
            ("push", "refs/heads/main", False),
            ("push", "refs/heads/task/001-T001", True),
            ("issues", None, True),
            ("pull_request", None, True),
            ("pull_request_target", None, True),
        ):
            with self.subTest(event=event, ref=ref):
                for mock in (board, react, self.catalog, self.sync):
                    mock.reset_mock()
                os.environ["GITHUB_EVENT_NAME"] = event
                self.event.return_value = json.dumps(
                    {"repository": {"full_name": "demo/tools"}, "ref": ref}
                )
                main()
                board.assert_called_once_with(ANY, 7, lifecycle=True)
                if lifecycle:
                    self.catalog.assert_not_called()
                    react.assert_called_once()
                    self.assertIsNot(board.call_args.args[0], react.call_args.args[0])
                else:
                    self.sync.assert_called_once_with(
                        ANY, board.return_value, self.catalog.return_value
                    )
                    react.assert_not_called()
