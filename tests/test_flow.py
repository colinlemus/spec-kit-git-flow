import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urljoin

from spec_kit_git_flow.catalog import END, catalog
from spec_kit_git_flow.github import issues
from spec_kit_git_flow.github.client import Client, NotFound
from spec_kit_git_flow.github.issues import sync
from spec_kit_git_flow.stages import DEFAULTS
from spec_kit_git_flow.tasks import parse


class Fake:
    repo = "demo/tools"
    owner = "demo"
    name = "tools"

    def __init__(self):
        self.data = []
        self.blocks = []
        self.comments = []
        self.pulls = []
        self.events = {}
        self.pull_reads = []
        self.pull_bases = []
        self.event_reads = []
        self.compares = []
        self.writes = []
        self.renames = {}
        self.lookups = []

    def same_repository(self, name):
        self.lookups.append(name)
        return self.renames.get(name, False)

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
        if "blocked_by" in path:
            return [{"id": i} for i in self.blocks]
        if "comments" in path:
            return self.comments
        if path.startswith("/pulls?"):
            query = parse_qs(path.partition("?")[2])
            ref = query["head"][0].partition(":")[2]
            self.pull_reads.append(ref)
            self.pull_bases.append(query["base"][0])
            return [p for p in self.pulls if p.get("head", {}).get("ref", ref) == ref]
        if path.endswith("/events?per_page=100"):
            number = int(path.split("/")[2])
            self.event_reads.append(number)
            return self.events.get(number, [])
        raise AssertionError(path)

    def rest(self, method, path, data=None):
        if method == "GET":
            if path.startswith("/compare/"):
                self.compares.append(path)
                raise NotFound("GitHub API GET failed (HTTP 404)")
            raise AssertionError(path)
        self.writes.append((method, path))
        if path == "/issues":
            return self.add_issue(self.owner, **data)
        if "blocked_by" in path:
            self.blocks.append(data["issue_id"])
        elif "comments" in path:
            self.comments.append(data)
        elif method == "PATCH":
            issue = self.data[int(path.split("/")[-1]) - 1]
            issue.update(data)
            return issue
        else:
            raise AssertionError(path)


NAMES = tuple(DEFAULTS.values())


def fake_board(names=NAMES, **cards):
    """A board double that keeps card statuses like the real Board."""
    board = Mock()
    board.cards = dict(cards)
    board.status.side_effect = board.cards.get
    board.ensure_item.side_effect = board.cards.setdefault
    board.set_status.side_effect = board.cards.__setitem__
    board.held.side_effect = lambda node: (
        board.cards.get(node)
        not in (
            None,
            "",
            *names,
        )
    )
    return board


def board_writes(board):
    return [c for c in board.mock_calls if c[0] not in ("status", "held")]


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
        self.assertNotIn("/git/refs", str(self.git.writes))
        self.assertIn("001-search/tasks.md#L2", self.git.data[1]["body"])
        self.assertIn("task/001-T002", self.git.data[1]["body"])
        self.assertEqual(self.git.blocks, [101])
        self.board.ensure_item.assert_any_call("I1", "Backlog")
        self.git.writes.clear()
        sync(self.git, self.board, self.tasks)
        self.assertFalse(self.git.writes)

    def test_new_tasks_load_board_once_before_creating_issues_or_branches(self):
        self.board.load_remaining.side_effect = RuntimeError("board unavailable")
        with self.assertRaisesRegex(RuntimeError, "board unavailable"):
            sync(self.git, self.board, self.tasks)
        self.assertEqual(self.board.mock_calls, [call.load_remaining()])
        self.assertFalse(self.git.writes)

    def test_unfinished_body_link_run_is_one_candidate(self):
        run = "[a](" * 4000
        matches = list(issues.BODY_LINK.finditer(run))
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
        with patch("spec_kit_git_flow.tracker.urljoin", wraps=urljoin) as join:
            sync(self.git, None, tasks)
        self.assertEqual(
            join.call_args_list, [call(folder, "doc.md"), call(folder, "a(b")]
        )
        self.assertIn(
            f"\n\n{literal}[doc]({folder}doc.md) [nested]({folder}a(b)c) [tail](open\n{END}",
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
        with patch("spec_kit_git_flow.tracker.render") as render:
            sync(self.git, self.board, tasks)
        render.assert_not_called()
        self.assertFalse(self.git.writes)
        self.assertFalse(board_writes(self.board))

    def test_checked_catalog_still_rejects_duplicate_issues(self):
        for login in ("demo", "DEMO"):
            self.git.add_issue(login, body="<!-- tools-spec-task:001:T003 -->")
        with self.assertRaisesRegex(ValueError, "Duplicate issues"):
            sync(self.git, self.board, parse("001-search", "- [x] T003 Done"))
        self.assertFalse(self.git.writes)

    def test_rerun_repairs_missing_blockers(self):
        sync(self.git, self.board, self.tasks)
        self.git.writes.clear()
        self.git.blocks.clear()
        sync(self.git, self.board, self.tasks)
        self.assertEqual(
            self.git.writes, [("POST", "/issues/2/dependencies/blocked_by")]
        )
        self.assertEqual(self.git.blocks, [101])

    def test_branches_are_left_to_git(self):
        self.git.pages = Mock(wraps=self.git.pages)
        self.git.rest = Mock(wraps=self.git.rest)
        sync(self.git, self.board, self.tasks)
        paths = [c.args[0] for c in self.git.pages.call_args_list]
        paths += [c.args[1] for c in self.git.rest.call_args_list]
        self.assertFalse([p for p in paths if "/branches" in p or "/git/" in p])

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

    def test_checked_task_closes_its_open_issue_and_card_once(self):
        sync(self.git, self.board, self.tasks)
        self.board.cards["I1"] = "Ready for Testing"
        done = parse(
            "001-search",
            "- [x] T001 Find\n- [ ] T002 Display (depends on T001)\n- [x] T003 Done",
        )
        done += parse("002-index", "- [ ] T001 Index")
        self.git.writes.clear()
        with patch("builtins.print"):
            sync(self.git, self.board, done)
        self.assertEqual(
            self.git.writes, [("POST", "/issues/1/comments"), ("PATCH", "/issues/1")]
        )
        self.assertEqual(
            self.git.comments, [{"body": "Done on main · Spec Kit task 001:T001"}]
        )
        self.assertEqual(self.git.data[0]["state"], "closed")
        self.assertEqual(self.git.data[0]["state_reason"], "completed")
        self.assertEqual(self.board.cards["I1"], "Done")
        self.git.writes.clear()
        self.board.reset_mock()
        sync(self.git, self.board, done)
        self.assertFalse(self.git.writes)
        self.assertNotIn(call.set_status("I1", "Done"), self.board.mock_calls)

    def test_close_after_a_lost_patch_does_not_repeat_the_comment(self):
        sync(self.git, None, self.tasks)
        note = {"body": "Done on main · Spec Kit task 001:T001"}
        self.git.comments.append(note)
        self.git.writes.clear()
        done = parse(
            "001-search", "- [x] T001 Find\n- [ ] T002 Display (depends on T001)"
        )
        sync(self.git, None, done + self.tasks[3:])
        self.assertEqual(self.git.writes, [("PATCH", "/issues/1")])
        self.assertEqual(self.git.comments, [note])

    def test_checked_tasks_with_closed_issues_are_not_touched(self):
        sync(self.git, self.board, self.tasks)
        for issue in self.git.data:
            issue["state"] = "closed"
        done = parse(
            "001-search",
            "- [x] T001 Find\n- [x] T002 Display (depends on T001)\n- [x] T003 Done",
        )
        self.git.writes.clear()
        self.board.reset_mock()
        sync(self.git, self.board, done + parse("002-index", "- [x] T001 Index"))
        self.assertFalse(self.git.writes)
        self.assertFalse(self.board.load_remaining.called)

    def test_closed_is_not_reopened(self):
        sync(self.git, self.board, self.tasks)
        self.git.data[0]["state"] = "closed"
        self.git.writes.clear()
        sync(self.git, self.board, self.tasks)
        self.assertNotIn("/issues/1", str(self.git.writes))
        self.assertEqual(self.git.data[0]["state"], "closed")

    def test_unrelated_reports_cannot_claim_or_block_tasks(self):
        marker = "<!-- tools-spec-task:001:T001 -->"
        for body in (marker, marker * 2, None):
            self.git.add_issue("outsider", title="[001 T001] Find", body=body)
        self.git.add_issue(
            "demo", title="Other repo", body=marker.replace("tools", "old")
        )
        sync(self.git, self.board, self.tasks)
        self.assertEqual(len(self.git.data), 7)
        self.assertEqual(self.git.lookups, ["old"])
        self.assertFalse(any(method == "PATCH" for method, _ in self.git.writes))
        self.assertEqual(self.git.blocks, [105])
        self.board.ensure_item.assert_any_call("I5", "Backlog")
        self.git.pulls = [dict(self.pr, state="open", merged_at=None)]
        with patch("builtins.print"):
            sync(self.git, self.board, self.tasks)
        self.assertIn("Refs #5", self.git.comments[0]["body"])
        self.board.set_status.assert_called_once_with("I5", "Code Review")

    def test_only_owner_issues_are_tasks(self):
        marker = "<!-- tools-spec-task:001:T001 -->"
        bot = self.git.add_issue(
            "github-actions[bot]", title="[001 T001] Find", body=marker
        )
        bot["state"] = "closed"
        sync(self.git, None, self.tasks)
        self.assertEqual(len(self.git.data), 4)
        self.assertEqual(bot["body"], marker)
        self.assertEqual(self.git.data[1]["user"], {"login": "demo"})
        self.assertNotIn(("PATCH", "/issues/1"), self.git.writes)

    def test_label_differing_only_in_case_is_not_patched_again(self):
        sync(self.git, None, self.tasks)
        for issue in self.git.data:
            issue["labels"] = [{"name": "SpecKit"}]
        self.git.writes.clear()
        sync(self.git, None, self.tasks)
        self.assertFalse(self.git.writes)

    def test_configured_main_is_used_for_links(self):
        tasks = parse("001-search", "- [ ] T001 See [doc](doc.md)")
        sync(self.git, None, tasks, main="trunk")
        body = self.git.data[0]["body"]
        folder = "https://github.com/demo/tools/blob/trunk/specs/001-search/"
        self.assertIn(f"[001-search]({folder}spec.md)", body)
        self.assertIn(f"({folder}doc.md)", body)
        self.assertNotIn("/blob/main/", body)
        self.assertEqual(self.git.pull_bases, ["trunk"])
        self.assertIn(
            "/blob/release/1/specs/", issues.render("demo/tools", tasks[0], "release/1")
        )

    def test_former_repository_name_keeps_task_and_rewrites_only_its_marker(self):
        self.git.renames["old-tools"] = True
        sync(self.git, None, self.tasks)
        issue = self.git.data[0]
        current = issue["body"]
        issue["body"] = current.replace("<!-- tools-", "<!-- old-tools-")
        self.git.writes.clear()
        sync(self.git, None, self.tasks)
        self.assertEqual(self.git.writes, [("PATCH", "/issues/1")])
        self.assertEqual(issue["body"], current)
        self.assertEqual(self.git.lookups, ["old-tools"])
        self.git.writes.clear()
        sync(self.git, None, self.tasks)
        self.assertFalse(self.git.writes)
        self.assertEqual(self.git.lookups, ["old-tools"])

    def test_former_name_import_matches_a_current_name_import(self):
        bodies = []
        for name in ("tools", "old-tools"):
            git = Fake()
            git.renames["old-tools"] = True
            git.add_issue(
                "demo",
                title="[001 T001] Find",
                body=f"Snapshot\n\n<!-- {name}-spec-task:001:T001 -->",
            )
            closed = git.add_issue(
                "demo", body=f"<!-- {name}-spec-task:002:T001 -->", labels=[]
            )
            closed["state"] = "closed"
            with patch("builtins.print"):
                sync(git, None, self.tasks)
            self.assertEqual(len(git.data), 3)
            self.assertEqual(
                [w for w in git.writes if w[0] == "PATCH"], [("PATCH", "/issues/1")]
            )
            self.assertIn(f"<!-- {name}-spec-task:002:T001 -->", closed["body"])
            bodies.append(git.data[0]["body"])
        self.assertEqual(bodies[0], bodies[1])

    def test_foreign_repository_marker_is_not_a_task(self):
        marker = "<!-- elsewhere-spec-task:001:T001 -->"
        self.git.add_issue("demo", title="Moved here", body=marker)
        sync(self.git, None, self.tasks)
        self.assertEqual(len(self.git.data), 4)
        self.assertEqual(self.git.data[0]["body"], marker)
        self.assertEqual(self.git.lookups, ["elsewhere"])
        self.git.add_issue("demo", title="[001 T002] Display", body=marker)
        self.git.writes.clear()
        with self.assertRaisesRegex(ValueError, "Missing repository task marker"):
            sync(self.git, self.board, self.tasks)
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

    @patch("spec_kit_git_flow.github.client.subprocess.run")
    def test_late_history_errors_block_sync_and_unrelated_pr_updates(self, run):
        client = Client(self.git.repo)
        self.git.add_issue("demo", body="<!-- tools-spec-task:001:T001 -->")
        marker = "<!-- tools-spec-task:999:T001 -->"
        self.git.add_issue("demo", body=marker, labels=[])
        first = json.dumps(self.git.data)
        old = self.git.add_issue("demo", body=marker, labels=[])
        old["state"] = "closed"
        damaged = dict(old, title="[999 T001] Legacy", body="lost marker")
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
                self.assertEqual(run.call_count, 1)
                self.assertFalse(self.board.mock_calls)

    def test_duplicate_remote_identity_rejected(self):
        marker = "<!-- tools-spec-task:001:T002 -->"
        issue = self.git.add_issue("demo", title="Imported", body=marker)
        issue["state"] = "closed"
        self.git.add_issue("demo", title="Generated", body=marker)
        with self.assertRaises(ValueError):
            sync(self.git, self.board, self.tasks)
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


def pull(number=20, state="open", draft=False, merged_at=None, base="main", **head):
    return {
        "number": number,
        "state": state,
        "draft": draft,
        "merged_at": merged_at,
        "base": {"ref": base},
        "head": {
            "ref": head.get("ref", "task/001-T001"),
            "repo": {"full_name": head.get("repo", "demo/tools")},
        },
    }


class Reconcile(unittest.TestCase):
    """Cards follow Git's stage; an open ready PR adds Code Review."""

    def setUp(self):
        self.git, self.board = Fake(), fake_board()
        self.tasks = parse("001-search", "- [ ] T001 Find")
        self.enterContext(patch("builtins.print"))
        self.stages = {}
        sync(self.git, self.board, self.tasks)
        self.ref = "task/001-T001"

    def status(self, stage=None, **options):
        if stage is not None:
            self.stages["001:T001"] = stage
        sync(self.git, self.board, self.tasks, stages=self.stages, **options)
        return self.board.cards["I1"]

    def test_git_stages_and_ready_pulls_move_the_card_forward(self):
        self.assertEqual(self.board.cards, {"I1": "Backlog"})
        self.assertEqual(self.status("progress"), "In Progress")
        self.git.pulls = [pull(draft=True)]
        self.assertEqual(self.status(), "In Progress")
        self.git.pulls = [pull()]
        self.assertEqual(self.status(), "Code Review")
        self.git.pulls = []
        self.assertEqual(self.status("review"), "Code Review")
        self.git.pulls = [pull(state="closed", merged_at="2026-12-20T10:00:00Z")]
        self.assertEqual(self.status("ready"), "Ready for Testing")
        self.git.data[0]["state"] = "closed"
        self.assertEqual(self.status(), "Done")
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )
        self.assertFalse(self.git.compares or self.git.event_reads)

    def test_a_merged_pull_is_not_ready_until_git_says_so(self):
        self.git.pulls = [pull(state="closed", merged_at="2026-12-20T10:00:00Z")]
        self.assertEqual(self.status("progress"), "In Progress")

    def test_deleted_merged_branches_never_stop_later_tasks(self):
        tasks = parse(
            "001-search", "- [ ] T001 Merged\n- [ ] T002 Working\n- [ ] T003 New"
        )
        stages = {"001:T001": "ready", "001:T002": "progress", "001:T003": "backlog"}
        sync(self.git, self.board, tasks, stages=stages)
        self.assertEqual(
            self.board.cards,
            {"I1": "Ready for Testing", "I2": "In Progress", "I3": "Backlog"},
        )
        self.assertFalse(self.git.compares)

    def test_new_commits_after_merge_move_the_card_back(self):
        self.assertEqual(self.status("ready"), "Ready for Testing")
        self.assertEqual(self.status("progress"), "In Progress")
        self.assertEqual(self.status("ready"), "Ready for Testing")
        self.git.pulls = [pull(21)]
        self.assertEqual(self.status("progress"), "Code Review")
        self.board.cards["I1"] = "Done"
        self.assertEqual(self.status("ready"), "Ready for Testing")

    def test_cards_parked_outside_the_mapping_stay_until_closed(self):
        self.board.cards["I1"] = "Blocked"
        self.git.pulls = [pull()]
        self.assertEqual(self.status("review"), "Blocked")
        self.assertEqual(self.status("ready"), "Blocked")
        self.git.data[0]["state"] = "closed"
        self.assertEqual(self.status(), "Done")

    def test_manual_progress_below_git_is_kept(self):
        self.board.cards["I1"] = "Code Review"
        self.assertEqual(self.status("progress"), "Code Review")
        self.board.cards["I1"] = "Ready for Testing"
        self.assertEqual(self.status("backlog"), "Ready for Testing")
        self.git.pulls = [pull(state="closed")]
        self.board.cards["I1"] = "Code Review"
        self.assertEqual(self.status("backlog"), "Code Review")
        self.assertFalse(self.board.set_status.call_args_list)

    def test_forks_other_branches_and_other_bases_are_ignored(self):
        self.git.pulls = [
            pull(repo="fork/tools"),
            pull(22, ref="task/001-T0010"),
            pull(23, base="release"),
        ]
        self.git.pulls[1]["head"]["ref"] = self.ref
        self.git.pulls[1]["head"]["repo"]["full_name"] = "fork/tools"
        self.assertEqual(self.status(), "Backlog")
        self.assertFalse(self.git.comments)

    def test_pulls_are_read_against_the_configured_main(self):
        self.git.pulls = [pull(), pull(21, base="trunk")]
        self.git.pull_bases.clear()
        self.assertEqual(self.status(main="trunk"), "Code Review")
        self.assertEqual(self.git.pull_bases, ["trunk"])
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )
        self.git.comments.clear()
        self.git.pulls = [pull(base="trunk")]
        self.board.cards["I1"] = "Backlog"
        self.assertEqual(self.status(), "Backlog")
        self.assertFalse(self.git.comments)

    def test_closed_cards_become_done_only_when_already_loaded(self):
        self.board.cards["I1"] = "Ready for Testing"
        self.git.data[0]["state"] = "closed"
        self.git.pull_reads.clear()
        self.assertEqual(self.status(), "Done")
        del self.board.cards["I1"]
        sync(self.git, self.board, self.tasks)
        self.assertNotIn("I1", self.board.cards)
        self.assertFalse(self.git.pull_reads)

    def test_reads_are_bounded_per_open_task(self):
        tasks = parse(
            "001-search", "\n".join(f"- [ ] T{i:03} Work" for i in range(1, 6))
        )
        sync(self.git, self.board, tasks)
        self.git.pull_reads.clear()
        self.git.pulls = [
            pull(30, ref="task/001-T002"),
            pull(31, "closed", ref="task/001-T003", merged_at="2026-12-20T10:00:00Z"),
        ]
        stages = {"001:T003": "ready", "001:T004": "progress"}
        sync(self.git, self.board, tasks, stages=stages)
        self.assertEqual(len(self.git.pull_reads), 5)
        self.assertFalse(self.git.compares or self.git.event_reads)
        for issue in self.git.data:
            issue["state"] = "closed"
        self.git.pull_reads.clear()
        sync(self.git, self.board, tasks, stages=stages)
        self.assertFalse(self.git.pull_reads)

    def test_repository_only_sync_adds_references_without_status_reads(self):
        self.git.pulls = [pull(), pull(21, "closed", merged_at="2026-12-20T10:00:00Z")]
        for _ in range(2):
            sync(self.git, None, self.tasks, stages={"001:T001": "ready"})
        self.assertEqual(
            self.git.comments, [{"body": "Refs #1 · Spec Kit task 001:T001"}]
        )
        self.assertFalse(self.git.compares or self.git.event_reads)


class NamedReconcile(unittest.TestCase):
    """Cards move to configured names, forward by stage rank."""

    def setUp(self):
        self.statuses = {
            "backlog": "Todo",
            "progress": "Doing",
            "review": "Doing",
            "ready": "QA",
            "done": "Closed",
        }
        self.git = Fake()
        self.board = fake_board(tuple(self.statuses.values()))
        self.tasks = parse("001-search", "- [ ] T001 Find")
        self.enterContext(patch("builtins.print"))
        self.stages = {}

    def status(self, stage=None):
        if stage is not None:
            self.stages["001:T001"] = stage
        sync(
            self.git, self.board, self.tasks, statuses=self.statuses, stages=self.stages
        )
        return self.board.cards["I1"]

    def moves(self):
        return [c for c in board_writes(self.board) if c[0] == "set_status"]

    def test_cards_move_forward_through_configured_names(self):
        self.assertEqual(self.status(), "Todo")
        self.assertEqual(self.board.ensure_item.call_args, call("I1", "Todo"))
        self.assertEqual(self.status("progress"), "Doing")
        self.git.pulls = [pull()]
        self.assertEqual(self.status(), "Doing")
        self.assertEqual(len(self.moves()), 1)
        self.assertEqual(self.status("ready"), "QA")
        self.git.data[0]["state"] = "closed"
        self.assertEqual(self.status(), "Closed")
        self.assertEqual([c.args[1] for c in self.moves()], ["Doing", "QA", "Closed"])

    def test_a_shared_name_counts_as_its_highest_stage(self):
        self.status()
        self.board.cards["I1"] = "Doing"
        for stage in ("backlog", "progress"):
            self.assertEqual(self.status(stage), "Doing")
        self.board.cards["I1"] = "QA"
        self.git.pulls = [pull()]
        self.assertEqual(self.status("backlog"), "QA")
        self.assertFalse(self.moves())

    def test_reopen_moves_back_from_the_configured_done_name(self):
        self.status()
        self.board.cards["I1"] = "Closed"
        self.assertEqual(self.status("progress"), "Doing")
        self.git.data[0]["state"] = "closed"
        self.assertEqual(self.status(), "Closed")
        self.assertEqual(self.status(), "Closed")
        self.assertEqual([c.args[1] for c in self.moves()], ["Doing", "Closed"])

    def test_defaults_apply_without_a_mapping(self):
        sync(self.git, self.board, self.tasks, statuses=None)
        self.assertEqual(self.board.cards, {"I1": "Backlog"})
