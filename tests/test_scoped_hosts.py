"""Single-task sync against a bare Git repository and offline host adapters."""

import json
from unittest.mock import Mock, patch

import git_flow as flow
from spec_kit_git_flow.config import PATH
from tests.test_board import item, membership, memberships, page, updated
from tests.test_flow import Fake as GitHub
from tests.test_gitlab_issues import Fake as GitLab
from tests.test_gitlab_issues import mark
from tests.test_state import TASKS, Repository

KEY = "001:T001"
REF = "task/001-T001"
CATALOG = TASKS.replace("T001 Open", "T001 Open (depends on T002)")
GITHUB = {"github": {"project": 7}}
GITLAB = {"gitlab": {"board": 7}}


class ScopedHosts(Repository):
    def configure(self, host, *, done=False):
        config = self.root / PATH
        config.write_text(json.dumps(host))
        self.publish(CATALOG)
        self.merge(self.work(REF), f"Merge branch '{REF}'")
        if done:
            self.publish(CATALOG.replace("[ ] T001", "[x] T001"))
        config.write_text("{}")

    def github(self, *responses):
        client = GitHub()
        for key in (KEY, "001:T002", "001:T003"):
            client.add_issue("demo", body=f"<!-- tools-spec-task:{key} -->")
        client.pages = Mock(wraps=client.pages)
        client.graphql = Mock(side_effect=responses)
        self.enterContext(patch.object(flow, "github_client", return_value=client))
        return client

    def test_github_moves_only_the_selected_card_beyond_page_one(self):
        self.configure(GITHUB)
        update = {"projectV2Item": {"id": "card-project"}}
        client = self.github(
            page(cursor="more"),
            memberships(membership("project", "2"), issue="I1"),
            {"updateProjectV2ItemFieldValue": update},
        )

        flow.sync(self.root, KEY)

        first, lookup, move = client.graphql.call_args_list
        self.assertIsNone(first.kwargs["after"])
        self.assertEqual(lookup.kwargs, {"issue": "I1", "after": None})
        self.assertEqual(move.kwargs["item"], "card-project")
        self.assertEqual(move.kwargs["option"], "3")
        self.assertFalse(client.writes)
        self.assertFalse(set(client.pull_reads) - {REF})
        for call in client.pages.call_args_list:
            self.assertTrue(call.args[0].startswith("/pulls?"))
        self.assertEqual(self.remote_branches(), {"refs/heads/main"})

    def test_github_respects_an_archived_card_beyond_page_one(self):
        self.configure(GITHUB)
        client = self.github(
            page(cursor="more"),
            memberships(membership("project", "1", archived=True), issue="I1"),
        )
        flow.sync(self.root, KEY)
        self.assertEqual(client.graphql.call_count, 2)
        self.assertFalse(client.writes)

    def test_github_settles_a_closed_issue_without_reopening_or_commenting(self):
        self.configure(GITHUB)
        client = self.github(page(item("I1", "1")), updated("I1"))
        client.data[0]["state"] = "closed"
        flow.sync(self.root, KEY)
        self.assertFalse(client.pull_reads)
        self.assertFalse(client.writes)
        self.assertEqual(client.graphql.call_args.kwargs["option"], "4")

    def test_github_missing_card_stops_before_deletion_or_closure(self):
        self.configure(GITHUB, done=True)
        client = self.github(page(cursor="more"), memberships(issue="I1"))
        before = self.remote_branches()
        with self.assertRaisesRegex(ValueError, "full sync"):
            flow.sync(self.root, KEY)
        self.assertEqual(self.remote_branches(), before)
        self.assertFalse(client.writes)

    def test_duplicate_unrelated_issue_still_blocks_scoped_sync(self):
        self.configure(GITHUB)
        client = self.github(page(item("I1", "1")))
        client.add_issue("demo", body="<!-- tools-spec-task:001:T003 -->")
        before = self.remote_branches()
        with self.assertRaisesRegex(ValueError, "Duplicate issues for 001:T003"):
            flow.sync(self.root, KEY)
        self.assertEqual(self.remote_branches(), before)
        self.assertFalse(client.writes)

    def test_ambiguous_gitlab_ready_label_cannot_close_an_unchecked_task(self):
        self.configure({**GITLAB, "statuses": {"ready": "Done"}})
        client = GitLab()
        client.add(mark(KEY), labels=["Code Review"])
        before = self.remote_branches()
        with patch.object(flow, "gitlab_host", return_value=client):
            with self.assertRaisesRegex(ValueError, "distinct"):
                flow.sync(self.root, KEY)
        self.assertFalse(client.writes())
        self.assertEqual(self.remote_branches(), before)

    def test_gitlab_only_changes_selected_status_label(self):
        self.configure(GITLAB)
        client = GitLab()
        for key in (KEY, "001:T002", "001:T003"):
            client.add(mark(key), labels=["Code Review", "human"])

        with patch.object(flow, "gitlab_host", return_value=client):
            flow.sync(self.root, KEY)
            flow.sync(self.root, KEY)

        self.assertEqual(client.row(1)["state"], "opened")
        self.assertEqual(client.row(1)["labels"], ["human", "Ready for Testing"])
        self.assertEqual(
            client.writes(),
            [
                (
                    "PUT",
                    "issues/1",
                    {"add_labels": "Ready for Testing", "remove_labels": "Code Review"},
                )
            ],
        )
        for call in client.calls:
            if call[0] == "PAGES":
                self.assertIn(call[1], ("members/all", "issues", "merge_requests"))
                if call[1] == "merge_requests":
                    self.assertEqual(call[2]["source_branch"], REF)
        self.assertEqual(self.remote_branches(), {"refs/heads/main"})

    def test_gitlab_closes_only_the_verified_issue_once(self):
        self.configure(GITLAB, done=True)
        client = GitLab()
        client.add(mark(KEY), labels=["Ready for Testing", "human"])
        client.add(mark("001:T002"))
        with patch.object(flow, "gitlab_host", return_value=client):
            flow.sync(self.root, KEY)
            self.assertEqual(client.row(1)["state"], "closed")
            self.assertEqual(client.row(1)["labels"], ["human"])
            self.assertEqual(client.row(2)["state"], "opened")
            note = f"Done on main · Spec Kit task {KEY}"
            self.assertEqual(client.notes, {"issues/1/notes": [note]})
            client.calls.clear()
            flow.sync(self.root, KEY)
            self.assertFalse(client.writes())

    def test_gitlab_leaves_a_parked_issue_alone(self):
        self.configure(GITLAB)
        client = GitLab()
        client.add(mark(KEY), labels=["Blocked", "In Progress"])
        with patch.object(flow, "gitlab_host", return_value=client):
            flow.sync(self.root, KEY)
        self.assertFalse(client.writes())

    def test_only_full_sync_repairs_a_missing_trusted_issue_and_its_links(self):
        self.configure(GITLAB)
        client = GitLab()
        client.add(mark(KEY), author=2)
        before = self.remote_branches()
        with (
            patch.object(flow, "gitlab_host", return_value=client),
            self.assertRaisesRegex(ValueError, "issue.*full sync"),
        ):
            flow.sync(self.root, KEY)
        self.assertEqual(self.remote_branches(), before)
        self.assertFalse(client.writes())

        with patch.object(flow, "gitlab_host", return_value=client):
            flow.sync(self.root)
        self.assertIn("refs/heads/task/001-T003", self.remote_branches())
        self.assertIn(mark(KEY), client.row(2)["description"])
        self.assertEqual(client.links, {3: [(2, "is_blocked_by")]})
