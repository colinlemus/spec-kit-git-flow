import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urljoin

from spec_kit_github_flow import flow
from spec_kit_github_flow.client import Client
from spec_kit_github_flow.flow import catalog, react, sync
from spec_kit_github_flow.tasks import parse


class Fake:
    repo = "demo/tools"
    owner = "demo"
    name = "tools"

    def __init__(self):
        self.data = []
        self.branches = {"main": "abc"}
        self.branch_reads = []
        self.main_sha = "def"
        self.blocks = []
        self.comments = []
        self.pulls = []
        self.events = {}
        self.ahead = {}
        self.pull_reads = []
        self.event_reads = []
        self.compares = []
        self.writes = []

    def add_issue(self, login, **data):
        n = len(self.data) + 1
        issue = dict(
            data,
            id=n + 100,
            number=n,
            state="open",
            node_id=f"I{n}",
            user={"login": login},
        )
        self.data.append(issue)
        return issue

    def issue_history(self):
        return list(self.data)

    def pages(self, path):
        if path.startswith("/branches?"):
            self.branch_reads.append(path)
            return [
                {"name": name, "commit": {"sha": sha}}
                for name, sha in self.branches.items()
            ]
        if "blocked_by" in path:
            return [{"id": i} for i in self.blocks]
        if "comments" in path:
            return self.comments
        if path.startswith("/pulls?"):
            ref = parse_qs(path.partition("?")[2])["head"][0].partition(":")[2]
            self.pull_reads.append(ref)
            return [p for p in self.pulls if p.get("head", {}).get("ref", ref) == ref]
        if path.endswith("/events?per_page=100"):
            number = int(path.split("/")[2])
            self.event_reads.append(number)
            return self.events.get(number, [])
        raise AssertionError(path)

    def rest(self, method, path, data=None):
        if method == "GET":
            if path == "/branches/main":
                self.branch_reads.append(path)
                return {"commit": {"sha": self.main_sha}}
            if path.startswith("/compare/main..."):
                ref = path.removeprefix("/compare/main...").partition("?")[0]
                self.compares.append(ref)
                return {"ahead_by": self.ahead.get(ref, 0)}
            raise AssertionError(path)
        self.writes.append((method, path))
        if path == "/issues":
            return self.add_issue("github-actions[bot]", **data)
        if path == "/git/refs":
            assert data["ref"].startswith("refs/heads/task/")
            self.branches[data["ref"][11:]] = data["sha"]
        elif "blocked_by" in path:
            self.blocks.append(data["issue_id"])
        elif "comments" in path:
            self.comments.append(data)
        elif method == "PATCH":
            issue = self.data[int(path.split("/")[-1]) - 1]
            issue.update(data)
            return issue
        else:
            raise AssertionError(path)


def fake_board(**cards):
    """A board double that keeps card statuses like the real Board."""
    board = Mock()
    board.cards = dict(cards)
    board.status.side_effect = board.cards.get
    board.ensure_item.side_effect = board.cards.setdefault
    board.set_status.side_effect = board.cards.__setitem__
    return board


def board_writes(board):
    return [c for c in board.mock_calls if c[0] != "status"]


class Flow(unittest.TestCase):
    def setUp(self):
        self.git, self.board = Fake(), fake_board()
        self.tasks = parse(
            "001-search",
            "- [ ] T001 Find\n- [ ] T002 Display (depends on T001)\n- [x] T003 Done",
        )
        self.tasks += parse("002-index", "- [ ] T001 Index")
        self.pr = {
            "number": 20,
            "base": {"ref": "main"},
            "head": {"ref": "task/001-T001", "repo": {"full_name": self.git.repo}},
            "draft": False,
            "merged": False,
        }

    def test_sync_idempotent_scoped_with_sources_and_dependencies(self):
        sync(self.git, self.board, self.tasks)
        self.assertEqual(len(self.git.data), 3)
        self.assertEqual(
            self.git.branches,
            {
                "main": "abc",
                "task/001-T001": "abc",
                "task/001-T002": "abc",
                "task/002-T001": "abc",
            },
        )
        self.assertIn("001-search/tasks.md#L2", self.git.data[1]["body"])
        self.assertIn("task/001-T002", self.git.data[1]["body"])
        self.assertEqual(self.git.blocks, [101])
        self.board.ensure_item.assert_any_call("I1", "Backlog")
        self.git.branches["task/001-T001"] = "work"
        self.git.writes.clear()
        sync(self.git, self.board, self.tasks)
        self.assertFalse(self.git.writes)
        self.assertEqual(self.git.branches["task/001-T001"], "work")

    def test_new_tasks_load_board_once_before_creating_issues_or_branches(self):
        self.board.load_remaining.side_effect = RuntimeError("board unavailable")
        with self.assertRaisesRegex(RuntimeError, "board unavailable"):
            sync(self.git, self.board, self.tasks)
        self.assertEqual(self.board.mock_calls, [call.load_remaining()])
        self.assertFalse(self.git.writes)

    def test_unfinished_body_link_run_is_one_candidate(self):
        run = "[a](" * 4000
        matches = list(flow.BODY_LINK.finditer(run))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].span(), (2, len(run)))

    def test_sync_resolves_only_complete_body_links_and_preserves_notes(self):
        sync(self.git, None, self.tasks[:1])
        issue = self.git.data[0]
        note = "[Human](notes.md)"
        issue["body"] += "\n" + note
        literal = "[empty]() [broken](two words) [a]([b](missing\u2003"
        tasks = parse(
            "001-search",
            f"- [ ] T001 {literal}[doc](doc.md) [nested](a(b)c) [tail](open",
        )
        folder = "https://github.com/demo/tools/blob/main/specs/001-search/"
        with patch("spec_kit_github_flow.flow.urljoin", wraps=urljoin) as join:
            sync(self.git, None, tasks)
        self.assertEqual(
            join.call_args_list, [call(folder, "doc.md"), call(folder, "a(b")]
        )
        self.assertIn(
            f"\n\n{literal}[doc]({folder}doc.md) [nested]({folder}a(b)c) [tail](open\n{flow.END}",
            issue["body"],
        )
        self.assertTrue(issue["body"].endswith("\n" + note))
        self.git.writes.clear()
        sync(self.git, None, tasks)
        self.assertFalse(self.git.writes)

    def test_inactive_catalog_skips_branches_and_rendering(self):
        issue = self.git.add_issue("demo", body="<!-- tools-spec-task:001:T001 -->")
        issue["state"] = "closed"
        tasks = parse("001-search", "- [ ] T001 Closed\n- [x] T002 Done")
        with patch("spec_kit_github_flow.flow.render") as render:
            sync(self.git, self.board, tasks)
        render.assert_not_called()
        self.assertFalse(self.git.branch_reads)
        self.assertFalse(self.git.writes)
        self.assertFalse(board_writes(self.board))

    def test_checked_catalog_still_rejects_duplicate_issues(self):
        for login in ("demo", "github-actions[bot]"):
            self.git.add_issue(login, body="<!-- tools-spec-task:001:T003 -->")
        with self.assertRaisesRegex(ValueError, "Duplicate issues"):
            sync(self.git, self.board, parse("001-search", "- [x] T003 Done"))
        self.assertFalse(self.git.branch_reads)
        self.assertFalse(self.git.writes)

    def test_all_refs_present_still_repairs_missing_blockers(self):
        sync(self.git, self.board, self.tasks)
        self.assertEqual(self.git.branch_reads, ["/branches?per_page=100"])
        self.git.branch_reads.clear()
        self.git.writes.clear()
        self.git.blocks.clear()
        del self.git.branches["main"]
        sync(self.git, self.board, self.tasks)
        self.assertEqual(self.git.branch_reads, ["/branches?per_page=100"])
        self.assertEqual(
            self.git.writes, [("POST", "/issues/2/dependencies/blocked_by")]
        )
        self.assertEqual(self.git.blocks, [101])

    def test_missing_main_sha_fetched_once_for_all_missing_refs(self):
        self.git.branches = {"main": None, "task/001-T001": "work"}
        sync(self.git, self.board, self.tasks)
        self.assertEqual(
            self.git.branch_reads, ["/branches?per_page=100", "/branches/main"]
        )
        self.assertEqual(self.git.branches["task/001-T001"], "work")
        self.assertEqual(self.git.branches["task/001-T002"], "def")
        self.assertEqual(self.git.branches["task/002-T001"], "def")

    def test_unavailable_main_fails_before_any_mutation(self):
        self.git.branches = {"task/001-T001": "work"}
        self.git.main_sha = ""
        with self.assertRaisesRegex(RuntimeError, "main"):
            sync(self.git, self.board, self.tasks)
        self.assertFalse(self.git.writes)
        self.assertFalse(self.board.mock_calls)

    def test_duplicate_and_missing_dependency_fail_before_writes(self):
        for tasks in (self.tasks * 2, self.tasks[1:]):
            with self.assertRaises(ValueError):
                sync(self.git, self.board, tasks)
        self.assertFalse(self.git.writes)

    def test_cross_spec_cycle_including_checked_history_blocks_all_writes(self):
        tasks = parse("001-first", "- [ ] T001 A (depends on 002:T002)")
        tasks += parse("002-second", "- [x] T002 B (depends on 001:T001)")
        self.git.pages = Mock(wraps=self.git.pages)
        self.git.issue_history = Mock(wraps=self.git.issue_history)
        with self.assertRaisesRegex(ValueError, "cycle") as caught:
            sync(self.git, self.board, tasks)
        for key in ("001:T001", "002:T002"):
            self.assertIn(key, str(caught.exception))
        self.git.pages.assert_not_called()
        self.git.issue_history.assert_not_called()
        self.assertFalse(self.git.writes)
        self.assertFalse(self.board.mock_calls)

    def test_task_update_keeps_user_notes_and_title(self):
        sync(self.git, self.board, self.tasks)
        issue = self.git.data[0]
        issue["body"] += "\nHandwritten note."
        issue["title"] = "[001 T001] Custom"
        sync(self.git, self.board, parse("001-search", "- [ ] T001 Revised"))
        self.assertIn("Revised", issue["body"])
        self.assertIn("Handwritten note.", issue["body"])
        self.assertEqual(issue["title"], "[001 T001] Custom")

    def test_closed_is_not_reopened_or_rebranched(self):
        sync(self.git, self.board, self.tasks)
        self.git.data[0]["state"] = "closed"
        del self.git.branches["task/001-T001"]
        sync(self.git, self.board, self.tasks)
        self.assertNotIn("task/001-T001", self.git.branches)
        self.assertEqual(self.git.data[0]["state"], "closed")

    def test_push_review_merge_and_acceptance(self):
        sync(self.git, self.board, self.tasks)
        push = {"ref": "refs/heads/task/001-T001", "created": False, "deleted": False}
        react(self.git, self.board, "push", push)
        self.board.set_status.assert_called_with("I1", "In Progress")
        self.git.pulls = [{"draft": False}]
        react(self.git, self.board, "push", push)
        self.board.set_status.assert_called_with("I1", "Code Review")
        for action, draft, merged, status in [
            ("opened", True, False, "In Progress"),
            ("ready_for_review", False, False, "Code Review"),
            ("closed", False, False, "In Progress"),
            ("reopened", False, False, "Code Review"),
            ("closed", False, True, "Ready for Testing"),
        ]:
            self.pr.update(draft=draft, merged=merged)
            react(
                self.git,
                self.board,
                "pull_request_target",
                {"action": action, "pull_request": self.pr},
            )
            self.board.set_status.assert_called_with("I1", status)
        self.assertEqual(len(self.git.comments), 1)
        self.assertIn("Refs #1", self.git.comments[0]["body"])
        self.assertEqual(self.git.data[0]["state"], "open")
        for action, status in [("closed", "Done"), ("reopened", "In Progress")]:
            self.git.data[0]["state"] = "closed" if action == "closed" else "open"
            react(
                self.git,
                self.board,
                "issues",
                {"action": action, "issue": self.git.data[0]},
            )
            self.board.set_status.assert_called_with("I1", status)

    def test_repository_only_pr_references_are_idempotent(self):
        sync(self.git, None, self.tasks)
        event = {"action": "opened", "pull_request": self.pr}
        for _ in range(2):
            react(self.git, None, "pull_request", event)
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )
        self.pr["head"]["repo"]["full_name"] = "fork/tools"
        self.git.comments.clear()
        react(self.git, None, "pull_request", event)
        self.assertFalse(self.git.comments)

    def test_repository_only_status_events_do_not_contact_github(self):
        client = Mock()
        for event, data in [
            ("push", {"ref": "refs/heads/task/001-T001"}),
            ("issues", {"action": "closed", "issue": {}}),
            ("pull_request", {"action": "closed", "pull_request": self.pr}),
        ]:
            react(client, None, event, data)
        self.assertFalse(client.mock_calls)

    def test_ignore_forks_new_refs_and_unrelated_events(self):
        self.pr["head"]["repo"]["full_name"] = "fork/tools"
        react(
            self.git,
            self.board,
            "pull_request",
            {"action": "opened", "pull_request": self.pr},
        )
        react(
            self.git,
            self.board,
            "push",
            {"created": True, "ref": "refs/heads/task/001-T001"},
        )
        react(
            self.git,
            self.board,
            "issues",
            {"action": "closed", "issue": {"body": "ordinary"}},
        )
        self.assertFalse(self.git.writes)
        self.board.set_status.assert_not_called()

    def test_unrelated_reports_cannot_claim_or_block_tasks(self):
        marker = "<!-- tools-spec-task:001:T001 -->"
        for body in (marker, marker * 2, None):
            self.git.add_issue("outsider", title="[001 T001] Find", body=body)
        self.git.add_issue(
            "demo", title="Other repo", body=marker.replace("tools", "old")
        )
        sync(self.git, self.board, self.tasks)
        self.assertEqual(len(self.git.data), 7)
        self.assertFalse(any(method == "PATCH" for method, _ in self.git.writes))
        self.assertEqual(self.git.blocks, [105])
        self.board.ensure_item.assert_any_call("I5", "Backlog")
        react(
            self.git,
            self.board,
            "pull_request",
            {"action": "opened", "pull_request": self.pr},
        )
        self.assertIn("Refs #5", self.git.comments[0]["body"])
        self.board.set_status.assert_called_once_with("I5", "Code Review")

    def test_close_ignores_unrelated_reports_even_when_owner_closes_them(self):
        marker = "<!-- tools-spec-task:001:T001 -->"
        for login, body in [
            ("outsider", marker),
            ("outsider", marker * 2),
            ("demo", marker.replace("tools", "old")),
        ]:
            issue = self.git.add_issue(login, title="Report", body=body)
            issue["state"] = "closed"
            event = {"action": "closed", "issue": issue, "sender": {"login": "demo"}}
            react(self.git, self.board, "issues", event)
        self.assertFalse(self.board.mock_calls)
        self.assertFalse(self.git.writes)

    def test_stale_close_cannot_follow_a_marker_to_another_issue(self):
        marker = "<!-- tools-spec-task:001:T001 -->"
        issue = self.git.add_issue("demo", title="Original", body=marker)
        issue["state"] = "closed"
        event = {"action": "closed", "issue": issue.copy()}
        issue["body"] = "Moved"
        self.git.add_issue("demo", title="Replacement", body=marker)
        react(self.git, self.board, "issues", event)
        self.assertFalse(self.board.mock_calls)
        self.assertFalse(self.git.writes)

    def test_migrate_imported_issue_keeps_snapshot_and_marker(self):
        issue = self.git.add_issue(
            "DeMo",
            title="[001 T001] Find",
            body="Original snapshot\n\n<!-- tools-spec-task:001:T001 -->",
            labels=[{"name": "priority"}],
        )
        sync(self.git, self.board, self.tasks)
        self.assertEqual(len(self.git.data), 3)
        self.board.ensure_item.assert_any_call("I1", "Backlog")
        self.assertIn("Original snapshot", issue["body"])
        self.assertEqual(issue["labels"], ["priority", "speckit"])
        self.assertIn("task/001-T001", issue["body"])
        self.git.writes.clear()
        sync(self.git, self.board, self.tasks)
        self.assertFalse(self.git.writes)

    @patch("spec_kit_github_flow.client.subprocess.run")
    def test_late_history_errors_block_sync_and_unrelated_pr_updates(self, run):
        client = Client(self.git.repo)
        self.git.add_issue("demo", body="<!-- tools-spec-task:001:T001 -->")
        marker = "<!-- tools-spec-task:999:T001 -->"
        self.git.add_issue("demo", body=marker, labels=[])
        first = json.dumps(self.git.data)
        old = self.git.add_issue("github-actions[bot]", body=marker, labels=[])
        old["state"] = "closed"
        damaged = dict(old, title="[999 T001] Legacy", body="lost marker")
        event = {"action": "opened", "pull_request": self.pr}
        run.return_value.returncode = 0
        for last, error, message in (
            (json.dumps([old]), ValueError, "Duplicate issues for 999:T001"),
            (json.dumps([damaged]), ValueError, "Missing repository task marker"),
            ("[null]", RuntimeError, "paginated"),
        ):
            run.return_value.stdout = first + "\n" + last + "\n"
            with self.subTest(last=last):
                run.reset_mock()
                with self.assertRaisesRegex(error, message):
                    sync(client, self.board, self.tasks)
                with self.assertRaisesRegex(error, message):
                    react(client, self.board, "pull_request", event)
                self.assertEqual(run.call_count, 2)
                self.assertFalse(self.board.mock_calls)

    def test_duplicate_remote_identity_rejected(self):
        marker = "<!-- tools-spec-task:001:T002 -->"
        issue = self.git.add_issue("demo", title="Imported", body=marker)
        issue["state"] = "closed"
        self.git.add_issue("github-actions[bot]", title="Generated", body=marker)
        with self.assertRaises(ValueError):
            sync(self.git, self.board, self.tasks)
        with self.assertRaises(ValueError):
            react(self.git, self.board, "issues", {"action": "closed", "issue": issue})
        self.assertFalse(self.git.writes)
        self.assertFalse(self.board.mock_calls)

    def test_multiple_markers_on_trusted_issue_stop_sync_before_writes(self):
        marker = "<!-- tools-spec-task:001:T002 -->"
        self.git.add_issue("demo", title="Imported", body=marker * 2)
        with self.assertRaises(ValueError):
            sync(self.git, self.board, self.tasks)
        self.assertFalse(self.git.writes)
        self.assertFalse(self.board.mock_calls)

    def test_catalog_requires_spec_and_rejects_symlinks(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "001-demo"
            folder.mkdir()
            (folder / "tasks.md").write_text("- [ ] T001 Test")
            with self.assertRaises(ValueError):
                catalog(root)
            (folder / "spec.md").write_text("# Demo")
            self.assertEqual(catalog(root)[0].key, "001:T001")
            (root / "002-link").symlink_to(folder)
            with self.assertRaises(ValueError):
                catalog(root)


def pull(number=20, state="open", draft=False, merged_at=None, **head):
    return {
        "number": number,
        "state": state,
        "draft": draft,
        "merged_at": merged_at,
        "base": {"ref": "main"},
        "head": {
            "ref": head.get("ref", "task/001-T001"),
            "repo": {"full_name": head.get("repo", "demo/tools")},
        },
    }


class Reconcile(unittest.TestCase):
    """Status comes from GitHub's current state each time sync runs."""

    def setUp(self):
        self.git, self.board = Fake(), fake_board()
        self.tasks = parse("001-search", "- [ ] T001 Find")
        self.enterContext(patch("builtins.print"))
        sync(self.git, self.board, self.tasks)
        self.ref = "task/001-T001"

    def status(self):
        sync(self.git, self.board, self.tasks)
        return self.board.cards["I1"]

    def test_every_evidence_row_moves_the_card_forward(self):
        self.assertEqual(self.board.cards, {"I1": "Backlog"})
        self.git.ahead[self.ref] = 2
        self.assertEqual(self.status(), "In Progress")
        self.git.pulls = [pull(draft=True)]
        self.assertEqual(self.status(), "In Progress")
        self.git.pulls = [pull()]
        self.assertEqual(self.status(), "Code Review")
        self.git.pulls = [pull(state="closed", merged_at="2026-12-20T10:00:00Z")]
        self.assertEqual(self.status(), "Ready for Testing")
        self.git.data[0]["state"] = "closed"
        self.assertEqual(self.status(), "Done")
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )

    def test_reopen_after_merge_or_close_moves_back_until_new_work_lands(self):
        merged = pull(state="closed", merged_at="2026-12-20T10:00:00Z")
        self.git.pulls = [merged]
        self.assertEqual(self.status(), "Ready for Testing")
        self.git.events[1] = [
            {"event": "closed", "created_at": "2026-12-20T11:00:00Z"},
            {"event": "reopened", "created_at": "2026-12-20T12:00:00Z"},
        ]
        self.assertEqual(self.status(), "In Progress")
        self.git.pulls = [merged, pull(21)]
        self.assertEqual(self.status(), "Code Review")
        self.git.pulls = [merged, pull(21, "closed", merged_at="2026-12-20T13:00:00Z")]
        self.assertEqual(self.status(), "Ready for Testing")
        self.git.pulls = []
        self.board.cards["I1"] = "Done"
        self.assertEqual(self.status(), "In Progress")

    def test_manual_progress_is_kept(self):
        self.board.cards["I1"] = "Ready for Testing"
        self.git.pulls = [pull()]
        self.assertEqual(self.status(), "Ready for Testing")
        self.board.cards["I1"] = "Code Review"
        self.git.pulls = [pull(draft=True)]
        self.assertEqual(self.status(), "Code Review")
        self.git.pulls = [pull(state="closed")]
        self.assertEqual(self.status(), "Code Review")
        self.assertFalse(self.board.set_status.call_args_list)

    def test_forks_and_other_branches_are_ignored(self):
        self.git.pulls = [
            pull(repo="fork/tools"),
            pull(22, ref="task/001-T0010"),
            dict(pull(23), base={"ref": "release"}),
        ]
        self.git.pulls[1]["head"]["ref"] = self.ref
        self.git.pulls[1]["head"]["repo"]["full_name"] = "fork/tools"
        self.assertEqual(self.status(), "Backlog")
        self.assertFalse(self.git.comments)
        self.assertEqual(self.git.compares[-1], self.ref)

    def test_closed_cards_become_done_only_when_already_loaded(self):
        self.board.cards["I1"] = "Ready for Testing"
        self.git.data[0]["state"] = "closed"
        self.git.pull_reads.clear()
        self.assertEqual(self.status(), "Done")
        del self.board.cards["I1"]
        sync(self.git, self.board, self.tasks)
        self.assertNotIn("I1", self.board.cards)
        self.assertFalse(self.git.pull_reads or self.git.compares[1:])

    def test_reads_are_bounded_per_open_task(self):
        tasks = parse(
            "001-search", "\n".join(f"- [ ] T{i:03} Work" for i in range(1, 6))
        )
        sync(self.git, self.board, tasks)
        for reads in (self.git.pull_reads, self.git.compares, self.git.event_reads):
            reads.clear()
        self.git.pulls = [
            pull(30, ref="task/001-T002"),
            pull(31, "closed", ref="task/001-T003", merged_at="2026-12-20T10:00:00Z"),
        ]
        sync(self.git, self.board, tasks)
        self.assertEqual(len(self.git.pull_reads), 5)
        self.assertEqual(
            self.git.compares, ["task/001-T001", "task/001-T004", "task/001-T005"]
        )
        self.assertEqual(self.git.event_reads, [3])
        for issue in self.git.data:
            issue["state"] = "closed"
        for reads in (self.git.pull_reads, self.git.compares, self.git.event_reads):
            reads.clear()
        sync(self.git, self.board, tasks)
        self.assertFalse(
            self.git.pull_reads or self.git.compares or self.git.event_reads
        )

    def test_repository_only_sync_adds_references_without_status_reads(self):
        self.git.pulls = [pull(), pull(21, "closed", merged_at="2026-12-20T10:00:00Z")]
        for _ in range(2):
            sync(self.git, None, self.tasks)
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )
        self.assertEqual(self.git.compares, [self.ref])
        self.assertFalse(self.git.event_reads)
