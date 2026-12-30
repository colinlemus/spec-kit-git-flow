"""Take a batch from one test run to Done, Git-only and on both simulated hosts."""

from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from tests.test_batch import BatchCase
from tests.test_batch_review import GitHubHost, GitLabHost
from tests.test_batch_state import ONE, TASKS, THREE, TWO
from tests.test_flow import fake_board
from tests.test_state import git

CHECKED = TASKS.replace("[ ] T001", "[x] T001").replace("[ ] T003", "[x] T003")
READY, DONE = "Ready for Testing", "Done"


class Journey:
    """One batch of a blocker and its dependent, with another task left alone."""

    config = None

    def setUp(self):
        super().setUp()
        self.connect()
        if self.config:
            self.configure(host=self.config)
        for key in (ONE, TWO, THREE):
            self.task(key)

    def test_one_test_run_and_one_merge_finish_both_tasks(self):
        other = self.tips(TWO)
        flow.batch(self.root, THREE, ONE)
        commit = self.published()
        self.assertEqual(self.merges(commit), self.expected(ONE, THREE))
        self.expect("Code Review")
        self.check_review(self.name(commit))

        self.land(commit)
        self.merge_review()
        flow.sync(self.root, ONE, THREE)
        self.expect(READY)
        self.check_issues(READY)
        self.assertEqual(self.heads(), {branch(TWO)})

        self.configure(tasks=CHECKED, host=self.config)
        flow.sync(self.root, ONE, THREE)
        self.expect(DONE)
        self.check_issues(DONE)
        self.assertEqual(self.tips(TWO), other)
        self.assertEqual(self.heads(), {branch(TWO)})
        self.assertEqual(self.runs(), 1)

    def expect(self, stage):
        stages = self.stages()
        self.assertEqual((stages["T001"], stages["T003"]), (stage, stage))
        self.assertEqual(stages["T002"], "In Progress")


class GitOnlyJourneyTests(Journey, BatchCase):
    def connect(self):
        for name in ("github_client", "gitlab_host"):
            self.enterContext(patch.object(flow, name, side_effect=AssertionError(name)))

    def check_review(self, name):
        self.assertIn(f"git merge --no-ff origin/{name}", "\n".join(self.printed()))

    def merge_review(self):
        pass

    def check_issues(self, stage):
        pass


class HostedJourney(Journey):
    def connect(self):
        self.host = self.adapter(lambda ref: git(self.origin, "rev-parse", ref))
        self.config = self.adapter.config
        self.enterContext(patch.object(flow, self.adapter.login, return_value=self.host))
        for key in (ONE, TWO, THREE):
            self.host.task(key)

    def check_review(self, name):
        ((_, body),) = self.host.opened
        self.assertIn(f"Refs #1 · Spec Kit task {ONE}\n", body)
        self.assertIn(f"Refs #3 · Spec Kit task {THREE}\n", body)

    def check_issues(self, stage):
        state = "closed" if stage == DONE else "open"
        self.assertEqual(self.issue(1), (state, stage))
        self.assertEqual(self.issue(3), (state, stage))
        self.assertEqual(self.issue(2), ("open", "Code Review"))
        self.assertEqual(len(self.host.opened), 1)


class GitHubJourneyTests(HostedJourney, BatchCase):
    adapter = GitHubHost

    def connect(self):
        super().connect()
        self.board = fake_board(**dict.fromkeys(("I1", "I2", "I3"), "Code Review"))
        self.enterContext(patch.object(flow, "Board", return_value=self.board))

    def merge_review(self):
        self.host.pulls[0].update(state="closed", merged_at="2026-01-01T00:00:00Z")

    def issue(self, number):
        return self.host.data[number - 1]["state"], self.board.cards[f"I{number}"]


class GitLabJourneyTests(HostedJourney, BatchCase):
    adapter = GitLabHost

    def connect(self):
        super().connect()
        for row in self.host.rows:
            row["labels"] = ["Code Review", "human"]

    def merge_review(self):
        self.host.mrs[0]["state"] = "merged"

    def issue(self, number):
        row = self.host.row(number)
        labels = [name for name in row["labels"] if name != "human"]
        state = "closed" if row["state"] == "closed" else "open"
        return state, *(labels or [DONE])
