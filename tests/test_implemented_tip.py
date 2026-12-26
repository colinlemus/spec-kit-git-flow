import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from spec_kit_git_flow.git import Git
from tests.test_git import git

TASK = "task/001-T001"


class ImplementedTipTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / "work"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", TASK)
        self.origin = base / "origin.git"
        git(self.root, "init", "-q", "--bare", str(self.origin))
        git(self.root, "remote", "add", "upstream", str(self.origin))
        self.tracked = self.root / "work.txt"
        self.tracked.write_text("done")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "work")
        git(self.root, "push", "-q", "upstream", TASK)
        self.tip = git(self.root, "rev-parse", "HEAD")
        self.repo = Git(self.root, "upstream")

    def test_clean_checkout_at_pushed_tip_leaves_index_and_refs_untouched(self):
        index = self.root / ".git/index"
        refs = git(self.root, "for-each-ref")
        self.tracked.touch()
        before = index.read_bytes()
        self.repo.require_implemented(TASK, self.tip)
        self.repo.require_current_tip(TASK, self.tip)
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(git(self.root, "for-each-ref"), refs)

    def test_wrong_branch_or_detached_head_at_same_commit(self):
        git(self.root, "checkout", "-qb", "task/001-T002")
        with self.assertRaisesRegex(ValueError, TASK):
            self.repo.require_implemented(TASK, self.tip)
        git(self.root, "checkout", "-q", "--detach")
        with self.assertRaisesRegex(ValueError, TASK):
            self.repo.require_implemented(TASK, self.tip)

    def test_unpushed_commit(self):
        git(self.root, "commit", "-qm", "more work", "--allow-empty")
        with self.assertRaisesRegex(ValueError, "push"):
            self.repo.require_implemented(TASK, self.tip)

    def test_untracked_unstaged_and_staged_files(self):
        git(self.root, "config", "status.showUntrackedFiles", "no")
        draft = self.root / "draft"
        draft.write_text("new")
        with self.assertRaisesRegex(ValueError, "clean"):
            self.repo.require_implemented(TASK, self.tip)
        draft.unlink()
        self.tracked.write_text("pending")
        with self.assertRaisesRegex(ValueError, "clean"):
            self.repo.require_implemented(TASK, self.tip)
        git(self.root, "add", ".")
        with self.assertRaisesRegex(ValueError, "clean"):
            self.repo.require_implemented(TASK, self.tip)

    def test_unreadable_status_is_not_a_clean_checkout(self):
        (self.root / ".git/index").write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "clean"):
            self.repo.require_implemented(TASK, self.tip)

    def test_requires_the_actual_checkout_root(self):
        subdir = self.root / "other"
        subdir.mkdir()
        with self.assertRaisesRegex(ValueError, "root"):
            Git(subdir).require_implemented(TASK, self.tip)

    def test_alternate_index_cannot_conceal_staged_work(self):
        other = self.root.parent / "other-index"
        other.write_bytes((self.root / ".git/index").read_bytes())
        git(self.root, "rm", "--cached", "work.txt")
        with patch.dict(os.environ, GIT_INDEX_FILE=str(other)):
            with self.assertRaises(ValueError):
                self.repo.require_implemented(TASK, self.tip)

    def test_remote_moved_then_deleted_while_fetched_tip_is_unchanged(self):
        git(self.root, "commit", "-qm", "new work", "--allow-empty")
        git(self.root, "update-ref", f"refs/git-flow/upstream/heads/{TASK}", self.tip)
        git(self.root, "push", "-q", "upstream", TASK)
        with self.assertRaisesRegex(ValueError, TASK):
            self.repo.require_current_tip(TASK, self.tip)
        git(self.origin, "update-ref", "-d", f"refs/heads/{TASK}")
        with self.assertRaisesRegex(ValueError, TASK):
            self.repo.require_current_tip(TASK, self.tip)
        self.assertEqual(self.repo.task_branches(), {TASK: self.tip})

    def test_remote_error_does_not_expose_url(self):
        secret = str(self.root.parent / "secret")
        git(self.root, "remote", "set-url", "upstream", secret)
        with self.assertRaises(ValueError) as error:
            self.repo.require_current_tip(TASK, self.tip)
        self.assertNotIn("secret", str(error.exception))

    def test_invalid_inputs_rejected_before_git(self):
        with patch.object(self.repo, "run") as run:
            for check in (self.repo.require_implemented, self.repo.require_current_tip):
                with self.assertRaises(ValueError):
                    check("main", self.tip)
                with self.assertRaises(ValueError):
                    check(TASK, "HEAD")
            run.assert_not_called()
