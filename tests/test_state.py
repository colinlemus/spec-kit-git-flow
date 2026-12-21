import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import catalog
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.state import derive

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
            },
        )
        self.assertEqual(rows[1]["status"], "Done")
        self.assertEqual(rows[1]["stage"], "done")

    def configure(self, statuses):
        path = self.root / ".specify/git-flow.json"
        path.write_text(json.dumps({"statuses": statuses}))

    def stdout(self, command, *args, **kwargs):
        stdout = io.StringIO()
        with patch("builtins.print", PRINT), redirect_stdout(stdout):
            command(self.root, *args, **kwargs)
        return stdout.getvalue()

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
            f"2 task branches created at {sha}\n" + rows,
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
        self.assertEqual(self.stdout(flow.sync).splitlines()[-4:], expected)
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
            self.printed()[-1],
            "2 Backlog, 0 In Progress, 0 Code Review, 1 QA, 1 Shipped",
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
        self.assertTrue(lines[-1].endswith("1 Done"))

    def test_cli_parses_status_and_review(self):
        for argv, call in (
            (["status"], ("status", (self.root,), {"as_json": False})),
            (["status", "--json"], ("status", (self.root,), {"as_json": True})),
            (["review", "001:T001"], ("review", (self.root, "001:T001"), {})),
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


if __name__ == "__main__":
    unittest.main()
