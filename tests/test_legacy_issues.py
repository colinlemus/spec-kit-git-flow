import unittest
from unittest.mock import Mock

from spec_kit_git_flow.github.client import Client
from spec_kit_git_flow.github.issues import GitHubHost, sync
from spec_kit_git_flow.tasks import parse

KEY = "001:T001"
MARKER = "<!-- tools-spec-task:001:T001 -->"
OWNER = {"login": "demo", "type": "User"}


def issue(number=7, **changes):
    return {
        "number": number,
        "node_id": f"I{number}",
        "state": "open",
        "user": {"login": "github-actions[bot]", "type": "Bot"},
        "body": f"Imported notes\n\n{MARKER}",
        **changes,
    }


class LegacyIssues(unittest.TestCase):
    def setUp(self):
        self.client = Mock(spec=Client, owner="demo")
        self.client.pages.return_value = []
        self.client.name = "Tools"
        self.client.repo = "demo/Tools"
        self.client.legacy_actions_issues = {KEY: 7}
        self.host = GitHubHost(self.client)
        self.tasks = parse("001-search", "- [ ] T001 Find")
        self.board = Mock()

    def test_only_mapped_bot_issue_and_normal_owner_issues_are_tasks(self):
        self.client.issue_history.return_value = [
            issue(6),
            issue(),
            issue(8, user=OWNER, body=MARKER.replace("T001", "T002")),
        ]
        found = self.host.issues()
        self.assertEqual(set(found), {KEY, "001:T002"})
        self.assertEqual(found[KEY]["node"], "I7")
        self.assertEqual(found["001:T002"]["node"], "I8")
        self.client.rest.assert_not_called()

    def test_no_mapping_still_ignores_bot_issues(self):
        del self.client.legacy_actions_issues
        self.client.issue_history.return_value = [issue(), issue(8, body=MARKER * 2)]
        self.assertEqual(self.host.issues(), {})

    def test_sync_does_not_recreate_or_reopen_a_closed_legacy_issue(self):
        self.client.issue_history.return_value = [issue(state="closed")]
        sync(self.client, None, self.tasks)
        self.client.rest.assert_not_called()

    def assert_refused(self, rows):
        self.client.issue_history.return_value = rows
        with self.assertRaises(ValueError):
            sync(self.client, self.board, self.tasks)
        self.client.rest.assert_not_called()
        self.assertFalse(self.board.mock_calls)

    def test_mapped_number_requires_exact_author_and_single_current_marker(self):
        self.client.same_repository.return_value = True
        for row in (
            issue(user=OWNER),
            issue(user=None),
            issue(user={"login": "github-actions[bot]"}),
            issue(user={"login": "github-actions[bot]", "type": "User"}),
            issue(user={"login": "other[bot]", "type": "Bot"}),
            issue(pull_request={}),
            issue(body=None),
            issue(body=MARKER.replace("tools", "old-tools")),
            issue(body=MARKER.replace("T001", "T002")),
            issue(body=MARKER * 2),
            issue(7.0),
        ):
            with self.subTest(row=row):
                self.assert_refused([row])
        self.client.same_repository.assert_not_called()

    def test_missing_or_duplicate_targets_stop_sync_before_writes(self):
        for rows in (
            [],
            [issue(8, user=OWNER)],
            [issue(), issue()],
            [issue(8, user=OWNER), issue()],
            [issue(), issue(8, user=OWNER)],
        ):
            with self.subTest(rows=rows):
                self.assert_refused(rows)
        self.client.legacy_actions_issues["001:T002"] = 9
        self.assert_refused([issue()])

    def test_mapping_needs_distinct_positive_integer_issue_numbers(self):
        for number in (True, 0, -1, "7"):
            with self.subTest(number=number):
                self.client.legacy_actions_issues = {KEY: number}
                self.assert_refused([issue(number)])
        self.client.legacy_actions_issues = {KEY: True}
        self.assert_refused([issue(1)])
        self.client.legacy_actions_issues = {"001:T002": 7, KEY: 7}
        self.assert_refused([issue()])
