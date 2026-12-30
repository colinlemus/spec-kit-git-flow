import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import catalog
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.state import derive, derive_merged

PRINT = print
TASKS = (
    "- [ ] T001 Open\n"
    "- [x] T002 Shipped\n"
    "- [ ] T003 Next (depends on T001)\n"
    "- [ ] T004 Later (depends on T002)\n"
)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def clone(base, origin, name):
    path = base / name
    git(base, "clone", "--quiet", str(origin), str(path))
    git(path, "config", "user.name", "t")
    git(path, "config", "user.email", "t@example.com")
    return path


class Repository(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.origin = self.base / "origin.git"
        git(self.base, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        git(self.origin, "config", "core.hooksPath", str(self.origin / "hooks"))
        self.root = clone(self.base, self.origin, "work")
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Demo")
        (self.root / ".specify").mkdir()
        self.main = self.publish(TASKS)
        self.output = self.enterContext(patch("builtins.print"))
        self.enterContext(
            patch("git_flow.Client", side_effect=AssertionError("GitHub client"))
        )

    def publish(self, tasks):
        (self.feature / "tasks.md").write_text(tasks)
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "publish")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        self.main = git(self.root, "rev-parse", "HEAD")
        return self.main

    def commit(self, parents, subject):
        args = [arg for parent in parents for arg in ("-p", parent)]
        tree = f"{parents[0]}^{{tree}}"
        return git(self.root, "commit-tree", tree, *args, "-m", subject)

    def work(self, name, count=1, start=None):
        tip = start or self.main
        for n in range(count):
            tip = self.commit([tip], f"{name} work {n}")
        git(self.root, "push", "--quiet", "origin", f"{tip}:refs/heads/{name}")
        return tip

    def advance(self, sha):
        git(self.root, "push", "--quiet", "origin", f"{sha}:refs/heads/main")
        git(self.root, "reset", "--quiet", "--hard", sha)
        self.main = sha

    def merge(self, tip, subject="Merge work"):
        self.advance(self.commit([self.main, tip], subject))

    def delete(self, name):
        git(self.root, "push", "--quiet", "origin", f":refs/heads/{name}")

    def remote_note(self, sha, text="review"):
        git(
            self.root,
            "fetch",
            "-q",
            "--no-write-fetch-head",
            "origin",
            "+refs/notes/*:refs/notes/*",
        )
        git(self.root, "notes", "--ref=git-flow", "add", "-f", "-m", text, sha)
        git(self.root, "push", "--quiet", "origin", "refs/notes/git-flow")
        git(self.root, "update-ref", "-d", "refs/notes/git-flow")

    def statuses(self):
        repo = Git(self.root)
        with repo.snapshot() as (specs, _, sha):
            rows = derive(repo, catalog(specs), sha)
        return {row.key: row.status for row in rows}

    def status_of(self, key="001:T001"):
        return self.statuses()[key]

    def remote_branches(self):
        rows = git(self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/")
        return set(rows.split())

    def remote_notes(self):
        return git(self.origin, "for-each-ref", "--format=%(objectname)", "refs/notes/")

    def pushes(self):
        run = self.enterContext(
            patch("spec_kit_git_flow.git.subprocess.run", wraps=subprocess.run)
        )
        return lambda: [c.args[0] for c in run.call_args_list if c.args[0][1] == "push"]

    def printed(self):
        return [" ".join(map(str, c.args)) for c in self.output.call_args_list]

    def stdout(self, command, *args, **kwargs):
        stdout = io.StringIO()
        with patch("builtins.print", PRINT), redirect_stdout(stdout):
            command(self.root, *args, **kwargs)
        return stdout.getvalue()

    def remote_note_text(self, sha):
        return git(self.origin, "notes", "--ref=git-flow", "show", sha)

    def checked_work(self, name, tasks):
        (self.feature / "tasks.md").write_text(tasks)
        git(self.root, "commit", "--quiet", "-am", f"{name} implement")
        tip = git(self.root, "rev-parse", "HEAD")
        git(self.root, "push", "--quiet", "origin", f"{tip}:refs/heads/{name}")
        git(self.root, "reset", "--quiet", "--hard", self.main)
        return tip


class StatusTableTests(Repository):
    def test_missing_branch_and_branch_at_main_are_backlog(self):
        self.assertEqual(self.status_of(), "Backlog")
        self.work("task/001-T001", count=0)
        self.assertEqual(self.status_of(), "Backlog")

    def test_checked_task_is_done_even_with_an_open_branch(self):
        self.work("task/001-T002")
        self.assertEqual(self.status_of("001:T002"), "Done")

    def test_commits_not_on_main_are_in_progress(self):
        self.work("task/001-T001", count=2)
        self.assertEqual(self.status_of(), "In Progress")

    def test_review_note_on_the_tip_is_code_review(self):
        tip = self.work("task/001-T001")
        self.remote_note(tip)
        self.assertEqual(self.status_of(), "Code Review")

    def test_review_then_new_commit_is_in_progress(self):
        tip = self.work("task/001-T001")
        self.remote_note(tip)
        self.work("task/001-T001", start=tip)
        self.assertEqual(self.status_of(), "In Progress")

    def test_review_note_on_main_or_another_line_is_ignored(self):
        self.work("task/001-T001", count=0)
        self.remote_note(self.main)
        self.assertEqual(self.status_of(), "Backlog")
        tip = self.work("task/001-T003")
        self.remote_note(tip, "reviewed\nnot review")
        self.assertEqual(self.status_of("001:T003"), "In Progress")

    def test_merge_commit_is_ready_for_testing(self):
        tip = self.work("task/001-T001")
        self.merge(tip)
        self.assertEqual(self.status_of(), "Ready for Testing")

    def test_merged_and_deleted_branch_is_ready_and_not_recreated(self):
        tip = self.work("task/001-T001")
        self.merge(tip, "Merge pull request #7 from owner/task/001-T001")
        self.delete("task/001-T001")
        self.assertEqual(self.status_of(), "Ready for Testing")
        flow.sync(self.root)
        self.assertEqual(
            self.remote_branches(),
            {"refs/heads/main", "refs/heads/task/001-T003", "refs/heads/task/001-T004"},
        )

    def test_host_merge_subjects_name_the_branch(self):
        for subject in (
            "Merge pull request #7 from owner/task/001-T001",
            "Merge branch 'task/001-T001' into 'main'",
            "Merged in task/001-T001 (pull request #1)",
        ):
            with self.subTest(subject=subject):
                tip = self.work("task/001-T001")
                self.merge(tip, subject)
                self.delete("task/001-T001")
                self.assertEqual(self.status_of(), "Ready for Testing")

    def test_similar_branch_names_do_not_match(self):
        for subject in (
            "Merge branch 'task/001-T0010'",
            "Merge branch 'task/001-T001-old'",
            "Merge branch 'xtask/001-T001'",
        ):
            with self.subTest(subject=subject):
                tip = self.work("task/001-T009")
                self.merge(tip, subject)
                self.assertEqual(self.status_of(), "Backlog")

    def test_subject_on_a_non_merge_commit_is_not_evidence(self):
        self.advance(self.commit([self.main], "Merge branch 'task/001-T001'"))
        self.assertEqual(self.status_of(), "Backlog")

    def test_fast_forward_merge_is_backlog(self):
        tip = self.work("task/001-T001")
        self.advance(tip)
        self.assertEqual(self.status_of(), "Backlog")

    def test_squash_merge_is_in_progress_until_checked(self):
        self.work("task/001-T001")
        self.advance(self.commit([self.main], "Squash task/001-T001"))
        self.assertEqual(self.status_of(), "In Progress")
        self.publish(TASKS.replace("[ ] T001", "[x] T001"))
        self.assertEqual(self.status_of(), "Done")

    def test_new_commits_after_merge_reopen_the_task(self):
        tip = self.work("task/001-T001")
        self.merge(tip, "Merge branch 'task/001-T001'")
        self.work("task/001-T001", start=tip)
        self.assertEqual(self.status_of(), "In Progress")

    def test_single_key_checks_only_its_tip_but_keeps_catalog_blockers(self):
        self.publish(TASKS + "- [ ] T005 Verify (depends on T001 and T002)\n")
        self.merge(self.work("task/001-T001"), "Merge branch 'task/001-T001'")
        self.work("task/001-T004")
        tip = self.work("task/001-T005")
        self.merge(tip, "Merge branch 'task/001-T005'")
        repo = Git(self.root)
        with repo.snapshot() as (specs, _, sha):
            with patch.object(repo, "ahead", wraps=repo.ahead) as ahead:
                rows, merged = derive_merged(repo, catalog(specs), sha, key="001:T005")
        self.assertEqual({call.args[1] for call in ahead.call_args_list}, {tip})
        (row,) = rows
        self.assertEqual(row.key, "001:T005")
        self.assertEqual(row.stage, "ready")
        self.assertEqual(row.blocked_by, ("001:T001",))
        self.assertEqual(merged, [("001:T005", "task/001-T005", tip)])

    def test_blocked_by_lists_dependencies_that_are_not_done(self):
        repo = Git(self.root)
        with repo.snapshot() as (specs, _, sha):
            rows = {row.key: row for row in derive(repo, catalog(specs), sha)}
        self.assertEqual(rows["001:T003"].blocked_by, ("001:T001",))
        self.assertEqual(rows["001:T004"].blocked_by, ())
        self.assertEqual(rows["001:T003"].branch, "task/001-T003")
        self.assertEqual(rows["001:T003"].title, "[001 T003] Next")


class StatusCommandTests(Repository):
    def test_prints_open_tasks_with_blockers_and_a_summary(self):
        self.work("task/001-T001")
        flow.status(self.root)
        lines = self.printed()
        self.assertIn("001:T001  In Progress        task/001-T001", lines)
        self.assertIn(
            "001:T003  Backlog            task/001-T003  blocked by 001:T001", lines
        )
        self.assertFalse(any(line.startswith("001:T002") for line in lines))
        self.assertEqual(
            lines[-1],
            "2 Backlog, 1 In Progress, 0 Code Review, 0 Ready for Testing, 1 Done",
        )

    def test_json_lists_every_task(self):
        stdout = io.StringIO()
        with patch("builtins.print", PRINT), redirect_stdout(stdout):
            flow.status(self.root, as_json=True)
        rows = json.loads(stdout.getvalue())
        self.assertEqual([row["key"] for row in rows], [f"001:T00{n}" for n in "1234"])
        self.assertEqual(
            rows[2],
            {
                "key": "001:T003",
                "title": "[001 T003] Next",
                "status": "Backlog",
                "stage": "backlog",
                "branch": "task/001-T003",
                "blocked_by": ["001:T001"],
                "checked_on_branch": False,
            },
        )
        self.assertEqual(rows[1]["status"], "Done")
        self.assertEqual(rows[1]["stage"], "done")

    def configure(self, statuses):
        path = self.root / ".specify/git-flow.json"
        path.write_text(json.dumps({"statuses": statuses}))

    def test_output_without_statuses_is_unchanged(self):
        self.work("task/001-T001")
        rows = (
            "001:T001  In Progress        task/001-T001\n"
            "001:T003  Backlog            task/001-T003  blocked by 001:T001\n"
            "001:T004  Backlog            task/001-T004\n"
            "2 Backlog, 1 In Progress, 0 Code Review, 0 Ready for Testing, 1 Done\n"
        )
        sha = self.main[:12]
        self.assertEqual(
            self.stdout(flow.status), f"Status of origin/main at {sha}\n" + rows
        )
        self.assertEqual(
            self.stdout(flow.sync),
            f"Syncing origin/main at {sha}\n"
            "001:T003 → task/001-T003\n"
            "001:T004 → task/001-T004\n"
            f"2 task branches created at {sha}\n"
            + rows
            + "0 merged task branches deleted\n",
        )

    def test_configured_names_from_main_are_printed_and_merged(self):
        self.configure(
            {"backlog": "Todo", "progress": "Doing", "review": "Doing", "ready": "QA"}
        )
        self.publish(TASKS)
        self.configure({"backlog": "Draft", "review": "Review"})
        self.work("task/001-T001")
        self.remote_note(self.work("task/001-T003"))
        self.work("task/001-T004", count=0)
        expected = [
            "001:T001  Doing  task/001-T001",
            "001:T003  Doing  task/001-T003  blocked by 001:T001",
            "001:T004  Todo   task/001-T004",
            "1 Todo, 2 Doing, 0 QA, 1 Done",
        ]
        self.assertEqual(self.stdout(flow.status).splitlines()[1:], expected)
        self.assertEqual(
            self.stdout(flow.sync).splitlines()[-5:],
            expected + ["0 merged task branches deleted"],
        )
        rows = json.loads(self.stdout(flow.status, as_json=True))
        self.assertEqual(
            [(row["stage"], row["status"]) for row in rows],
            [("progress", "Doing"), ("done", "Done"), ("review", "Doing")]
            + [("backlog", "Todo")],
        )

    def test_renamed_ready_stage_is_still_not_recreated(self):
        self.configure({"ready": "QA", "done": "Shipped"})
        self.publish(TASKS)
        tip = self.work("task/001-T001")
        self.merge(tip, "Merge pull request #7 from owner/task/001-T001")
        self.delete("task/001-T001")
        flow.sync(self.root)
        self.assertEqual(
            self.remote_branches(),
            {"refs/heads/main", "refs/heads/task/001-T003", "refs/heads/task/001-T004"},
        )
        self.assertEqual(
            self.printed()[-2:],
            [
                "2 Backlog, 0 In Progress, 0 Code Review, 1 QA, 1 Shipped",
                "0 merged task branches deleted",
            ],
        )
        self.assertIn("001:T001  QA           task/001-T001", self.printed())

    def test_status_only_writes_private_refs(self):
        tip = self.work("task/001-T001")
        self.remote_note(tip)
        (self.root / "untracked.txt").write_text("keep")
        (self.feature / "tasks.md").write_text("- [ ] T009 Draft\n")

        def state():
            return (
                [
                    line
                    for line in git(self.root, "for-each-ref").splitlines()
                    if "refs/git-flow/" not in line
                ],
                git(self.root, "rev-parse", "HEAD"),
                git(self.root, "status", "--porcelain"),
                (self.feature / "tasks.md").read_text(),
            )

        before = state()
        remote = git(self.origin, "for-each-ref")
        pushes = self.pushes()
        flow.status(self.root)
        self.assertEqual(state(), before)
        self.assertEqual(git(self.origin, "for-each-ref"), remote)
        self.assertEqual(pushes(), [])
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())

    def test_sync_prints_status_after_creating_branches(self):
        flow.sync(self.root)
        lines = self.printed()
        created = lines.index("3 task branches created at " + self.main[:12])
        self.assertEqual(
            lines[created + 1], "001:T001  Backlog            task/001-T001"
        )
        self.assertTrue(lines[-2].endswith("1 Done"))
        self.assertEqual(lines[-1], "0 merged task branches deleted")

    def test_task_checked_on_its_branch_is_warned_and_keeps_its_stage(self):
        self.checked_work("task/001-T001", TASKS.replace("[ ] T001", "[X] T001"))
        self.remote_note(
            self.checked_work("task/001-T003", TASKS.replace("[ ] T003", "[x] T003"))
        )
        self.checked_work("task/001-T004", TASKS + "- [ ] T005 Added\n")
        warning = (
            "warning: {} is checked on {}; uncheck it there before merging"
        ).format
        expected = [
            warning("001:T001", "task/001-T001"),
            warning("001:T003", "task/001-T003"),
        ]
        lines = self.stdout(flow.status).splitlines()
        self.assertEqual([line for line in lines if "warning" in line], expected)
        self.assertIn("001:T001  In Progress        task/001-T001", lines)
        self.assertIn(
            "001:T003  Code Review        task/001-T003  blocked by 001:T001", lines
        )
        sync = self.stdout(flow.sync).splitlines()
        self.assertEqual([line for line in sync if "warning" in line], expected)
        rows = json.loads(self.stdout(flow.status, as_json=True))
        self.assertEqual(
            [row["checked_on_branch"] for row in rows], [True, False, True, False]
        )

    def test_merged_missing_or_malformed_tasks_on_a_branch_are_not_warned(self):
        tip = self.checked_work("task/001-T001", TASKS.replace("[ ] T001", "[X] T001"))
        self.merge(tip, "Merge branch 'task/001-T001'")
        self.checked_work("task/001-T003", "- [x] T003\n")
        (self.feature / "tasks.md").unlink()
        git(self.root, "commit", "--quiet", "-am", "drop tasks")
        git(self.root, "push", "--quiet", "origin", "HEAD:refs/heads/task/001-T004")
        git(self.root, "reset", "--quiet", "--hard", self.main)
        output = self.stdout(flow.status)
        self.assertNotIn("warning", output)
        self.assertIn("001:T003  In Progress", output)
        self.assertIn("001:T004  In Progress", output)

    def test_cli_parses_status_and_review(self):
        for argv, call in (
            (["status"], ("status", (self.root,), {"as_json": False})),
            (["status", "--json"], ("status", (self.root,), {"as_json": True})),
            (["review", "001:T001"], ("review", (self.root, "001:T001"), {"implemented": False})),
            (["review", "001:T001", "--implemented"], ("review", (self.root, "001:T001"), {"implemented": True})),
        ):
            with (
                self.subTest(argv=argv),
                patch("git_flow.Path.cwd", return_value=self.root),
                patch("sys.argv", ["git_flow.py", *argv]),
                patch(f"git_flow.{call[0]}") as command,
            ):
                flow.main()
                command.assert_called_once_with(*call[1], **call[2])


class ReviewTests(Repository):
    def note(self, sha):
        return git(self.origin, "notes", "--ref=git-flow", "show", sha)

    def test_rejects_invalid_keys_and_tasks_without_work(self):
        self.work("task/001-T003", count=0)
        self.work("task/001-T002")
        pushes = self.pushes()
        for key, message in (
            ("T001", "task key"),
            ("001-T001", "task key"),
            ("--force", "task key"),
            ("001:T009", "not a task"),
            ("001:T002", "checked"),
            ("001:T001", "does not exist"),
            ("001:T003", "no commits"),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                flow.review(self.root, key)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote_notes(), "")

    def test_done_task_message_says_done_is_final(self):
        self.work("task/001-T002")
        with self.assertRaises(ValueError) as caught:
            flow.review(self.root, "001:T002")
        message = str(caught.exception)
        self.assertIn("001:T002 is checked on main", message)
        self.assertIn("Done is final", message)
        self.assertIn("uncheck its box on main through review", message)
        self.assertNotIn("push new commits", message)

    def test_records_review_once_and_rerun_is_a_no_op(self):
        tip = self.work("task/001-T001")
        pushes = self.pushes()
        flow.review(self.root, "001:T001")
        self.assertEqual(len(pushes()), 1)
        command = pushes()[0]
        self.assertIn("--force-with-lease=refs/notes/git-flow:", command)
        self.assertFalse({"--force", "-f", "--mirror", "--delete"} & set(command))
        self.assertFalse(any(arg.startswith("+") for arg in command))
        self.assertEqual(self.note(tip), "review")
        self.assertEqual(self.status_of(), "Code Review")
        self.assertIn(f"001:T001 → Code Review at {tip[:12]}", self.printed())
        flow.review(self.root, "001:T001")
        self.assertEqual(len(pushes()), 1)
        self.assertIn(f"001:T001 is already in review at {tip[:12]}", self.printed())
        self.assertEqual(git(self.root, "for-each-ref", "refs/notes/"), "")

    def test_reports_the_configured_review_name_from_main(self):
        path = self.root / ".specify/git-flow.json"
        path.write_text('{"statuses": {"review": "In Review"}}')
        self.publish(TASKS)
        path.write_text('{"statuses": {"review": "Draft"}}')
        tip = self.work("task/001-T001")
        flow.review(self.root, "001:T001")
        self.assertIn(f"001:T001 → In Review at {tip[:12]}", self.printed())

    def test_keeps_existing_notes(self):
        tip = self.work("task/001-T001")
        other = self.work("task/001-T003")
        self.remote_note(tip, "ci: ok")
        self.remote_note(other, "keep")
        flow.review(self.root, "001:T001")
        self.assertEqual(self.note(tip), "ci: ok\n\nreview")
        self.assertEqual(self.note(other), "keep")

    def test_concurrent_notes_update_is_rejected_without_retry(self):
        tip = self.work("task/001-T001")
        other = clone(self.base, self.origin, "other")
        fetch = Git.fetch

        def race(repo):
            sha = fetch(repo)
            git(other, "notes", "--ref=git-flow", "add", "-m", "theirs", self.main)
            git(other, "push", "--quiet", "origin", "refs/notes/git-flow")
            return sha

        pushes = self.pushes()
        with (
            patch.object(Git, "fetch", race),
            self.assertRaisesRegex(ValueError, "notes push was rejected; rerun review"),
        ):
            flow.review(self.root, "001:T001")
        self.assertEqual(len(pushes()), 1)
        self.assertEqual(
            self.remote_notes(), git(other, "rev-parse", "refs/notes/git-flow")
        )
        self.assertEqual(git(self.root, "for-each-ref", "refs/notes/"), "")
        self.assertEqual(
            git(self.root, "for-each-ref", "refs/git-flow/origin/notes/"), ""
        )
        self.assertEqual(self.status_of(), "In Progress")
        self.assertNotEqual(self.note(self.main), "")
        with self.assertRaises(subprocess.CalledProcessError):
            self.note(tip)


class CreationRecordTests(Repository):
    BRANCHES = ("task/001-T001", "task/001-T003", "task/001-T004")

    def newer_main(self):
        base = self.main
        self.advance(self.commit([base], "Their work"))
        return base, self.main

    def pull_merge(self, base, created):
        local = self.commit([base], "Local work")
        self.advance(self.commit([local, created], "Merge branch 'main' of origin"))

    def open_statuses(self):
        return [self.statuses()[key] for key in ("001:T001", "001:T003", "001:T004")]

    def test_pull_merged_main_keeps_recorded_branches_in_backlog(self):
        base, created = self.newer_main()
        flow.sync(self.root)
        self.pull_merge(base, created)
        self.assertEqual(self.open_statuses(), ["Backlog"] * 3)

    def test_fast_forward_of_a_branch_that_merged_main_keeps_backlog(self):
        base, created = self.newer_main()
        flow.sync(self.root)
        feature = self.commit([base], "Feature")
        self.advance(self.commit([feature, created], "Merge branch 'main'"))
        self.assertEqual(self.open_statuses(), ["Backlog"] * 3)

    def test_branches_without_a_record_keep_todays_rules(self):
        base, created = self.newer_main()
        for name in self.BRANCHES:
            self.work(name, count=0)
        self.pull_merge(base, created)
        self.assertEqual(self.open_statuses(), ["Ready for Testing"] * 3)

    def test_only_exact_lines_for_the_branch_count(self):
        base, created = self.newer_main()
        for name in self.BRANCHES:
            self.work(name, count=0)
        self.remote_note(
            created,
            "created task/001-T001 now\ncreated: task/001-T004\n"
            "review\ncreated task/001-T003",
        )
        self.pull_merge(base, created)
        self.assertEqual(
            self.open_statuses(), ["Ready for Testing", "Backlog", "Ready for Testing"]
        )

    def test_recorded_branch_with_merged_work_is_ready(self):
        base, created = self.newer_main()
        flow.sync(self.root)
        self.pull_merge(base, created)
        tip = self.work("task/001-T001", start=created)
        self.merge(tip, "Merge branch 'task/001-T001'")
        self.assertEqual(
            self.open_statuses(), ["Ready for Testing", "Backlog", "Backlog"]
        )

    def test_sync_appends_creation_lines_and_pushes_only_the_note(self):
        self.remote_note(self.main, "ci: ok")
        before = git(self.origin, "rev-parse", "refs/notes/git-flow")
        pushes = self.pushes()
        flow.sync(self.root)
        self.assertEqual(
            self.remote_note_text(self.main),
            "ci: ok\n\n" + "\n".join(f"created {name}" for name in self.BRANCHES),
        )
        commands = pushes()
        self.assertEqual(len(commands), 4)
        note = commands[0]
        self.assertTrue(note[-1].endswith(":refs/notes/git-flow"))
        self.assertIn(f"--force-with-lease=refs/notes/git-flow:{before}", note)
        self.assertIn("--no-follow-tags", note)
        for command in commands:
            self.assertFalse({"--force", "-f", "--mirror", "--delete"} & set(command))
            self.assertFalse(any(arg.startswith("+") for arg in command))
        self.assertEqual(
            git(self.origin, "for-each-ref", "--format=%(refname)").split(),
            ["refs/heads/main"]
            + [f"refs/heads/{name}" for name in self.BRANCHES]
            + ["refs/notes/git-flow"],
        )
        self.assertEqual(git(self.root, "for-each-ref", "refs/notes/"), "")
        flow.sync(self.root)
        self.assertEqual(len(pushes()), 4)

    def test_recreated_branch_is_not_recorded_twice(self):
        flow.sync(self.root)
        note = self.remote_notes()
        self.delete("task/001-T003")
        pushes = self.pushes()
        flow.sync(self.root)
        self.assertEqual(len(pushes()), 1)
        self.assertEqual(self.remote_notes(), note)
        self.publish(TASKS + "- [ ] T005 New\n")
        flow.sync(self.root)
        self.assertEqual(self.remote_note_text(self.main), "created task/001-T005")

    def test_concurrent_notes_update_is_rejected_and_creates_nothing(self):
        other = clone(self.base, self.origin, "other")
        fetch = Git.fetch

        def race(repo):
            sha = fetch(repo)
            git(other, "notes", "--ref=git-flow", "add", "-m", "review", self.main)
            git(other, "push", "--quiet", "origin", "refs/notes/git-flow")
            return sha

        pushes = self.pushes()
        with (
            patch.object(Git, "fetch", race),
            self.assertRaisesRegex(ValueError, "notes push was rejected; rerun sync"),
        ):
            flow.sync(self.root)
        self.assertEqual(len(pushes()), 1)
        self.assertEqual(self.remote_branches(), {"refs/heads/main"})
        self.assertEqual(
            self.remote_notes(), git(other, "rev-parse", "refs/notes/git-flow")
        )
        self.assertEqual(git(self.root, "for-each-ref", "refs/notes/"), "")

    def test_missing_identity_is_refused_before_any_push(self):
        git(self.root, "config", "--unset", "user.name")
        git(self.root, "config", "--unset", "user.email")
        git(self.root, "config", "user.useConfigOnly", "true")
        pushes = self.pushes()
        isolated = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        with (
            patch.dict(os.environ, isolated),
            self.assertRaisesRegex(ValueError, "user.name and user.email"),
        ):
            flow.sync(self.root)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote_branches(), {"refs/heads/main"})


class MergedBranchTests(Repository):
    """Sync deletes a task branch once its work is on main and the stage holds."""

    def streams(self, command, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("builtins.print", PRINT),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            command(self.root, *args)
        return stdout.getvalue(), stderr.getvalue()

    def private(self, name):
        return git(self.root, "for-each-ref", f"refs/git-flow/origin/heads/{name}")

    def deletes(self, commands):
        return [c for c in commands if c[-1].startswith(":refs/heads/")]

    def test_done_branch_whose_work_is_on_main_is_deleted(self):
        tip = self.work("task/001-T002")
        self.merge(tip)
        pushes = self.pushes()
        out, err = self.streams(flow.sync)
        self.assertNotIn("refs/heads/task/001-T002", self.remote_branches())
        self.assertIn("001:T002 → task/001-T002 deleted (merged)\n", out)
        self.assertIn("1 merged task branches deleted\n", out)
        self.assertEqual(err, "")
        self.assertEqual(self.private("task/001-T002"), "")
        self.assertEqual(self.status_of("001:T002"), "Done")
        (command,) = self.deletes(pushes())
        ref = "refs/heads/task/001-T002"
        self.assertEqual(command[-2:], ["origin", f":{ref}"])
        self.assertIn(f"--force-with-lease={ref}:{tip}", command)
        self.assertIn("--no-follow-tags", command)
        self.assertIn("--no-recurse-submodules", command)
        self.assertFalse({"--force", "-f", "--mirror", "--delete"} & set(command))
        self.assertFalse(any(arg.startswith("+") for arg in command))

    def test_done_branch_at_a_main_commit_is_deleted(self):
        self.work("task/001-T002", count=0)
        flow.sync(self.root)
        self.assertNotIn("refs/heads/task/001-T002", self.remote_branches())

    def test_ready_branch_named_by_its_merge_is_deleted_and_stays_ready(self):
        for subject in (
            "Merge branch 'task/001-T001'",
            "Merge branch 'task/001-T001' into 'main'",
            "Merge pull request #7 from owner/task/001-T001",
        ):
            with self.subTest(subject=subject):
                self.merge(self.work("task/001-T001"), subject)
                self.assertEqual(self.status_of(), "Ready for Testing")
                out, _ = self.streams(flow.sync)
                self.assertIn("001:T001 → task/001-T001 deleted (merged)\n", out)
                self.assertNotIn("refs/heads/task/001-T001", self.remote_branches())
                self.assertEqual(self.private("task/001-T001"), "")
                self.assertEqual(self.status_of(), "Ready for Testing")

    def test_branches_with_work_not_on_main_are_kept(self):
        self.work("task/001-T001")
        self.work("task/001-T002")
        tip = self.work("task/001-T003")
        self.merge(tip, "Merge branch 'task/001-T003'")
        reopened = self.work("task/001-T003", start=tip)
        flow.sync(self.root)
        branches = self.remote_branches()
        for name in ("task/001-T001", "task/001-T002", "task/001-T003"):
            self.assertIn(f"refs/heads/{name}", branches)
        self.assertEqual(git(self.origin, "rev-parse", "task/001-T003"), reopened)
        self.assertEqual(self.status_of("001:T003"), "In Progress")
        self.assertIn("0 merged task branches deleted", self.printed())

    def test_squash_merged_branch_is_kept_until_checked(self):
        self.work("task/001-T001")
        self.advance(self.commit([self.main], "Squash task/001-T001"))
        flow.sync(self.root)
        self.assertIn("refs/heads/task/001-T001", self.remote_branches())
        self.assertEqual(self.status_of(), "In Progress")

    def test_backlog_branches_are_kept(self):
        self.work("task/001-T001", count=0)
        flow.sync(self.root)
        self.advance(self.commit([self.main], "Unrelated"))
        flow.sync(self.root)
        self.assertEqual(
            self.remote_branches(),
            {"refs/heads/main"} | {f"refs/heads/task/001-T00{n}" for n in "134"},
        )
        self.assertEqual(self.open_statuses(), ["Backlog"] * 3)
        self.assertNotIn("deleted (merged)", "\n".join(self.printed()))

    def open_statuses(self):
        return [self.statuses()[key] for key in ("001:T001", "001:T003", "001:T004")]

    def test_ready_branch_whose_merge_does_not_name_it_is_kept(self):
        self.merge(self.work("task/001-T001"), "Release the search feature")
        flow.sync(self.root)
        self.assertIn("refs/heads/task/001-T001", self.remote_branches())
        self.assertEqual(self.status_of(), "Ready for Testing")
        self.assertIn("0 merged task branches deleted", self.printed())

    def test_deleted_branches_are_never_recreated(self):
        self.merge(self.work("task/001-T001"), "Merge branch 'task/001-T001'")
        self.merge(self.work("task/001-T002"))
        flow.sync(self.root)
        expected = {"refs/heads/main"} | {f"refs/heads/task/001-T00{n}" for n in "34"}
        self.assertEqual(self.remote_branches(), expected)
        pushes = self.pushes()
        out, _ = self.streams(flow.sync)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote_branches(), expected)
        self.assertIn("0 task branches created", out)
        self.assertIn("0 merged task branches deleted", out)
        self.assertEqual(self.status_of(), "Ready for Testing")
        self.assertEqual(self.status_of("001:T002"), "Done")

    def test_sync_deletes_after_status_and_before_the_host(self):
        self.merge(self.work("task/001-T001"), "Merge branch 'task/001-T001'")
        seen = []

        def host(*args, **kwargs):
            seen.append(self.remote_branches())
            self.assertEqual(kwargs["stages"]["001:T001"], "ready")

        with (
            patch("git_flow.github_project", return_value=3),
            patch("git_flow.github_client"),
            patch("git_flow.Board"),
            patch("git_flow.issues", return_value={}),
            patch("git_flow.flow_sync", side_effect=host),
        ):
            out, _ = self.streams(flow.sync)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("refs/heads/task/001-T001", seen[0])
        lines = out.splitlines()
        created = lines.index(f"2 task branches created at {self.main[:12]}")
        deleted = lines.index("001:T001 → task/001-T001 deleted (merged)")
        summary = lines.index(
            "2 Backlog, 0 In Progress, 0 Code Review, 1 Ready for Testing, 1 Done"
        )
        self.assertLess(created, summary)
        self.assertLess(summary, deleted)
        self.assertEqual(lines[-1], "1 merged task branches deleted")

    def test_branch_pushed_after_the_fetch_is_kept_with_a_warning(self):
        tip = self.work("task/001-T001")
        self.merge(tip, "Merge branch 'task/001-T001'")
        self.merge(self.work("task/001-T002"))
        other = clone(self.base, self.origin, "other")
        fetch = Git.fetch

        def race(repo):
            sha = fetch(repo)
            git(other, "fetch", "--quiet", "origin", "task/001-T001")
            git(other, "checkout", "--quiet", "FETCH_HEAD")
            git(other, "commit", "--quiet", "--allow-empty", "-m", "more")
            git(other, "push", "--quiet", "origin", "HEAD:refs/heads/task/001-T001")
            return sha

        pushes = self.pushes()
        with patch.object(Git, "fetch", race):
            out, err = self.streams(flow.sync)
        newer = git(other, "rev-parse", "HEAD")
        self.assertEqual(git(self.origin, "rev-parse", "task/001-T001"), newer)
        self.assertNotIn("refs/heads/task/001-T002", self.remote_branches())
        self.assertEqual(len(self.deletes(pushes())), 2)
        self.assertEqual(
            err,
            "warning: could not delete task/001-T001; it changed on origin or "
            "was refused. The next sync tries again.\n",
        )
        self.assertNotIn("task/001-T001 deleted", out)
        self.assertIn("001:T002 → task/001-T002 deleted (merged)", out)
        self.assertTrue(out.endswith("1 merged task branches deleted\n"))
        self.assertNotEqual(self.private("task/001-T001"), "")
        self.assertEqual(self.status_of(), "In Progress")
        flow.sync(self.root)
        self.assertEqual(git(self.origin, "rev-parse", "task/001-T001"), newer)

    def test_refused_delete_prints_no_remote_url_or_git_errors(self):
        secret = self.base / "user-secret-token.git"
        os.symlink(self.origin, secret)
        git(self.root, "remote", "set-url", "origin", str(secret))
        hook = self.origin / "hooks/pre-receive"
        hook.write_text(
            "#!/bin/sh\n"
            "while read old new ref; do\n"
            '  case "$new" in 0000000000000000000000000000000000000000)\n'
            "    echo hook-noise >&2; exit 1;;\n"
            "  esac\n"
            "done\n"
        )
        hook.chmod(0o755)
        self.merge(self.work("task/001-T001"), "Merge branch 'task/001-T001'")
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("builtins.print", PRINT),
            patch("git_flow.Path.cwd", return_value=self.root),
            patch("sys.argv", ["git_flow.py", "sync"]),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            flow.main()
        output = stdout.getvalue() + stderr.getvalue()
        self.assertIn("warning: could not delete task/001-T001", stderr.getvalue())
        self.assertIn("0 merged task branches deleted", stdout.getvalue())
        self.assertIn("refs/heads/task/001-T001", self.remote_branches())
        for text in ("secret", "hook-noise", str(self.base), "remote:"):
            self.assertNotIn(text, output)

    def test_only_remote_task_branches_and_their_private_copies_go(self):
        tip = self.work("task/001-T001")
        self.merge(tip, "Merge branch 'task/001-T001'")
        git(self.root, "branch", "task/001-T001", tip)
        git(self.root, "push", "--quiet", "origin", f"{tip}:refs/heads/feature")
        self.remote_note(tip, "ci: ok")
        flow.sync(self.root)
        self.assertNotIn("refs/heads/task/001-T001", self.remote_branches())
        self.assertIn("refs/heads/feature", self.remote_branches())
        self.assertEqual(git(self.root, "rev-parse", "refs/heads/task/001-T001"), tip)
        self.assertEqual(self.remote_note_text(tip), "ci: ok")

    def test_status_deletes_nothing(self):
        self.merge(self.work("task/001-T001"), "Merge branch 'task/001-T001'")
        self.merge(self.work("task/001-T002"))
        remote = git(self.origin, "for-each-ref")
        pushes = self.pushes()
        flow.status(self.root)
        flow.status(self.root, as_json=True)
        self.assertEqual(pushes(), [])
        self.assertEqual(git(self.origin, "for-each-ref"), remote)
        self.assertNotEqual(self.private("task/001-T001"), "")


class GuidanceTests(unittest.TestCase):
    def test_guidance_says_done_is_final_and_names_the_review_command(self):
        text = " ".join(flow.GUIDANCE.split())
        self.assertIn(
            "Done is final: to reopen a Done task, uncheck its box on main "
            "through review",
            text,
        )
        self.assertIn(
            "Merge with a merge commit for Ready for Testing; sync then deletes "
            "the merged task branch, and pushing new commits to it again reopens "
            "the task.",
            text,
        )
        self.assertNotIn("new commits on the task branch reopen", text)
        self.assertNotIn("To reopen, push new commits", text)
        self.assertIn("`/speckit.git-flow.review KEY`", text)
        self.assertIn(
            "`python3 -B .specify/extensions/git-flow/git_flow.py review KEY`", text
        )
        self.assertNotIn("`git_flow.py", text)
        self.assertIn("Do not check task boxes on task branches", text)
        self.assertIn("/speckit-implement", text)

    def test_guidance_covers_github_prs_gitlab_mrs_and_closing_done_issues(self):
        text = " ".join(flow.GUIDANCE.split())
        self.assertIn(
            "open a non-draft GitHub PR or GitLab MR with Refs #number when that "
            "host is configured",
            text,
        )
        self.assertIn("sync then closes the task's issue on a configured host", text)
        self.assertIn("and reopen its issue on a host", text)
        self.assertNotIn("when the GitHub host is configured", text)

    def test_setup_upgrades_the_1_1_guidance_in_place(self):
        old = flow.RELEASED_GUIDANCE[2]
        self.assertIn("To reopen, push new commits to the task branch.", old)
        self.upgrade(old)

    def test_setup_upgrades_the_1_2_guidance_in_place(self):
        old = flow.RELEASED_GUIDANCE[3]
        text = " ".join(old.split())
        self.assertIn(
            "open a non-draft PR with Refs #number when the GitHub host is configured",
            text,
        )
        self.assertIn(
            "Done is final: to reopen a Done task, uncheck its box on main "
            "through review. Run sync",
            text,
        )
        self.upgrade(old)

    def test_setup_upgrades_the_1_3_guidance_in_place(self):
        old = flow.RELEASED_GUIDANCE[4]
        text = " ".join(old.split())
        self.assertIn(
            "Merge with a merge commit for Ready for Testing; new commits on the "
            "task branch reopen a merged task.",
            text,
        )
        self.assertIn("open a non-draft GitHub PR or GitLab MR", text)
        self.upgrade(old)

    def test_setup_upgrades_the_1_4_guidance_in_place(self):
        old = flow.GUIDANCE_14
        self.assertNotIn("auto_review", old)
        self.assertIn("auto_review", flow.GUIDANCE)
        self.upgrade(old)

    def test_setup_upgrades_the_1_5_guidance_without_leaving_duplicate_hooks(self):
        old = flow.GUIDANCE_15
        self.assertIn("sync KEY", flow.GUIDANCE)
        self.assertEqual(flow.GUIDANCE.count("after_implement"), 1)
        self.upgrade(old)

    def test_setup_replaces_the_1_6_guidance_with_the_batch_steps(self):
        old = flow.GUIDANCE_16
        self.assertNotIn("batch", old)
        self.assertEqual(old, flow.RELEASED_GUIDANCE[5])
        text = " ".join(flow.GUIDANCE.split())
        self.assertIn("run `batch KEY KEY`", text)
        self.assertIn("Merge the batch branch with a merge commit", text)
        self.assertIn("then `sync KEY KEY`", text)
        self.upgrade(old)

    def upgrade(self, old):
        self.assertTrue(old.startswith("## Spec Kit Git Flow\n"))
        self.assertNotEqual(old, flow.GUIDANCE)
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        agents = root / "AGENTS.md"
        rules = root / ".specify/memory/constitution.md"
        rules.parent.mkdir(parents=True)
        agents.write_text("# Rules\n\n" + old + "\nLocal note.\n")
        rules.write_text(old)
        with patch("builtins.print") as output:
            flow.setup(root)
        self.assertEqual(
            agents.read_text(), "# Rules\n\n" + flow.GUIDANCE + "\nLocal note.\n"
        )
        self.assertEqual(rules.read_text(), flow.GUIDANCE)
        self.assertNotIn("customized", str(output.call_args_list))


if __name__ == "__main__":
    unittest.main()
