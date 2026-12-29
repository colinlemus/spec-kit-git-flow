"""Stages, cleanup and warnings for merged batches against a bare Git repository."""

import io
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from spec_kit_git_flow.git import Git
from tests.test_state import PRINT, Repository, git

TASKS = (
    "- [ ] T001 One\n"
    "- [ ] T002 Two\n"
    "- [ ] T003 Three (depends on T001)\n"
    "- [ ] T004 Four\n"
)
ONE, TWO, THREE, FOUR = (f"001:T00{n}" for n in "1234")
TESTED = "a" * 64
NOTES = "git-flow-batch"


class BatchRepository(Repository):
    def setUp(self):
        super().setUp()
        self.publish(TASKS)

    def edit(self, name, start=None):
        """Commit one new line in a file named like the branch, from start."""
        git(self.root, "checkout", "-q", "--detach", start or self.main)
        path = self.root / name.replace("/", "-")
        path.write_text((path.read_text() if path.exists() else "") + "line\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", f"work on {name}")
        tip = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "main")
        return tip

    def task(self, key, start=None):
        tip = self.edit(branch(key), start)
        git(self.root, "push", "-q", "origin", f"{tip}:refs/heads/{branch(key)}")
        return tip

    def build(self, *keys):
        """Merge the pushed tips of keys on main and push the batch branch."""
        git(self.root, "checkout", "-q", "--detach", self.main)
        for key in keys:
            tip = git(self.origin, "rev-parse", branch(key))
            git(self.root, "merge", "-q", "--no-commit", "--no-ff", tip)
            tree = git(self.root, "write-tree")
            subject = f"Merge branch '{branch(key)}' into batch"
            parents = ("-p", "HEAD", "-p", tip)
            merge = git(self.root, "commit-tree", tree, *parents, "-m", subject)
            git(self.root, "reset", "-q", "--hard", merge)
        commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "push", "-q", "origin", f"{commit}:refs/heads/{self.name(commit)}")
        return commit

    def name(self, commit):
        return f"batch/{commit[:12]}"

    def tips(self, *keys):
        return {branch(k): git(self.origin, "rev-parse", branch(k)) for k in keys}

    def batch(self, *keys):
        """Build a batch of keys with the record a passing test leaves."""
        commit = self.build(*keys)
        repo = Git(self.root)
        repo.fetch()
        self.assertTrue(repo.record_batch(commit, self.tips(*keys), TESTED))
        return commit

    def raw_record(self, commit, text):
        git(self.root, "notes", f"--ref={NOTES}", "add", "-f", "-m", text, commit)
        ref = f"refs/notes/{NOTES}"
        git(self.root, "push", "-q", "--force", "origin", ref)
        git(self.root, "update-ref", "-d", ref)

    def land(self, commit, how="--no-ff"):
        subject = f"Merge pull request #9 from owner/{self.name(commit)}"
        git(self.root, "reset", "-q", "--hard", self.main)
        message = () if how == "--ff-only" else ("-m", subject)
        if how == "--squash":
            git(self.root, "merge", "-q", "--squash", commit)
            git(self.root, "commit", "-q", *message)
        else:
            git(self.root, "merge", "-q", how, *message, commit)
        self.advance(git(self.root, "rev-parse", "HEAD"))

    def move_main(self):
        self.advance(self.edit("unrelated"))

    def heads(self):
        found = {name.removeprefix("refs/heads/") for name in self.remote_branches()}
        return found - {"main"}

    def stages(self):
        return {key[-4:]: status for key, status in self.statuses().items()}

    def streams(self, *keys):
        out, err = io.StringIO(), io.StringIO()
        with patch("builtins.print", PRINT), redirect_stdout(out), redirect_stderr(err):
            flow.sync(self.root, *keys)
        return out.getvalue(), err.getvalue()

    def refuse_deletes(self):
        hook = self.origin / "hooks/pre-receive"
        hook.write_text(
            "#!/bin/sh\n"
            "while read old new ref; do\n"
            '  case "$ref$new" in refs/heads/batch/*0000000000000000) exit 1;; esac\n'
            "done\n"
        )
        hook.chmod(0o755)
        return hook


class LandedBatchTests(BatchRepository):
    def test_merged_or_fast_forwarded_batch_is_ready_and_cleaned_up(self):
        for how in ("--no-ff", "--ff-only"):
            with self.subTest(how=how):
                self.publish(TASKS + f"\n{how}\n")
                self.task(THREE, self.task(ONE))
                commit = self.batch(ONE, THREE)
                self.land(commit, how)
                stages = self.stages()
                self.assertEqual(stages["T001"], "Ready for Testing")
                self.assertEqual(stages["T003"], "Ready for Testing")
                out, err = self.streams()
                self.assertEqual(err, "")
                self.assertIn(f"{self.name(commit)} deleted (merged)\n", out)
                self.assertEqual(self.heads(), {branch(TWO), branch(FOUR)})
                self.assertEqual(self.stages(), stages)
                git(self.root, "push", "-q", "origin", "--delete", *self.heads())

    def test_task_branch_deleted_by_hand_stays_ready_and_is_not_recreated(self):
        self.task(ONE)
        self.task(TWO)
        self.land(self.batch(ONE, TWO))
        self.delete(branch(ONE))
        self.assertEqual(self.stages()["T001"], "Ready for Testing")
        self.assertIn("Ready for Testing", self.streams(ONE)[0])
        self.streams()
        self.assertEqual(self.heads(), {branch(THREE), branch(FOUR)})
        self.assertEqual(self.stages()["T001"], "Ready for Testing")

    def test_squash_merge_keeps_tasks_in_progress_and_every_branch(self):
        self.task(ONE)
        self.task(TWO)
        commit = self.batch(ONE, TWO)
        self.land(commit, "--squash")
        out, err = self.streams()
        self.assertEqual(err, "")
        self.assertEqual(self.stages()["T001"], "In Progress")
        self.assertEqual(self.stages()["T002"], "In Progress")
        self.assertLessEqual(
            {branch(ONE), branch(TWO), self.name(commit)}, self.heads()
        )
        with self.assertRaisesRegex(ValueError, "not merged"):
            flow.sync(self.root, ONE)

    def test_new_work_before_or_after_the_merge_keeps_only_that_task_open(self):
        for when in ("before", "after"):
            with self.subTest(when=when):
                self.publish(TASKS + f"\n{when}\n")
                tip = self.task(ONE)
                self.task(TWO)
                commit = self.batch(ONE, TWO)
                if when == "before":
                    self.task(ONE, tip)
                self.land(commit)
                if when == "after":
                    self.task(ONE, tip)
                self.assertEqual(self.stages()["T001"], "In Progress")
                self.assertEqual(self.stages()["T002"], "Ready for Testing")
                with self.assertRaisesRegex(ValueError, "not merged"):
                    flow.sync(self.root, ONE, TWO)
                self.assertIn(branch(TWO), self.heads())
                self.streams()
                self.assertIn(branch(ONE), self.heads())
                self.assertNotIn(branch(TWO), self.heads())
                self.assertNotIn(self.name(commit), self.heads())
                git(self.root, "push", "-q", "origin", "--delete", *self.heads())

    def test_unselected_task_inside_a_batch_turns_ready_as_without_records(self):
        self.task(FOUR, self.task(TWO))
        self.land(self.build(FOUR))
        self.assertEqual(self.stages()["T002"], "Ready for Testing")
        self.raw_record(
            git(self.origin, "rev-parse", "main^2"),
            f"task {branch(FOUR)} {self.tips(FOUR)[branch(FOUR)]}\ntested {TESTED}",
        )
        self.assertEqual(self.stages()["T002"], "Ready for Testing")
        self.assertEqual(self.stages()["T004"], "Ready for Testing")

    def test_checked_batch_is_done_and_its_branches_go(self):
        self.task(ONE)
        self.task(TWO)
        self.land(self.batch(ONE, TWO))
        checked = TASKS.replace("[ ] T001", "[x] T001").replace("[ ] T002", "[x] T002")
        self.publish(checked)
        out, _ = self.streams(ONE, TWO)
        self.assertEqual(out.count("Git: Done"), 2)
        self.assertEqual(self.heads(), set())

    def test_untouched_branch_named_by_a_record_stays_in_backlog(self):
        flow.sync(self.root)
        self.task(TWO)
        self.land(self.batch(ONE, TWO))
        self.assertEqual(self.stages()["T001"], "Backlog")
        self.assertEqual(self.stages()["T002"], "Ready for Testing")


class BatchRecordTests(BatchRepository):
    def test_missing_or_malformed_record_is_no_evidence_and_keeps_the_branch(self):
        tip = self.task(ONE)
        commit = self.build(ONE)
        self.land(commit)
        self.delete(branch(ONE))
        good = f"task {branch(ONE)} {tip}"
        for text in (
            None,
            "review",
            good,
            f"tested {TESTED}",
            f"{good}\ntested {TESTED[1:]}",
            f"{good}\ntested {TESTED}\ntested {TESTED}",
            f"{good}\n{good}\ntested {TESTED}",
            f"{good} extra\ntested {TESTED}",
            f"task main {tip}\ntested {TESTED}",
            f"task {branch(ONE)} {tip[:12]}\ntested {TESTED}",
            f"task {branch(ONE)} {'b' * 40}\ntested {TESTED}",
        ):
            with self.subTest(text=text):
                if text is not None:
                    self.raw_record(commit, text)
                self.assertEqual(self.stages()["T001"], "Backlog")
                with self.assertRaisesRegex(ValueError, "not merged"):
                    flow.sync(self.root, ONE)
                flow.finish_batches(self.fetched(), [], self.main)
                self.assertIn(self.name(commit), self.heads())
        self.raw_record(commit, f"{good}\ntested {TESTED}\nlater line")
        self.assertEqual(self.stages()["T001"], "Ready for Testing")

    def fetched(self):
        repo = Git(self.root)
        repo.fetch()
        return repo

    def test_record_of_a_batch_that_is_not_on_main_is_no_evidence(self):
        self.task(ONE)
        commit = self.batch(ONE)
        self.delete(self.name(commit))
        self.delete(branch(ONE))
        self.assertEqual(self.stages()["T001"], "Backlog")

    def test_record_is_written_once_and_replaced_only_when_it_differs(self):
        self.task(ONE)
        self.task(TWO)
        commit = self.batch(ONE, TWO)
        tips = self.tips(ONE, TWO)
        text = git(self.origin, "notes", f"--ref={NOTES}", "show", commit)
        self.assertEqual(
            text,
            f"task {branch(ONE)} {tips[branch(ONE)]}\n"
            f"task {branch(TWO)} {tips[branch(TWO)]}\n"
            f"tested {TESTED}",
        )
        repo = self.fetched()
        pushes = self.pushes()
        self.assertFalse(repo.record_batch(commit, tips, TESTED))
        self.assertEqual(pushes(), [])
        self.assertTrue(repo.record_batch(commit, tips, "b" * 64))
        record = self.fetched().records()[commit]
        self.assertEqual((record.tips, record.tested), (tips, "b" * 64))

    def test_rejected_record_is_reported_and_not_retried(self):
        self.task(ONE)
        commit = self.build(ONE)
        repo = self.fetched()
        self.raw_record(self.main, "theirs")
        before = self.remote_notes()
        pushes = self.pushes()
        with self.assertRaisesRegex(ValueError, "notes push was rejected; rerun batch"):
            repo.record_batch(commit, self.tips(ONE), TESTED)
        self.assertEqual(len(pushes()), 1)
        self.assertEqual(self.remote_notes(), before)
        self.assertEqual(git(self.root, "for-each-ref", "refs/notes/"), "")

    def test_invalid_records_are_refused_before_any_push(self):
        repo = self.fetched()
        pushes = self.pushes()
        name = branch(ONE)
        for commit, tips, tested in (
            ("HEAD", {name: self.main}, TESTED),
            (self.main, {}, TESTED),
            (self.main, {"main": self.main}, TESTED),
            (self.main, {name: "HEAD"}, TESTED),
            (self.main, {name: self.main}, "secret"),
        ):
            with self.subTest(commit=commit, tips=tips, tested=tested):
                with self.assertRaisesRegex(ValueError, "Refusing to record"):
                    repo.record_batch(commit, tips, tested)
        self.assertEqual(pushes(), [])


class BatchCleanupTests(BatchRepository):
    def landed(self, *keys):
        for key in keys:
            self.task(key)
        commit = self.batch(*keys)
        self.land(commit)
        return commit

    def test_keys_delete_the_batch_branch_only_when_they_cover_it(self):
        commit = self.landed(ONE, TWO)
        out, _ = self.streams(ONE)
        self.assertNotIn("batch/", out)
        self.assertEqual(self.heads(), {branch(TWO), self.name(commit)})
        out, _ = self.streams(TWO)
        self.assertNotIn("batch/", out)
        out, _ = self.streams(TWO, ONE)
        self.assertIn(f"{self.name(commit)} deleted (merged)\n", out)
        self.assertEqual(self.heads(), set())

    def test_keys_never_delete_another_batch(self):
        first = self.landed(ONE)
        second = self.landed(TWO)
        self.streams(TWO)
        self.assertEqual(self.heads(), {branch(ONE), self.name(first)})
        self.assertNotIn(self.name(second), self.heads())

    def test_refused_delete_is_a_warning_and_the_next_sync_finishes(self):
        commit = self.landed(ONE, TWO)
        hook = self.refuse_deletes()
        _, err = self.streams(ONE, TWO)
        self.assertEqual(
            err,
            f"warning: could not delete {self.name(commit)}; it changed on origin "
            "or was refused. The next sync tries again.\n",
        )
        self.assertEqual(self.heads(), {self.name(commit)})
        hook.unlink()
        self.assertEqual(self.streams(ONE, TWO)[1], "")
        self.assertEqual(self.heads(), set())

    def test_batch_branch_moved_after_the_fetch_is_kept(self):
        commit = self.landed(ONE)
        extra = self.edit("extra", commit)
        fetch = Git.fetch

        def race(repo):
            sha = fetch(repo)
            ref = f"{extra}:refs/heads/{self.name(commit)}"
            git(self.root, "push", "-q", "origin", ref)
            return sha

        with patch.object(Git, "fetch", race):
            _, err = self.streams(ONE)
        self.assertIn("could not delete batch/", err)
        self.assertEqual(git(self.origin, "rev-parse", self.name(commit)), extra)

    def test_batch_branch_with_work_not_on_main_is_kept(self):
        commit = self.landed(ONE)
        extra = self.edit("extra", commit)
        git(self.root, "push", "-q", "origin", f"{extra}:refs/heads/{self.name(commit)}")
        self.streams(ONE)
        self.streams()
        self.assertIn(self.name(commit), self.heads())

    def test_unmerged_and_unrecorded_batch_branches_are_kept(self):
        self.task(ONE)
        waiting = self.batch(ONE)
        for name in ("batch/mine", f"batch/{self.main[:12]}"):
            git(self.root, "push", "-q", "origin", f"{self.main}:refs/heads/{name}")
        self.streams()
        kept = {self.name(waiting), "batch/mine", f"batch/{self.main[:12]}"}
        self.assertLessEqual(kept, self.heads())

    def test_status_reports_a_batch_without_deleting_it(self):
        commit = self.landed(ONE)
        pushes = self.pushes()
        self.assertIn("Ready for Testing", self.stdout(flow.status))
        self.assertEqual(pushes(), [])
        self.assertIn(self.name(commit), self.heads())

    def test_delete_refuses_names_outside_batch_branches(self):
        repo = Git(self.root)
        pushes = self.pushes()
        for name in ("batch/x", "batch/", f"batch/{'a' * 13}", f"batch/{'A' * 12}"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                repo.delete_branch(name, self.main)
        self.assertEqual(pushes(), [])


class MovedMainTests(BatchRepository):
    def warning(self, commit):
        return (
            f"warning: merge {self.main[:12]} does not contain exactly the content "
            f"tested as {self.name(commit)}; test main before checking its tasks\n"
        )

    def test_moved_main_is_warned_until_every_task_is_done(self):
        self.task(ONE)
        self.task(TWO)
        commit = self.batch(ONE, TWO)
        self.move_main()
        self.land(commit)
        warning = self.warning(commit)
        self.assertEqual(self.streams(ONE)[1], warning)
        self.assertEqual(self.streams()[1], warning)
        self.assertNotIn(self.name(commit), self.heads())
        self.assertEqual(self.streams()[1], warning)
        self.publish(TASKS.replace("[ ] T001", "[x] T001"))
        self.assertEqual(self.streams()[1], warning)
        checked = TASKS.replace("[ ] T001", "[x] T001").replace("[ ] T002", "[x] T002")
        self.publish(checked)
        self.assertEqual(self.streams()[1], "")
        self.assertEqual(self.streams(ONE, TWO)[1], warning)

    def test_checked_before_the_first_sync_is_still_warned(self):
        self.task(ONE)
        commit = self.batch(ONE)
        self.move_main()
        self.land(commit)
        warning = self.warning(commit)
        self.publish(TASKS.replace("[ ] T001", "[x] T001"))
        self.assertEqual(self.streams()[1], warning)
        self.assertEqual(self.streams()[1], "")

    def test_second_batch_on_the_same_main_is_warned_and_the_first_is_not(self):
        self.task(ONE)
        self.task(TWO)
        first, second = self.batch(ONE), self.batch(TWO)
        self.land(first)
        self.assertEqual(self.streams(ONE)[1], "")
        self.land(second)
        self.assertEqual(self.streams(ONE)[1], "")
        self.assertEqual(self.streams(ONE, TWO)[1], self.warning(second))

    def test_exact_merge_and_later_main_work_are_not_warned(self):
        for how in ("--no-ff", "--ff-only"):
            with self.subTest(how=how):
                self.publish(TASKS + f"\n{how}\n")
                self.task(ONE)
                self.land(self.batch(ONE), how)
                self.move_main()
                self.assertEqual(self.streams(ONE)[1], "")
                self.assertEqual(self.streams()[1], "")
