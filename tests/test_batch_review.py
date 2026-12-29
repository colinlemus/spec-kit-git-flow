"""Open or reuse one batch PR or MR on simulated GitHub and GitLab hosts."""

import re
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from tests.test_batch import BatchCase
from tests.test_batch_state import NOTES, ONE, TWO
from tests.test_flow import Fake as GitHubFake
from tests.test_gitlab_issues import Fake as GitLabFake
from tests.test_gitlab_issues import mark, mr
from tests.test_state import git

TEXT = "Closes #12 private task text"
TASKS = f"- [ ] T001 {TEXT}\n- [ ] T002 Two\n- [ ] T003 Three\n"
CLOSING = re.compile(r"\b(clos|fix|resolv|implement)", re.IGNORECASE)


class GitHubHost(GitHubFake):
    """GitHub with pull requests whose tip is read from the bare repository."""

    config = {"github": {"project": 7}}
    login = "github_client"

    def __init__(self, tip):
        super().__init__()
        self.tip = tip
        self.opened = []

    def task(self, key, state="open"):
        body = f"<!-- tools-spec-task:{key} -->"
        self.add_issue("demo", body=body, title="Issue")["state"] = state

    def set_issue(self, number, state):
        self.data[number - 1]["state"] = state

    def review(self, ref, body=None, draft=False, state="open", sha=None):
        project = {"full_name": self.repo}
        pull = {
            "number": 90 + len(self.pulls),
            "state": state,
            "draft": draft,
            "body": body,
            "head": {"ref": ref, "repo": project, "sha": sha or self.tip(ref)},
            "base": {"ref": "main", "repo": project},
        }
        self.pulls.append(pull)
        return pull

    def rest(self, method, path, data=None):
        if (method, path) != ("POST", "/pulls"):
            return super().rest(method, path, data)
        self.opened.append((data["title"], data["body"]))
        assert data["draft"] is False and data["base"] == "main", data
        return self.review(data["head"], data["body"])

    def writes_made(self):
        return len(self.writes) + len(self.opened)

    def remarks(self):
        return [comment["body"] for comment in self.comments]


class GitLabHost(GitLabFake):
    """GitLab with merge requests whose tip is read from the bare repository."""

    config = {"gitlab": {"board": 7}}
    login = "gitlab_host"

    def __init__(self, tip):
        super().__init__()
        self.tip = tip
        self.opened = []

    def task(self, key, state="open"):
        self.add(mark(key), state="opened" if state == "open" else state)

    def set_issue(self, number, state):
        self.row(number)["state"] = state

    def review(self, ref, body=None, draft=False, state="opened", sha=None):
        number = 90 + len(self.mrs)
        sha = sha or self.tip(ref)
        row = mr(number, state, ref, description=body, draft=draft, sha=sha)
        self.mrs.append(row)
        return row

    def post(self, endpoint, data):
        if endpoint != "merge_requests":
            return super().post(endpoint, data)
        self.opened.append((data["title"], data["description"]))
        assert data["target_branch"] == "main", data
        return self.review(data["source_branch"], data["description"])

    def writes_made(self):
        return len(self.writes()) + len(self.opened)

    def remarks(self):
        return [note for notes in self.notes.values() for note in notes]


class HostedBatch:
    """Cases that must behave the same on both hosts."""

    def setUp(self):
        super().setUp()
        self.host = self.adapter(lambda ref: git(self.origin, "rev-parse", ref))
        self.enterContext(
            patch.object(flow, self.adapter.login, return_value=self.host)
        )
        self.configure("echo private test output", TASKS, self.adapter.config)
        for key in (ONE, TWO):
            self.host.task(key)
            self.task(key)

    def reviews(self):
        return getattr(self.host, "pulls", None) or getattr(self.host, "mrs", [])

    def forget_result(self):
        """Drop the record, so that another batch would need another test."""
        git(self.origin, "update-ref", "-d", f"refs/notes/{NOTES}")

    def refused_by_host(self, message, *keys, runs=0):
        writes = self.host.writes_made()
        self.refused(message, *keys, runs=runs)
        self.assertEqual(self.host.writes_made(), writes)

    def test_one_open_review_lists_every_task_and_the_tested_commits(self):
        output = self.stdout(flow.batch, TWO, ONE)
        commit = self.published()
        ((title, body),) = self.host.opened
        self.assertEqual(title, f"Spec Kit batch {commit[:12]} of 2 tasks")
        self.assertEqual(
            body.splitlines()[:2],
            [f"Refs #2 · Spec Kit task {TWO}", f"Refs #1 · Spec Kit task {ONE}"],
        )
        self.assertIn(f"Tested on main at {self.main} as {commit}.", body)
        self.assertIn("merge commit", body)
        self.assertIn("If main has moved", body)
        self.assertIn(f"{self.name(commit)} → review #90\n", output)
        self.assertNotIn("by hand", output)
        self.assertEqual(self.host.writes_made(), 1)
        self.assertEqual(self.stages()["T001"], "Code Review")
        self.assertEqual(self.runs(), 1)

    def test_nothing_private_or_closing_reaches_the_review_or_the_output(self):
        output = self.stdout(flow.batch, ONE, TWO)
        ((title, body),) = self.host.opened
        for text in (title, body, output):
            self.assertNotRegex(text, CLOSING)
            self.assertNotIn("private", text)

    def test_auto_review_is_not_needed_and_not_changed_by_batch(self):
        config = {**self.adapter.config, "auto_review": False}
        self.configure(tasks=TASKS, host=config)
        flow.batch(self.root, ONE)
        self.assertEqual(len(self.host.opened), 1)

    def test_each_task_needs_exactly_one_open_issue_before_any_test(self):
        self.task("001:T003")
        self.refused_by_host("001:T003 needs an open task issue", ONE, "001:T003")
        self.host.set_issue(2, "closed")
        self.refused_by_host("001:T002 needs an open task issue", ONE, TWO)
        self.host.set_issue(2, "open" if self.adapter is GitHubHost else "opened")
        self.host.task(TWO)
        self.refused_by_host("Duplicate issues for 001:T002", ONE, TWO)

    def test_issue_closed_during_the_test_publishes_nothing(self):
        def close(*args):
            self.host.set_issue(1, "closed")

        with patch.object(flow, "check_commit", close):
            self.refused_by_host("001:T001 needs an open task issue", ONE, TWO)

    def test_rerun_reuses_the_review_without_writing(self):
        flow.batch(self.root, ONE, TWO)
        before = self.remote()
        writes = self.host.writes_made()
        output = self.stdout(flow.batch, ONE, TWO)
        self.assertIn("review #90", output)
        self.assertEqual(self.host.writes_made(), writes)
        self.assertEqual((self.remote(), self.runs()), (before, 1))

    def test_review_opened_by_hand_is_reused_with_the_missing_references(self):
        flow.batch(self.root, ONE, TWO)
        (review,) = self.reviews()
        for key in ("body", "description"):
            if key in review:
                review[key] = f"By hand\n\nRefs #1 · Spec Kit task {ONE}"
        flow.batch(self.root, ONE, TWO)
        self.assertEqual(len(self.host.opened), 1)
        self.assertEqual(self.host.remarks(), [f"Refs #2 · Spec Kit task {TWO}"])

    def test_draft_closed_moved_or_duplicate_review_is_refused_before_testing(self):
        flow.batch(self.root, ONE)
        name = self.name(self.published())
        reviews = self.reviews()
        (review,) = reviews
        self.forget_result()
        good = dict(review)
        for change, message in (
            ({"draft": True}, f"{name} has a draft review"),
            ({"state": "closed"}, f"{name} has a closed, unmerged review"),
        ):
            with self.subTest(change=change):
                review.update(change)
                self.refused_by_host(message, ONE, runs=1)
                review.clear()
                review.update(good)
        self.host.review(name)
        self.refused_by_host(f"Multiple open reviews for {name}", ONE, runs=1)
        reviews.clear()
        self.host.review(name, sha="b" * 40)
        self.refused_by_host("does not match the pushed tip", ONE, runs=1)

    def test_uncertain_creation_stops_and_is_never_repeated(self):
        real = self.host.review

        def lost(*args, **kwargs):
            real(*args, **kwargs)
            raise RuntimeError("private host reply")

        with patch.object(self.host, "review", lost):
            with self.assertRaises(RuntimeError) as caught:
                flow.batch(self.root, ONE, TWO)
        message = str(caught.exception)
        self.assertIn("may have been opened", message)
        self.assertIn("check the host", message)
        self.assertNotIn("private", message)
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(len(self.host.opened), 1)
        self.published()
        self.assertEqual(self.stages()["T001"], "In Progress")

        flow.batch(self.root, ONE, TWO)
        self.assertEqual(len(self.host.opened), 1)
        self.assertEqual(self.stages()["T001"], "Code Review")
        self.assertEqual(self.runs(), 1)

    def test_unconfirmed_reply_is_an_uncertain_creation(self):
        with patch.object(self.host, "tip", lambda ref: "b" * 40):
            with self.assertRaisesRegex(RuntimeError, "may have been opened"):
                flow.batch(self.root, ONE)
        self.assertEqual(len(self.host.opened), 1)
        self.assertEqual(self.stages()["T001"], "In Progress")

    def test_missing_permission_stops_before_testing(self):
        with patch.object(
            flow, self.adapter.login, side_effect=ValueError("Only the owner")
        ):
            self.refused("Only the owner", ONE)

    def test_failed_test_or_moved_branch_never_writes_to_the_host(self):
        self.configure("exit 1", TASKS, self.adapter.config)
        self.refused_by_host("status 1; nothing was published", ONE, runs=1)
        push = f"git push -q {self.origin} HEAD:refs/heads/{branch(ONE)}"
        self.configure(push, TASKS, self.adapter.config)
        with self.assertRaisesRegex(ValueError, "moved; nothing was published"):
            flow.batch(self.root, ONE)
        self.assertEqual(self.host.writes_made(), 0)
        self.assertEqual(self.batches(), set())


class GitHubBatchTests(HostedBatch, BatchCase):
    adapter = GitHubHost


class GitLabBatchTests(HostedBatch, BatchCase):
    adapter = GitLabHost
