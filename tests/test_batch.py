"""Build, test and publish a batch of tasks against a bare Git repository."""

import json
import os
import shlex
from contextlib import chdir
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from spec_kit_git_flow.config import PATH
from spec_kit_git_flow.git import Git
from tests.test_batch_state import (
    FOUR,
    NOTES,
    ONE,
    TASKS,
    THREE,
    TWO,
    BatchRepository,
)
from tests.test_state import git


class BatchCase(BatchRepository):
    def setUp(self):
        super().setUp()
        self.log = self.base / "runs"
        self.configure()

    def configure(self, script="true", tasks=TASKS, host=None, **settings):
        """Review a test command that logs each run before script."""
        test = ["sh", "-c", f"echo run >> {shlex.quote(str(self.log))}; {script}"]
        data = {**(host or {}), "batch": {"test": test, **settings}}
        (self.root / PATH).write_text(json.dumps(data))
        self.publish(tasks)

    def runs(self):
        return self.log.read_text().count("run") if self.log.exists() else 0

    def remote(self):
        return git(self.origin, "for-each-ref")

    def batches(self):
        return {name for name in self.heads() if name.startswith("batch/")}

    def published(self):
        (name,) = self.batches()
        commit = git(self.origin, "rev-parse", name)
        self.assertEqual(name, self.name(commit))
        return commit

    def merges(self, commit):
        """Return the subject and merged tip of each batch commit above main."""
        rows = git(
            self.origin,
            "log",
            "--first-parent",
            "--reverse",
            "--format=%s|%P",
            f"{self.main}..{commit}",
        )
        found = []
        for row in rows.splitlines():
            subject, _, parents = row.partition("|")
            _, tip = parents.split()
            found.append((subject, tip))
        return found

    def expected(self, *keys):
        tips = self.tips(*keys)
        return [(f"Merge branch '{n}' into batch", t) for n, t in tips.items()]

    def refused(self, message, *keys, runs=0):
        before = self.remote()
        with self.assertRaisesRegex(ValueError, message):
            flow.batch(self.root, *keys)
        self.assertEqual(self.remote(), before)
        self.assertEqual(self.runs(), runs)
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow/*/built"), "")


class PublishTests(BatchCase):
    def test_two_tasks_are_tested_once_and_published_for_review(self):
        self.task(ONE)
        self.task(TWO)
        flow.batch(self.root, ONE, TWO)
        commit = self.published()
        self.assertEqual(self.merges(commit), self.expected(ONE, TWO))
        self.assertEqual(git(self.origin, "merge-base", commit, "main"), self.main)
        self.assertEqual(git(self.origin, "rev-parse", "main"), self.main)
        self.assertEqual(self.runs(), 1)
        stages = self.stages()
        self.assertEqual((stages["T001"], stages["T002"]), ("Code Review",) * 2)
        record = git(self.origin, "notes", f"--ref={NOTES}", "show", commit)
        tips = self.tips(ONE, TWO)
        self.assertRegex(
            record,
            f"^task {branch(ONE)} {tips[branch(ONE)]}\n"
            f"task {branch(TWO)} {tips[branch(TWO)]}\ntested [0-9a-f]{{64}}$",
        )
        self.assertIn(
            f"git merge --no-ff origin/{self.name(commit)}", "\n".join(self.printed())
        )
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow/origin/built"), "")

    def test_printed_advice_for_a_moved_main_works_as_printed(self):
        self.task(ONE)
        name = self.name(self.published_by(ONE))
        advice = self.printed()[-1]
        self.assertEqual(
            advice,
            "If main has moved since the test, discard the batch with "
            f"batch --discard {name}, then run batch again.",
        )
        self.move_main()
        flow.discard(self.root, name)
        self.assertNotEqual(self.name(self.published_by(ONE)), name)

    def published_by(self, *keys):
        flow.batch(self.root, *keys)
        return self.published()

    def test_blockers_come_first_and_other_tasks_keep_the_given_order(self):
        for key in (ONE, TWO, THREE, FOUR):
            self.task(key)
        flow.batch(self.root, FOUR, THREE, TWO, ONE)
        self.assertEqual(
            self.merges(self.published()), self.expected(FOUR, TWO, ONE, THREE)
        )

    def test_a_contained_blocker_still_gets_its_own_merge_commit(self):
        self.task(THREE, self.task(ONE))
        flow.batch(self.root, THREE, ONE)
        self.assertEqual(self.merges(self.published()), self.expected(ONE, THREE))

        self.log.unlink()
        self.publish(TASKS + "\nreset\n")
        git(self.root, "push", "-q", "origin", "--delete", *self.heads())
        shared = self.task(THREE, self.task(ONE))
        git(self.root, "push", "-qf", "origin", f"{shared}:refs/heads/{branch(ONE)}")
        flow.batch(self.root, ONE, THREE)
        self.assertEqual(self.merges(self.published()), self.expected(ONE, THREE))

    def test_merged_batch_finishes_through_sync(self):
        self.task(ONE)
        self.task(TWO)
        flow.batch(self.root, ONE, TWO)
        self.land(self.published())
        self.assertEqual(self.streams(ONE, TWO)[1], "")
        self.assertEqual(self.heads(), set())
        self.assertEqual(self.stages()["T001"], "Ready for Testing")

    def test_pushes_only_create_or_lease_and_never_touch_main(self):
        self.task(ONE)
        pushes = self.pushes()
        flow.batch(self.root, ONE)
        targets = [command[-1].partition(":")[2] for command in pushes()]
        self.assertEqual(
            targets,
            [
                f"refs/notes/{NOTES}",
                f"refs/heads/{self.name(self.published())}",
                "refs/notes/git-flow",
            ],
        )
        for command in pushes():
            self.assertFalse({"--force", "-f", "--mirror", "--delete"} & set(command))
            self.assertTrue(any(a.startswith("--force-with-lease=") for a in command))
            self.assertFalse(command[-1].startswith("+"))

    def test_command_line_passes_every_key(self):
        argv = ["git_flow.py", "batch", ONE, TWO]
        with (
            chdir(self.root),
            patch("sys.argv", argv),
            patch.object(flow, "batch") as command,
        ):
            flow.main()
        command.assert_called_once_with(self.root, ONE, TWO, isolate=False)

    def test_a_git_only_repository_makes_no_host_call(self):
        self.task(ONE)
        with (
            patch.object(flow, "github_client", side_effect=AssertionError),
            patch.object(flow, "gitlab_host", side_effect=AssertionError),
        ):
            output = self.stdout(flow.batch, ONE)
        self.assertIn("git merge --no-ff", output)


class RefusalTests(BatchCase):
    def test_missing_settings_and_too_many_tasks(self):
        for key in (ONE, TWO, FOUR):
            self.task(key)
        self.configure(limit=2)
        self.refused("at most 2 tasks", ONE, TWO, FOUR)
        (self.root / PATH).write_text("{}")
        self.publish(TASKS)
        (self.root / PATH).write_text('{"batch": {"test": ["true"]}}')
        self.refused("No batch.test on reviewed main", ONE)

    def test_invalid_or_repeated_keys_are_refused_before_fetching(self):
        with patch.object(Git, "fetch", side_effect=AssertionError("fetch")):
            self.refused("Expected a task key", ONE, "001-T002")
            self.refused("Expected a task key", "")
            self.refused("Repeated task key 001:T001", ONE, TWO, ONE)
            self.refused("Expected a task key")

    def test_one_task_that_is_not_ready_stops_all(self):
        self.configure(tasks=TASKS.replace("[ ] T002", "[x] T002"))
        self.task(ONE)
        self.task(TWO)
        self.refused("001:T999 is not a task", ONE, "001:T999")
        self.refused("001:T002 is checked on main", ONE, TWO)
        self.refused("task/001-T004 does not exist", ONE, FOUR)
        self.work(branch(FOUR), count=0)
        self.refused("task/001-T004 has no commits", ONE, FOUR)

    def test_open_blocker_must_be_done_or_in_the_batch(self):
        self.task(ONE)
        self.task(THREE)
        self.refused("001:T003 is blocked by 001:T001", THREE)
        self.merge(self.tips(ONE)[branch(ONE)], f"Merge branch '{branch(ONE)}'")
        self.assertEqual(self.stages()["T001"], "Ready for Testing")
        self.refused("001:T003 is blocked by 001:T001", THREE)
        self.configure(tasks=TASKS.replace("[ ] T001", "[x] T001"))
        flow.batch(self.root, THREE)
        self.published()

    def test_branch_holding_another_open_task_is_refused(self):
        self.task(FOUR, self.task(TWO))
        self.refused("task/001-T004 contains task/001-T002", FOUR)
        flow.batch(self.root, FOUR, TWO)
        self.published()

    def test_box_changed_by_a_branch_is_refused_by_name(self):
        self.task(ONE)
        checked = TASKS.replace("[ ] T002", "[x] T002").replace("[ ] T004", "[x] T004")
        self.checked_work(branch(TWO), checked)
        self.refused("changes the checkbox of 001:T002, 001:T004", ONE, TWO)
        self.delete(branch(TWO))
        self.configure(tasks=TASKS.replace("[ ] T004", "[x] T004"))
        self.checked_work(branch(TWO), TASKS)
        self.refused("changes the checkbox of 001:T004", ONE, TWO)

    def test_branch_that_breaks_the_catalog_is_refused(self):
        self.checked_work(branch(ONE), TASKS + "- [ ] T005 Bad (depends on T999)\n")
        self.refused("Invalid dependencies for 001:T005", ONE)

    def test_conflict_names_the_task_and_file(self):
        self.task(ONE)
        for key, text in ((TWO, "two"), (FOUR, "four")):
            git(self.root, "checkout", "-q", "--detach", self.main)
            (self.root / "shared.txt").write_text(text)
            git(self.root, "add", ".")
            git(self.root, "commit", "-qm", text)
            git(self.root, "push", "-q", "origin", f"HEAD:refs/heads/{branch(key)}")
        git(self.root, "checkout", "-q", "main")
        self.refused(
            "task/001-T004 does not merge cleanly.*shared.txt", ONE, TWO, FOUR
        )

    def test_missing_identity_is_refused_before_testing(self):
        self.task(ONE)
        git(self.root, "config", "--unset", "user.name")
        git(self.root, "config", "--unset", "user.email")
        git(self.root, "config", "user.useConfigOnly", "true")
        self.refused("Set Git user.name and user.email", ONE)

    def test_batch_branch_at_another_commit_is_never_moved(self):
        self.task(ONE)
        flow.batch(self.root, ONE)
        name = self.name(self.published())
        git(self.root, "push", "-qf", "origin", f"{self.main}:refs/heads/{name}")
        self.refused(f"{name} already exists at another commit", ONE, runs=1)


class TestedResultTests(BatchCase):
    def test_failing_or_slow_test_publishes_nothing(self):
        self.task(ONE)
        self.configure("exit 3")
        self.refused("status 3; nothing was published", ONE, runs=1)
        self.configure("sleep 60", timeout=1)
        self.refused("1 second limit; nothing was published", ONE, runs=2)

    def test_main_or_a_tip_that_moves_during_the_test_publishes_nothing(self):
        push = f"git push -q {shlex.quote(str(self.origin))}"
        for change, message in (
            ("HEAD:refs/heads/main", "main moved"),
            (f"HEAD:refs/heads/{branch(ONE)}", "task/001-T001 moved"),
            (f":refs/heads/{branch(ONE)}", "task/001-T001 moved"),
        ):
            with self.subTest(change=change):
                self.log.unlink(missing_ok=True)
                git(self.root, "fetch", "-q", "origin")
                git(self.root, "reset", "-q", "--hard", "origin/main")
                self.configure(f"{push} {change}", tasks=TASKS + f"\n{change}\n")
                self.work(branch(ONE), start=self.main)
                self.task(TWO)
                with self.assertRaisesRegex(ValueError, f"{message}.*nothing was"):
                    flow.batch(self.root, ONE, TWO)
                self.assertEqual(self.runs(), 1)
                self.assertEqual(self.batches(), set())
                self.assertEqual(self.remote_notes(), "")
                git(self.root, "push", "-q", "origin", "--delete", *self.heads())

    def test_interrupted_publish_is_finished_without_a_second_test(self):
        for number, step in enumerate(("push_branch", "add_review")):
            with self.subTest(step=step):
                self.configure(tasks=TASKS + f"\n{step}\n")
                tip = self.work(branch(ONE), start=self.main)
                self.task(TWO)
                self.log.unlink(missing_ok=True)
                before = self.batches()
                with (
                    patch.object(Git, step, side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    flow.batch(self.root, ONE, TWO)
                self.assertEqual(len(self.batches() - before), number)
                self.assertEqual(self.stages()["T001"], "In Progress")
                flow.batch(self.root, ONE, TWO)
                self.assertEqual(self.runs(), 1)
                self.assertEqual(len(self.batches() - before), 1)
                self.assertEqual(self.remote_note_text(tip), "review")
                self.assertEqual(self.stages()["T002"], "Code Review")
                git(self.root, "push", "-q", "origin", "--delete", *self.heads())

    def test_interruption_between_two_review_notes_is_finished(self):
        first, second = self.task(ONE), self.task(TWO)
        review = Git.add_review

        def stop(repo, tip):
            if tip == second:
                raise KeyboardInterrupt
            return review(repo, tip)

        with (
            patch.object(Git, "add_review", stop),
            self.assertRaises(KeyboardInterrupt),
        ):
            flow.batch(self.root, ONE, TWO)
        self.assertEqual(self.remote_note_text(first), "review")
        self.assertEqual(self.stages()["T002"], "In Progress")
        flow.batch(self.root, ONE, TWO)
        self.assertEqual(self.stages()["T002"], "Code Review")
        self.assertEqual(self.runs(), 1)

    def test_rejected_record_publishes_nothing(self):
        self.task(ONE)
        hook = self.origin / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.refused("notes push was rejected; rerun batch", ONE, runs=1)

    def test_rejected_branch_push_is_reported_once(self):
        self.task(ONE)
        hook = self.origin / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\ngrep -q refs/heads/batch && exit 1\nexit 0\n")
        hook.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "push of batch/.*rerun batch"):
            flow.batch(self.root, ONE)
        self.assertEqual(self.batches(), set())
        self.assertEqual(self.stages()["T001"], "In Progress")

    def test_rerun_of_a_published_batch_writes_and_tests_nothing(self):
        self.task(ONE)
        flow.batch(self.root, ONE)
        before = self.remote()
        pushes = self.pushes()
        flow.batch(self.root, ONE)
        self.assertEqual(pushes(), [])
        self.assertEqual((self.remote(), self.runs()), (before, 1))

    def test_changed_command_or_names_cause_a_new_test(self):
        self.task(ONE)
        flow.batch(self.root, ONE)
        for runs, script in ((2, "true"), (3, "true;")):
            flow.discard(self.root, self.name(self.published()))
            self.configure(script, env=["EDITOR"])
            flow.batch(self.root, ONE)
            self.assertEqual(self.runs(), runs)

    def test_a_record_of_other_settings_or_tips_is_not_a_passing_result(self):
        tip = self.task(ONE)
        flow.batch(self.root, ONE)
        commit = self.published()
        record = git(self.origin, "notes", f"--ref={NOTES}", "show", commit)
        digest = record.rpartition(" ")[2]
        task = f"task {branch(ONE)} {tip}"
        for number, text in enumerate(
            (
                f"{task}\ntested {'0' * 64}",
                f"task {branch(ONE)} {self.main}\ntested {digest}",
                task,
            ),
            2,
        ):
            with self.subTest(text=text):
                self.raw_record(commit, text)
                flow.batch(self.root, ONE)
                self.assertEqual(self.runs(), number)
                again = git(self.origin, "notes", f"--ref={NOTES}", "show", commit)
                self.assertEqual(again, record)

    def test_notes_written_by_others_during_the_test_are_kept(self):
        other = self.base / "other"
        git(self.base, "clone", "-q", str(self.origin), str(other))
        note = (
            f"cd {shlex.quote(str(other))} && "
            "git -c user.name=o -c user.email=o@example.com "
            "notes --ref=git-flow add -m theirs HEAD && "
            "git push -q origin refs/notes/git-flow"
        )
        theirs = git(other, "rev-parse", "HEAD")
        self.configure(note)
        self.task(ONE)
        flow.batch(self.root, ONE)
        self.published()
        self.assertEqual(self.stages()["T001"], "Code Review")
        self.assertEqual(self.remote_note_text(theirs), "theirs")


class CheckoutTests(BatchCase):
    def test_checkout_has_the_batch_and_remote_main_but_no_remote(self):
        seen = self.base / "seen"
        self.configure(
            "{ git rev-parse HEAD origin/main; git status --porcelain; git remote; "
            "git fetch -q origin 2>/dev/null; echo fetch $?; "
            "git push -q origin HEAD:main 2>/dev/null; echo push $?; "
            f"cat task-001-T001; pwd; }} > {shlex.quote(str(seen))}"
        )
        self.task(ONE)
        flow.batch(self.root, ONE)
        *rows, where = seen.read_text().splitlines()
        self.assertEqual(
            rows, [self.published(), self.main, "fetch 128", "push 128", "line"]
        )
        self.assertNotIn(str(self.root), where)
        self.assertFalse(os.path.exists(where))

    def test_test_code_cannot_change_what_is_published(self):
        self.configure(
            "echo evil > evil && git add evil && "
            "git -c user.name=e -c user.email=e@example.com commit -qm evil && "
            "git update-ref refs/remotes/origin/main HEAD && "
            "git update-ref refs/heads/result HEAD"
        )
        self.task(ONE)
        flow.batch(self.root, ONE)
        commit = self.published()
        self.assertEqual(self.merges(commit), self.expected(ONE))
        self.assertNotIn("evil", git(self.origin, "ls-tree", "--name-only", commit))

    def test_operators_checkout_branches_and_config_are_untouched(self):
        self.task(ONE)
        hooks = self.root / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("post-checkout", "pre-merge-commit", "post-merge"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch {self.base}/hook-ran\n")
            (hooks / name).chmod(0o755)
        (self.root / "untracked.txt").write_text("keep")
        (self.feature / "tasks.md").write_text("- [ ] T009 Draft\n")
        git(self.root, "add", "specs")
        (self.feature / "spec.md").write_text("unstaged")

        def state():
            kept = ("refs/heads", "refs/tags", "refs/notes", "refs/remotes/origin/main")
            return (
                git(self.root, "for-each-ref", *kept),
                git(self.root, "symbolic-ref", "HEAD"),
                git(self.root, "reflog"),
                git(self.root, "ls-files", "--stage"),
                git(self.root, "status", "--porcelain"),
                (self.root / ".git/config").read_text(),
                git(self.root, "worktree", "list"),
            )

        before = state()
        flow.batch(self.root, ONE)
        self.published()
        self.assertEqual(state(), before)
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
        self.assertFalse((self.base / "hook-ran").exists())
        self.assertNotIn(b"Draft", self.show("specs/001-demo/tasks.md"))

    def show(self, path):
        return git(self.origin, "show", f"{self.published()}:{path}").encode()

    def test_equal_inputs_rebuild_the_same_commit(self):
        self.task(ONE)
        self.task(TWO)
        flow.batch(self.root, ONE, TWO)
        commit = self.published()
        self.delete(self.name(commit))
        flow.batch(self.root, ONE, TWO)
        self.assertEqual(self.published(), commit)
        self.assertEqual(self.runs(), 1)
        self.move_main()
        flow.discard(self.root, self.name(commit))
        flow.batch(self.root, ONE, TWO)
        self.assertNotEqual(self.published(), commit)
        self.assertEqual(self.runs(), 2)
