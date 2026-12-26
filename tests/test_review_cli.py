"""Review one pushed task against a bare remote and offline host adapters."""

import json
from contextlib import chdir
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.config import PATH
from spec_kit_git_flow.github.issues import GitHubHost
from spec_kit_git_flow.gitlab.issues import GitLabHost
from tests.test_flow import Fake, fake_board
from tests.test_state import TASKS, Repository, git

KEY = "001:T001"
REF = "task/001-T001"
GITHUB = {"github": {"project": 7}}
GITLAB = {"gitlab": {"board": 8}}


class ReviewCommand(Repository):
    def setUp(self):
        super().setUp()
        self.config = self.root / PATH
        self.github = self.enterContext(patch.object(flow, "github_client"))
        self.gitlab = self.enterContext(patch.object(flow, "gitlab_host"))

    def configure(self, host, enabled=True):
        data = {"main": "trunk", **host}
        if enabled is not None:
            data["auto_review"] = enabled
        self.config.write_text(json.dumps(data))
        git(self.root, "add", PATH)
        git(self.root, "commit", "-qm", "configure")
        git(self.root, "push", "-q", "origin", "HEAD:trunk")
        self.main = git(self.root, "rev-parse", "HEAD")

    def check_recovery(self, host, adapter, login):
        self.configure(host)
        tip = self.work(REF)
        self.work("task/001-T004")
        self.config.write_text('{"main": "trunk", "auto_review": false}')
        issue = {"number": 5, "state": "open"}
        opened = {"number": 9, "state": "open", "draft": False}
        candidate = dict(opened, tip=tip, body="Refs #5 · Spec Kit task 001:T001")
        reject = self.origin / "hooks/pre-receive"
        reject.write_text("#!/bin/sh\nexit 1\n")
        reject.chmod(0o755)
        with (
            patch.object(adapter, "issues", return_value={KEY: issue}),
            patch.object(
                adapter, "review_candidates", side_effect=[[], [candidate], [candidate]]
            ),
            patch.object(
                adapter, "open_review", autospec=True, return_value=opened
            ) as create,
            patch.object(adapter, "refer") as refer,
        ):
            with self.assertRaisesRegex(ValueError, "notes push was rejected"):
                flow.review(self.root, KEY)
            self.assertEqual(self.remote_notes(), "")
            login.assert_called_once_with(str(self.origin))
            create.assert_called_once()
            client_host, ref, _, body, sha = create.call_args.args
            self.assertIs(client_host.client, login.return_value)
            self.assertEqual((client_host.main, ref, sha), ("trunk", REF, tip))
            self.assertIn("Refs #5", body)

            reject.unlink()
            flow.review(self.root, KEY)
            self.assertEqual(self.remote_note_text(tip), "review")
            notes = self.remote_notes()
            flow.review(self.root, KEY)
            self.assertEqual(self.remote_notes(), notes)
            create.assert_called_once()
            refer.assert_not_called()

    def test_only_reviewed_issue_numbers_reach_host(self):
        self.configure({**GITHUB, "legacy_actions_issues": {KEY: 5}})
        self.work(REF)
        self.config.write_text('{"main":"trunk","github":{"project":7}}')
        with patch.object(flow.tracker, "ensure_review", return_value=9) as ensure:
            flow.review(self.root, KEY)
        self.assertEqual(ensure.call_args.args[0].client.legacy_actions_issues, {KEY: 5})

    def test_missing_legacy_task_aborts_sync_before_writes(self):
        self.configure({**GITHUB, "legacy_actions_issues": {"001:T999": 5}})
        with self.assertRaisesRegex(ValueError, "legacy_actions_issues"):
            flow.sync(self.root)
        self.github.assert_not_called()

    def test_github_reuses_review_after_rejected_note(self):
        self.check_recovery(GITHUB, GitHubHost, self.github)
        self.gitlab.assert_not_called()

    def test_gitlab_reuses_review_after_rejected_note(self):
        self.check_recovery(GITLAB, GitLabHost, self.gitlab)
        self.github.assert_not_called()

    def test_blocked_checked_done_or_unpushed_never_contacts_host(self):
        self.configure(GITHUB)
        self.work("task/001-T003")
        self.work("task/001-T002")
        self.work("task/001-T004", count=0)
        self.checked_work(REF, TASKS.replace("[ ] T001", "[X] T001"))
        for key, message in (
            ("001:T003", "(?i)blocked"),
            (KEY, "(?i)checked"),
            ("001:T002", "(?i)checked"),
            ("001:T004", "no commits"),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                flow.review(self.root, key)
        self.github.assert_not_called()
        self.assertEqual(self.remote_notes(), "")

    def test_authorization_failure_never_marks_review(self):
        self.configure(GITLAB)
        self.work(REF)
        self.gitlab.side_effect = ValueError("Maintainer required")
        with self.assertRaisesRegex(ValueError, "Maintainer"):
            flow.review(self.root, KEY)
        self.gitlab.assert_called_once()
        self.assertEqual(self.remote_notes(), "")

    def test_tip_changed_during_login_stops_before_host_write(self):
        self.configure(GITHUB)
        tip = self.work(REF)

        def login(url):
            self.work(REF, start=tip)
            return Fake()

        self.github.side_effect = login
        with (
            patch.object(flow.tracker, "ensure_review") as ensure,
            self.assertRaisesRegex(ValueError, REF),
        ):
            flow.review(self.root, KEY)
        ensure.assert_not_called()
        self.assertEqual(self.remote_notes(), "")

    def test_tip_changed_during_creation_stops_before_note(self):
        self.configure(GITHUB)
        self.work(REF)

        def moved(host, task, tip):
            self.work(REF, start=tip)
            return 9

        with (
            patch.object(flow.tracker, "ensure_review", side_effect=moved) as ensure,
            self.assertRaisesRegex(ValueError, REF),
        ):
            flow.review(self.root, KEY)
        ensure.assert_called_once()
        self.assertEqual(self.remote_notes(), "")

    def test_uncertain_host_write_is_not_retried_or_noted(self):
        self.configure(GITHUB)
        self.work(REF)
        with (
            patch.object(
                flow.tracker, "ensure_review", side_effect=RuntimeError("unknown")
            ) as ensure,
            self.assertRaisesRegex(RuntimeError, "unknown"),
        ):
            flow.review(self.root, KEY)
        ensure.assert_called_once()
        self.assertEqual(self.remote_notes(), "")

    def check_manual(self, host, enabled):
        self.configure(host, enabled)
        tip = self.work(REF)
        self.config.write_text(
            json.dumps({"main": "trunk", "auto_review": True, **GITHUB})
        )
        flow.review(self.root, KEY, implemented=True)
        self.assertEqual(self.remote_notes(), "")
        flow.review(self.root, KEY)
        self.assertEqual(self.remote_note_text(tip), "review")
        self.github.assert_not_called()
        self.gitlab.assert_not_called()

    def test_local_opt_in_cannot_override_default(self):
        self.check_manual(GITHUB, None)

    def test_local_opt_in_cannot_override_opt_out(self):
        self.check_manual(GITLAB, False)

    def test_local_host_cannot_override_git_only(self):
        self.check_manual({}, True)

    def test_sync_and_status_never_request_review_for_pushed_work(self):
        self.configure(GITHUB)
        self.work(REF)
        self.work("task/001-T003", count=0)
        self.work("task/001-T004")
        self.github.return_value = Fake()
        with (
            patch.object(flow, "Board", return_value=fake_board()),
            patch.object(GitHubHost, "open_review") as create,
        ):
            flow.status(self.root)
            self.github.assert_not_called()
            flow.sync(self.root)
        create.assert_not_called()
        self.assertEqual(self.remote_notes(), "")
        self.assertIn(REF, self.github.return_value.pull_reads)
        self.assertIn("task/001-T004", self.github.return_value.pull_reads)

    def test_implemented_requires_clean_checkout_at_pushed_tip(self):
        self.configure(GITLAB)
        tip = self.work(REF)
        with self.assertRaises(ValueError):
            flow.review(self.root, KEY, implemented=True)
        git(self.root, "checkout", "-qb", REF, tip)
        dirty = self.root / "unfinished"
        dirty.write_text("pending")
        with self.assertRaises(ValueError):
            flow.review(self.root, KEY, implemented=True)
        self.gitlab.assert_not_called()
        self.assertEqual(self.remote_notes(), "")
        dirty.unlink()
        with (
            chdir(self.root),
            patch("sys.argv", ["git_flow.py", "review", KEY, "--implemented"]),
            patch.object(flow.tracker, "ensure_review", return_value=9) as ensure,
        ):
            flow.main()
        ensure.assert_called_once()
        host, task, sha = ensure.call_args.args
        self.assertIsInstance(host, GitLabHost)
        self.assertEqual((task.key, sha), (KEY, tip))
        self.assertEqual(self.remote_note_text(tip), "review")
