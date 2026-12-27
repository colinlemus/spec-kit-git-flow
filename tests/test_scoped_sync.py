from contextlib import chdir
from unittest.mock import patch

import git_flow as flow
from tests.test_state import Repository, TASKS


class ScopedSync(Repository):
    def test_one_merged_branch_not_siblings_or_missing_branches(self):
        for key in ("001-T001", "001-T003"):
            self.merge(self.work(f"task/{key}"), f"Merge task/{key}")
        before = self.remote_branches()
        before_notes = self.remote_notes()
        with chdir(self.root), patch("sys.argv", ["git_flow.py", "sync", "001:T003"]):
            flow.main()
        self.assertEqual(self.remote_branches(), before - {"refs/heads/task/001-T003"})
        self.assertEqual(self.remote_notes(), before_notes)
        report = "\n".join(self.printed())
        self.assertIn("Ready for Testing", report)
        self.assertIn(self.main[:12], report)
        self.assertNotIn("task/001-T001 deleted", report)
        self.assertNotIn("001:T004", report)
        self.assertIn("Ready for Testing", self.stdout(flow.sync, "001:T003"))
        flow.sync(self.root)
        self.assertIn("refs/heads/task/001-T004", self.remote_branches())
        self.assertNotIn("refs/heads/task/001-T001", self.remote_branches())

    def test_unmerged_or_unknown_keys_never_start_a_bulk_sync(self):
        self.merge(self.work("task/001-T001"), "Merge task/001-T001")
        self.work("task/001-T003")
        before = self.remote_branches()
        for key in ("", "001-T001", "001:T999", "001:T003", "001:T004"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                flow.sync(self.root, key)
        self.assertEqual(self.remote_branches(), before)
        self.assertFalse(self.remote_notes())

    def test_checked_task_preserves_unmerged_followup_work(self):
        self.work("task/001-T002")
        before = self.remote_branches()
        self.assertIn("Done", self.stdout(flow.sync, "001:T002"))
        self.assertEqual(self.remote_branches(), before)

    def test_invalid_unrelated_dependency_still_stops_deletion(self):
        self.merge(self.work("task/001-T001"), "Merge task/001-T001")
        self.publish(TASKS + "- [ ] T005 Broken (depends on T999)\n")
        before = self.remote_branches()
        with self.assertRaises(ValueError):
            flow.sync(self.root, "001:T001")
        self.assertEqual(self.remote_branches(), before)
