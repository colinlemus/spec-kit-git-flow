"""Name the first task that breaks a failed batch, against a bare Git repository."""

import io
from contextlib import chdir, redirect_stderr
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.catalog import branch
from tests.test_batch import BatchCase
from tests.test_batch_state import FOUR, ONE, TASKS, THREE, TWO
from tests.test_state import git

FIVE = "001:T005"
ALL = (ONE, TWO, THREE, FOUR, FIVE)
TASKS_5 = TASKS.replace(" (depends on T001)", "") + "- [ ] T005 Five\n"


class IsolateTests(BatchCase):
    def breaking(self, *keys, tasks=TASKS_5, **settings):
        """Fail the test while any of the keys' files is present."""
        files = [branch(key).replace("/", "-") for key in keys]
        check = "".join(f"test ! -e {name} && " for name in files) + "true"
        script = f"ls | tr '\\n' ' ' >> {self.log}.seen; {check}"
        self.configure(script, tasks, **settings)

    def isolate(self, *keys):
        """Return the error of an isolating batch that must write nothing."""
        before = self.remote()
        pushes = self.pushes()
        self.log.unlink(missing_ok=True)
        with self.assertRaises(ValueError) as caught:
            flow.batch(self.root, *keys, isolate=True)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote(), before)
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow/*/built"), "")
        message = str(caught.exception)
        self.assertRegex(message, "nothing was (deleted or )?published")
        return message

    def test_each_position_in_five_is_named_within_four_extra_runs(self):
        for position, key in enumerate(ALL):
            with self.subTest(key=key):
                self.breaking(key)
                for other in ALL:
                    self.task(other)
                message = self.isolate(*ALL)
                self.assertIn(f"{key} is the first task that breaks it", message)
                rest = " ".join(ALL[:position] + ALL[position + 1 :])
                self.assertTrue(message.endswith(f"without it: batch {rest}"), message)
                self.assertLessEqual(self.runs(), 5)
                git(self.root, "push", "-q", "origin", "--delete", *self.heads())

    def test_failing_main_blames_no_task(self):
        self.configure("exit 4", TASKS_5)
        for key in ALL:
            self.task(key)
        message = self.isolate(*ALL)
        self.assertIn("main itself fails", message)
        self.assertIn("status 4", message)
        self.assertNotIn("001:T", message)
        self.assertEqual(self.runs(), 2)

    def test_suggestion_leaves_out_every_task_that_needs_the_named_one(self):
        tasks = (
            "- [ ] T001 One\n"
            "- [ ] T002 Two\n"
            "- [ ] T003 Three (depends on T002)\n"
            "- [ ] T004 Four (depends on T003)\n"
            "- [ ] T005 Five\n"
        )
        self.breaking(TWO, tasks=tasks)
        two = self.task(TWO)
        for key in (ONE, THREE, FOUR):
            self.task(key)
        self.task(FIVE, two)
        message = self.isolate(FOUR, THREE, TWO, FIVE, ONE)
        self.assertIn(f"{TWO} is the first task that breaks it", message)
        self.assertTrue(message.endswith(f"without it: batch {ONE}"), message)
        flow.batch(self.root, ONE)
        self.published()

    def test_no_command_is_suggested_when_every_other_task_needs_it(self):
        self.breaking(ONE, tasks=TASKS)
        self.task(ONE)
        self.task(THREE)
        message = self.isolate(ONE, THREE)
        self.assertIn(f"{ONE} is the first task that breaks it", message)
        self.assertNotIn("batch 0", message)

    def test_tasks_that_fail_only_together_name_the_later_one(self):
        self.configure(
            "test ! -e task-001-T002 || test ! -e task-001-T004", TASKS_5
        )
        for key in ALL:
            self.task(key)
        self.assertIn(f"{FOUR} is the first task", self.isolate(*ALL))

    def test_groups_are_starts_of_the_batch_on_the_same_main(self):
        self.breaking(THREE)
        for key in ALL:
            self.task(key)
        self.isolate(*ALL)
        seen = (self.log.parent / "runs.seen").read_text()
        self.assertNotIn("task-001-T002 task-001-T004", seen)
        self.assertIn("task-001-T001 task-001-T002 task-001-T003", seen)

    def test_passing_batch_is_published_after_one_test(self):
        self.task(ONE)
        self.task(TWO)
        flow.batch(self.root, ONE, TWO, isolate=True)
        self.published()
        self.assertEqual(self.runs(), 1)

    def test_without_the_option_the_failure_is_not_searched(self):
        self.configure("exit 3")
        self.task(ONE)
        self.refused("nothing was published$", ONE, runs=1)
        self.task(TWO)
        self.refused("nothing was published. Add --isolate", ONE, TWO, runs=2)

    def test_refused_checkout_stops_the_search(self):
        self.breaking(TWO, reuse_checkout=True)
        self.task(ONE)
        self.task(TWO)
        self.configure("echo x > left; exit 1", TASKS_5, reuse_checkout=True)
        with patch.dict("os.environ", {"XDG_CACHE_HOME": str(self.base / "cache")}):
            message = self.isolate(ONE, TWO)
        self.assertIn("untracked file left", message)
        self.assertNotIn("first task", message)
        self.assertEqual(self.runs(), 1)

    def test_groups_share_the_kept_checkout(self):
        self.breaking(TWO, reuse_checkout=True)
        self.task(ONE)
        self.task(TWO)
        with patch.dict("os.environ", {"XDG_CACHE_HOME": str(self.base / "cache")}):
            self.assertIn(f"{TWO} is the first task", self.isolate(ONE, TWO))
        paths = (self.base / "cache/spec-kit-git-flow/checkouts").iterdir()
        self.assertEqual(len([p for p in paths if p.is_dir()]), 1)

    def test_command_line_option_prints_one_error_line(self):
        self.breaking(ONE)
        self.task(ONE)
        argv = ["git_flow.py", "batch", "--isolate", ONE]
        stderr = io.StringIO()
        with (
            chdir(self.root),
            patch("sys.argv", argv),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as caught,
        ):
            flow.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertRegex(stderr.getvalue(), f"^error: .*{ONE} is the first task.*\n$")
