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

    def test_several_keys_change_only_those_tasks_in_one_run(self):
        for key in ("001-T001", "001-T003", "001-T004"):
            self.merge(self.work(f"task/{key}"), f"Merge task/{key}")
        before = self.remote_branches()
        argv = ["git_flow.py", "sync", "001:T003", "001:T001"]
        with chdir(self.root), patch("sys.argv", argv):
            flow.main()
        gone = {"refs/heads/task/001-T001", "refs/heads/task/001-T003"}
        self.assertEqual(self.remote_branches(), before - gone)
        self.assertFalse(self.remote_notes())
        self.assertEqual(
            self.printed(),
            [
                "001:T003 → task/001-T003 deleted (merged)",
                "001:T001 → task/001-T001 deleted (merged)",
                "2 merged task branches deleted",
                f"Synced 001:T003 at {self.main} · Git: Ready for Testing",
                f"Synced 001:T001 at {self.main} · Git: Ready for Testing",
            ],
        )

    def test_one_bad_key_among_several_writes_nothing(self):
        self.merge(self.work("task/001-T001"), "Merge task/001-T001")
        self.work("task/001-T003")
        before = self.remote_branches()
        pushes = self.pushes()
        for key, message in (
            ("", "Expected a task key"),
            ("001-T003", "Expected a task key"),
            ("001:T999", "001:T999 is not a task on main"),
            ("001:T003", "001:T003 is not merged or checked"),
            ("001:T004", "001:T004 is not merged or checked"),
        ):
            for keys in (("001:T001", key), (key, "001:T001")):
                with self.subTest(keys=keys):
                    with self.assertRaisesRegex(ValueError, message):
                        flow.sync(self.root, *keys)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote_branches(), before)
        self.assertFalse(self.remote_notes())

    def test_repeated_keys_are_refused_before_fetching(self):
        self.merge(self.work("task/001-T001"), "Merge task/001-T001")
        before = self.remote_branches()
        with (
            patch.object(flow.Git, "fetch", side_effect=AssertionError("fetch")),
            self.assertRaisesRegex(ValueError, "Repeated task key 001:T001"),
        ):
            flow.sync(self.root, "001:T001", "001:T002", "001:T001")
        self.assertEqual(self.remote_branches(), before)

    def test_one_merge_that_checks_two_boxes_makes_both_done(self):
        for key in ("001-T001", "001-T003"):
            self.merge(self.work(f"task/{key}"), f"Merge task/{key}")
        flow.sync(self.root, "001:T001", "001:T003")
        checked = TASKS.replace("[ ] T001", "[x] T001").replace("[ ] T003", "[x] T003")
        self.publish(checked)
        report = self.stdout(flow.sync, "001:T001", "001:T003")
        self.assertIn(f"Synced 001:T001 at {self.main} · Git: Done\n", report)
        self.assertIn(f"Synced 001:T003 at {self.main} · Git: Done\n", report)
        self.assertEqual(self.remote_branches(), {"refs/heads/main"})

    def test_one_key_prints_what_it_always_printed(self):
        self.merge(self.work("task/001-T001"), "Merge task/001-T001")
        self.assertEqual(
            self.stdout(flow.sync, "001:T001"),
            "001:T001 → task/001-T001 deleted (merged)\n"
            "1 merged task branches deleted\n"
            f"Synced 001:T001 at {self.main} · Git: Ready for Testing\n",
        )
