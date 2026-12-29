"""Refuse overlapping batches and discard one, against a bare Git repository."""

import io
from contextlib import chdir, redirect_stderr
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from spec_kit_git_flow.git import Git
from tests.test_batch import BatchCase
from tests.test_batch_state import FOUR, NOTES, ONE, TASKS, THREE, TWO
from tests.test_state import git


class BatchPairCase(BatchCase):
    def publish_batch(self, *keys):
        """Batch keys whose branches are pushed and return the new branch name."""
        before = self.batches()
        flow.batch(self.root, *keys)
        (name,) = self.batches() - before
        return name

    def kept(self, message, name):
        """Assert that a discard is refused and changes nothing."""
        before = self.remote()
        with self.assertRaisesRegex(ValueError, message):
            flow.discard(self.root, name)
        self.assertEqual(self.remote(), before)


class OverlapTests(BatchPairCase):
    def test_a_task_in_an_unmerged_batch_is_refused_before_testing(self):
        for key in (ONE, TWO, FOUR):
            self.task(key)
        name = self.publish_batch(ONE, TWO)
        self.refused(
            f"task/001-T002 is already in the unmerged {name}, which is up to date; "
            f"merge it, or discard it with batch --discard {name}",
            FOUR,
            TWO,
            runs=1,
        )

    def test_stale_main_is_named(self):
        self.task(ONE)
        name = self.publish_batch(ONE)
        self.move_main()
        self.refused(f"unmerged {name}, which is stale because main moved", ONE, runs=1)

    def test_stale_tip_is_named_even_when_the_branch_is_gone(self):
        self.task(ONE)
        tip = self.task(TWO)
        name = self.publish_batch(ONE, TWO)
        message = f"{name}, which is stale because task/001-T002 moved"
        self.task(TWO, tip)
        self.refused(message, ONE, runs=1)
        self.delete(branch(TWO))
        self.refused(message, ONE, runs=1)

    def test_replaced_batch_branch_is_not_called_up_to_date(self):
        self.task(ONE)
        self.task(TWO)
        name = self.publish_batch(ONE)
        other = self.edit("other")
        git(self.root, "push", "-qf", "origin", f"{other}:refs/heads/{name}")
        self.refused(f"{name}, which is stale because {name} moved", ONE, TWO, runs=1)

    def test_separate_batches_are_allowed_and_one_merge_makes_the_other_stale(self):
        self.task(ONE)
        self.task(TWO)
        first = self.publish_batch(ONE)
        second = self.publish_batch(TWO)
        self.assertEqual(self.batches(), {first, second})
        self.land(git(self.origin, "rev-parse", first))
        self.refused(f"{second}, which is stale because main moved", TWO, runs=2)

    def test_rerun_of_the_same_batch_is_not_an_overlap(self):
        self.task(ONE)
        self.publish_batch(ONE)
        before = self.remote()
        flow.batch(self.root, ONE)
        self.assertEqual(self.remote(), before)

    def test_merged_or_unrecorded_batch_does_not_hold_its_tasks(self):
        tip = self.task(ONE)
        self.land(git(self.origin, "rev-parse", self.publish_batch(ONE)))
        self.task(ONE, tip)
        second = self.publish_batch(ONE)
        git(self.origin, "update-ref", "-d", f"refs/notes/{NOTES}")
        self.move_main()
        self.publish_batch(ONE)
        self.assertIn(second, self.batches())

    def test_batch_published_by_another_during_the_test_is_refused(self):
        self.task(ONE)
        self.task(TWO)

        def race(*args):
            self.batch(ONE)
            self.theirs = self.remote()
            return None

        with (
            patch.object(flow, "check_commit", race),
            self.assertRaisesRegex(ValueError, "task/001-T001 is already in"),
        ):
            flow.batch(self.root, ONE, TWO)
        self.assertEqual(self.remote(), self.theirs)


class DiscardTests(BatchPairCase):
    def test_discard_deletes_only_that_branch_and_allows_a_new_batch(self):
        for key in (ONE, TWO, FOUR):
            self.task(key)
        name = self.publish_batch(ONE, TWO)
        other = self.publish_batch(FOUR)
        before = self.heads()
        notes = self.remote_notes()
        output = self.stdout(flow.discard, name)
        self.assertEqual(self.heads(), before - {name})
        self.assertEqual(self.remote_notes(), notes)
        self.assertIn(f"{name} deleted", output)
        self.assertIn("open PR or MR for it is left for a person to close", output)
        again = self.publish_batch(TWO)
        self.assertEqual(self.batches(), {again, other})

    def test_rebuilding_the_same_batch_after_a_discard_reuses_its_result(self):
        self.task(ONE)
        name = self.publish_batch(ONE)
        flow.discard(self.root, name)
        self.assertEqual(self.publish_batch(ONE), name)
        self.assertEqual(self.runs(), 1)

    def test_stale_batch_can_be_discarded(self):
        tip = self.task(ONE)
        name = self.publish_batch(ONE)
        self.task(ONE, tip)
        self.move_main()
        flow.discard(self.root, name)
        self.assertEqual(self.batches(), set())

    def test_squash_merged_batch_can_be_discarded_while_its_branches_exist(self):
        self.task(ONE)
        self.task(THREE)
        name = self.publish_batch(ONE, THREE)
        self.land(git(self.origin, "rev-parse", name), "--squash")
        checked = TASKS.replace("[ ] T001", "[x] T001").replace("[ ] T003", "[x] T003")
        self.configure(tasks=checked)
        flow.sync(self.root)
        self.assertLessEqual({name, branch(ONE), branch(THREE)}, self.heads())
        flow.discard(self.root, name)
        self.assertNotIn(name, self.heads())
        self.assertLessEqual({branch(ONE), branch(THREE)}, self.heads())

    def test_work_that_exists_nowhere_else_is_never_deleted(self):
        self.task(ONE)
        self.task(TWO)
        name = self.publish_batch(ONE, TWO)
        commit = git(self.origin, "rev-parse", name)
        self.delete(branch(TWO))
        self.kept("holds 1 commit that exists nowhere else", name)
        git(self.root, "push", "-q", "origin", f"{commit}^2:refs/heads/{branch(TWO)}")
        extra = self.edit("extra", self.edit("extra", commit))
        git(self.root, "push", "-q", "origin", f"{extra}:refs/heads/{name}")
        self.kept("holds 2 commits that exist nowhere else", name)
        git(self.root, "push", "-q", "origin", f"{extra}:refs/heads/{branch(FOUR)}")
        flow.discard(self.root, name)
        self.assertEqual(self.batches(), set())

    def test_branch_replaced_by_other_work_is_kept(self):
        self.task(ONE)
        name = self.publish_batch(ONE)
        other = self.edit("other")
        git(self.root, "push", "-qf", "origin", f"{other}:refs/heads/{name}")
        self.kept("holds 1 commit that exists nowhere else", name)

    def test_branch_without_a_record_is_kept(self):
        self.task(ONE)
        name = self.name(self.build(ONE))
        self.kept(f"{name} has no batch record", name)

    def test_record_naming_other_merges_does_not_make_them_the_batchs_own(self):
        tip = self.task(ONE)
        self.task(TWO)
        commit = self.build(ONE, TWO)
        text = f"task {branch(ONE)} {tip}\ntested {'a' * 64}"
        self.raw_record(commit, text)
        self.kept("exist nowhere else", self.name(commit))

    def test_branch_that_moves_during_the_delete_is_kept(self):
        self.task(ONE)
        name = self.publish_batch(ONE)
        extra = self.edit("extra", git(self.origin, "rev-parse", name))
        fetch = Git.fetch

        def race(repo):
            sha = fetch(repo)
            git(self.root, "push", "-q", "origin", f"{extra}:refs/heads/{name}")
            return sha

        with (
            patch.object(Git, "fetch", race),
            self.assertRaisesRegex(ValueError, "changed on origin.*Nothing was deleted"),
        ):
            flow.discard(self.root, name)
        self.assertEqual(git(self.origin, "rev-parse", name), extra)

    def test_missing_branch_and_other_names_are_refused(self):
        self.task(ONE)
        self.kept("batch/0123456789ab does not exist on origin", "batch/0123456789ab")
        with patch.object(Git, "fetch", side_effect=AssertionError("fetch")):
            for name in ("main", branch(ONE), "batch/x", "", "refs/heads/batch/x"):
                with self.subTest(name=name):
                    self.kept("Expected a batch branch", name)


class CommandLineTests(BatchPairCase):
    def cli(self, *argv):
        with chdir(self.root), patch("sys.argv", ["git_flow.py", "batch", *argv]):
            flow.main()

    def test_discard_takes_one_branch_and_nothing_else(self):
        with patch.object(flow, "discard") as discard, patch.object(flow, "batch"):
            self.cli("--discard", "batch/0123456789ab")
            discard.assert_called_once_with(self.root, "batch/0123456789ab")
            flow.batch.assert_not_called()
            for argv in (
                (),
                ("--isolate",),
                ("--discard", "batch/0123456789ab", ONE),
                ("--discard", "batch/0123456789ab", "--isolate"),
                ("--discard", "", ONE),
            ):
                stderr = io.StringIO()
                with (
                    self.subTest(argv=argv),
                    redirect_stderr(stderr),
                    self.assertRaises(SystemExit) as caught,
                ):
                    self.cli(*argv)
                self.assertEqual(caught.exception.code, 2)
            discard.assert_called_once()
            flow.batch.assert_not_called()
