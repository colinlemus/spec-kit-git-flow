import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow import config
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.stages import DEFAULTS


def git(cwd, *args):
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Repository(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.origin = self.base / "origin.git"
        git(self.base, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        git(self.origin, "config", "core.hooksPath", str(self.origin / "hooks"))
        self.root = self.base / "work"
        git(self.base, "clone", "--quiet", str(self.origin), str(self.root))
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Demo")
        self.publish(
            "- [ ] T001 Open\n- [x] T002 Shipped\n- [ ] T003 Next (depends on T001)\n"
        )
        (self.root / ".specify").mkdir()
        self.main = git(self.root, "rev-parse", "HEAD")
        self.output = self.enterContext(patch("builtins.print"))
        self.enterContext(
            patch("git_flow.Client", side_effect=AssertionError("GitHub client"))
        )

    def publish(self, tasks):
        (self.feature / "tasks.md").write_text(tasks)
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "publish")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        return git(self.root, "rev-parse", "HEAD")

    def remote_branches(self):
        rows = git(
            self.origin,
            "for-each-ref",
            "--format=%(refname:lstrip=2) %(objectname)",
            "refs/heads/task/",
        )
        return dict(line.split() for line in rows.splitlines())

    def pushes(self):
        run = self.enterContext(
            patch("spec_kit_git_flow.git.subprocess.run", wraps=subprocess.run)
        )
        return lambda: [
            c.args[0]
            for c in run.call_args_list
            if c.args[0][1] == "push" and "refs/notes/" not in c.args[0][-1]
        ]

    def printed(self):
        return "\n".join(str(c.args) for c in self.output.call_args_list)


class SyncTests(Repository):
    def test_open_tasks_get_branches_at_main_and_rerun_is_a_no_op(self):
        flow.sync(self.root)
        expected = {"task/001-T001": self.main, "task/001-T003": self.main}
        self.assertEqual(self.remote_branches(), expected)
        self.assertIn("001:T001 → task/001-T001", self.printed())
        self.assertNotIn("T002", self.printed())
        pushes = self.pushes()
        flow.sync(self.root)
        self.assertEqual(pushes(), [])
        self.assertEqual(self.remote_branches(), expected)

    def test_pushes_create_only_and_never_force(self):
        pushes = self.pushes()
        flow.sync(self.root)
        self.assertEqual(len(pushes()), 2)
        for command in pushes():
            ref = command[-1].removeprefix(f"{self.main}:")
            self.assertTrue(ref.startswith("refs/heads/task/"))
            self.assertIn(f"--force-with-lease={ref}:", command)
            self.assertFalse({"--force", "-f", "--mirror", "--delete"} & set(command))
            self.assertFalse(any(arg.startswith("+") for arg in command))

    def test_local_branches_head_index_and_working_tree_are_untouched(self):
        other = self.base / "other"
        git(self.base, "clone", "--quiet", str(self.origin), str(other))
        git(other, "commit", "--quiet", "--allow-empty", "-m", "newer main")
        git(other, "push", "--quiet", "origin", "HEAD:main")
        newer = git(other, "rev-parse", "HEAD")
        (self.feature / "tasks.md").write_text("- [ ] T001 Open\n- [ ] T004 Draft\n")
        git(self.root, "commit", "--quiet", "-am", "unpushed draft")
        (self.feature / "tasks.md").write_text("- [ ] T005 Uncommitted\n")
        (self.root / "untracked.txt").write_text("keep")

        def state():
            return (
                git(self.root, "for-each-ref", "refs/heads"),
                git(self.root, "for-each-ref", "refs/remotes/origin/main"),
                git(self.root, "symbolic-ref", "HEAD"),
                git(self.root, "rev-parse", "HEAD"),
                git(self.root, "ls-files", "--stage"),
                git(self.root, "status", "--porcelain"),
                (self.feature / "tasks.md").read_text(),
            )

        before = state()
        flow.sync(self.root)
        self.assertEqual(state(), before)
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
        self.assertEqual(
            self.remote_branches(),
            {"task/001-T001": newer, "task/001-T003": newer},
        )

    def test_existing_branches_are_never_moved(self):
        git(self.root, "commit", "--quiet", "--allow-empty", "-m", "ahead")
        git(self.root, "push", "--quiet", "origin", "HEAD:refs/heads/task/001-T001")
        ahead = git(self.root, "rev-parse", "HEAD")
        git(
            self.root,
            "push",
            "--quiet",
            "origin",
            f"{self.main}:refs/heads/task/001-T003",
        )
        git(self.root, "reset", "--quiet", "--hard", self.main)
        newer = self.publish("- [ ] T001 Open\n- [ ] T003 Next\n- [ ] T004 New\n")
        pushes = self.pushes()
        flow.sync(self.root)
        self.assertEqual(
            self.remote_branches(),
            {
                "task/001-T001": ahead,
                "task/001-T003": self.main,
                "task/001-T004": newer,
            },
        )
        self.assertEqual(len(pushes()), 1)

    def test_rejected_push_is_reported_and_not_retried(self):
        log = self.base / "attempts"
        hook = self.origin / "hooks/pre-receive"
        hook.write_text(
            "#!/bin/sh\ngrep -q refs/heads/ || exit 0\n"
            f'echo attempt >> "{log}"\nexit 1\n'
        )
        hook.chmod(0o755)
        pushes = self.pushes()
        with self.assertRaisesRegex(
            ValueError, "task/001-T001 was rejected; rerun sync"
        ):
            flow.sync(self.root)
        self.assertEqual(log.read_text(), "attempt\n")
        self.assertEqual(len(pushes()), 1)
        self.assertEqual(self.remote_branches(), {})

    def test_invalid_catalog_on_main_pushes_nothing(self):
        for tasks in (
            "- [ ] T001 Open (depends on T009)\n",
            "- [ ] T001 A (depends on T002)\n- [ ] T002 B (depends on T001)\n",
            "- [ ] T001 One\n- [ ] T001 Again\n",
        ):
            with self.subTest(tasks=tasks):
                self.publish(tasks)
                pushes = self.pushes()
                with self.assertRaises(ValueError):
                    flow.sync(self.root)
                self.assertEqual(pushes(), [])
                self.assertEqual(self.remote_branches(), {})

    def test_invalid_or_linked_config_on_main_pushes_nothing(self):
        target = self.root / config.PATH
        for case in ("invalid", "link"):
            with self.subTest(case=case):
                git(self.root, "reset", "--quiet", "--hard", self.main)
                target.parent.mkdir(exist_ok=True)
                if case == "link":
                    target.symlink_to("../specs/001-demo/spec.md")
                else:
                    target.write_text('{"remote": "-x"}')
                git(self.root, "add", "--force", ".")
                git(self.root, "commit", "--quiet", "-m", case)
                git(self.root, "push", "--quiet", "--force", "origin", "HEAD:main")
                git(self.root, "reset", "--quiet", "--hard", self.main)
                with self.assertRaisesRegex(ValueError, "git-flow.json"):
                    flow.sync(self.root)
                self.assertEqual(self.remote_branches(), {})

    def test_configured_remote_and_main_are_used(self):
        upstream = self.base / "upstream.git"
        git(self.base, "init", "--quiet", "--bare", "-b", "trunk", str(upstream))
        git(self.root, "remote", "add", "upstream", str(upstream))
        git(self.root, "push", "--quiet", "upstream", "HEAD:refs/heads/trunk")
        (self.root / config.PATH).write_text(
            json.dumps({"remote": "upstream", "main": "trunk"})
        )
        flow.sync(self.root)
        rows = git(upstream, "for-each-ref", "--format=%(refname)", "refs/heads/task/")
        self.assertEqual(
            rows.split(), ["refs/heads/task/001-T001", "refs/heads/task/001-T003"]
        )
        self.assertEqual(self.remote_branches(), {})

    def test_unknown_remote_is_refused_before_fetching(self):
        (self.root / config.PATH).write_text('{"remote": "upstream"}')
        git(self.base, "init", "--quiet", "--bare", str(self.root / "upstream"))
        with self.assertRaisesRegex(ValueError, "No Git remote named upstream"):
            flow.sync(self.root)
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow"), "")

    def test_errors_never_print_the_remote_url(self):
        secret = self.base / "user-secret-token.git"
        git(self.root, "remote", "set-url", "origin", str(secret))
        stderr = io.StringIO()
        with (
            patch("git_flow.Path.cwd", return_value=self.root),
            patch("sys.argv", ["git_flow.py", "sync"]),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit),
        ):
            flow.main()
        self.assertIn("git fetch failed", stderr.getvalue())
        self.assertNotIn("secret", stderr.getvalue())
        self.assertNotIn("secret", self.printed())


class GitTests(Repository):
    def test_fetch_uses_a_private_namespace_and_prunes(self):
        repo = Git(self.root)
        self.assertEqual(repo.fetch(), self.main)
        self.assertEqual(
            git(self.root, "rev-parse", "refs/git-flow/origin/heads/main"), self.main
        )
        self.assertEqual(repo.task_branches(), {})
        git(self.root, "push", "--quiet", "origin", "HEAD:refs/heads/task/001-T001")
        git(self.root, "notes", "--ref=git-flow", "add", "-m", "review", "HEAD")
        git(self.root, "push", "--quiet", "origin", "refs/notes/git-flow")
        repo.fetch()
        self.assertEqual(repo.task_branches(), {"task/001-T001": self.main})
        notes = "refs/git-flow/origin/notes/git-flow"
        self.assertTrue(git(self.root, "for-each-ref", notes))
        git(self.root, "push", "--quiet", "origin", ":refs/heads/task/001-T001")
        git(self.root, "push", "--quiet", "origin", ":refs/notes/git-flow")
        repo.fetch()
        self.assertEqual(repo.task_branches(), {})
        self.assertFalse(git(self.root, "for-each-ref", notes))

    def test_snapshot_reads_specs_and_config_from_main(self):
        (self.root / config.PATH).write_text('{"main": "main"}')
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "config")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        sha = git(self.root, "rev-parse", "HEAD")
        (self.root / config.PATH).write_text('{"main": "draft"}')
        with Git(self.root).snapshot() as (specs, text, head):
            self.assertEqual(head, sha)
            self.assertEqual(json.loads(text), {"main": "main"})
            self.assertIn("T001 Open", (specs / "001-demo/tasks.md").read_text())
        self.assertFalse(specs.exists())

    def test_missing_main_fails_without_writing_refs(self):
        with self.assertRaisesRegex(ValueError, "git fetch failed"):
            Git(self.root, main="trunk").fetch()
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow"), "")

    def test_push_refuses_names_outside_task_branches(self):
        repo = Git(self.root)
        for name in ("main", "task/../main", "task/x", "-f"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                repo.push_branch(name, self.main)
        with self.assertRaises(ValueError):
            repo.push_branch("task/001-T001", "HEAD")
        self.assertEqual(self.remote_branches(), {})


class ConfigTests(unittest.TestCase):
    def test_defaults_and_valid_values(self):
        self.assertEqual(config.parse("{}"), config.Config())
        self.assertEqual(
            config.parse(
                '{"remote": "up.stream_1", "main": "release/v1.0", "github": {"project": 3}}'
            ),
            config.Config("up.stream_1", "release/v1.0", 3),
        )

    def test_statuses_default_and_fill_missing_stages(self):
        self.assertEqual(config.parse("{}").statuses, DEFAULTS)
        self.assertEqual(config.parse('{"statuses": {}}').statuses, DEFAULTS)
        partial = config.parse('{"statuses": {"review": "In Review"}}').statuses
        self.assertEqual(partial, dict(DEFAULTS, review="In Review"))
        self.assertEqual(list(partial), list(DEFAULTS))
        shared = {
            "backlog": "Todo",
            "progress": "Doing",
            "review": "Doing",
            "ready": "x" * 50,
            "done": "Fertig ✓",
        }
        text = json.dumps({"statuses": shared})
        self.assertEqual(config.parse(text).statuses, shared)

    def test_invalid_statuses_are_refused(self):
        for value in (
            [],
            "Doing",
            None,
            {"other": "Doing"},
            {"Review": "Doing"},
            {"review": ""},
            {"review": "x" * 51},
            {"review": 1},
            {"review": None},
            {"review": ["Doing"]},
            {"review": "In\nReview"},
            {"review": "Tab\there"},
            {"review": "Null\u0000"},
            {"review": "Delete\u007f"},
            {"review": "Next\u0085line"},
            {"review": "Line\u2028break"},
            {"review": " Doing"},
            {"review": "Doing "},
        ):
            text = json.dumps({"statuses": value})
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "git-flow.json"),
            ):
                config.parse(text)

    def test_invalid_values_are_refused(self):
        for text in (
            "nope",
            "[]",
            '{"remote": "-x"}',
            '{"remote": "a b"}',
            '{"remote": "a..b"}',
            '{"remote": ""}',
            '{"remote": 1}',
            '{"main": "a..b"}',
            '{"main": "-main"}',
            '{"main": "a//b"}',
            '{"main": "main/"}',
            '{"main": "main.lock"}',
            '{"main": "a/.b"}',
            '{"main": "@{x}"}',
            '{"other": 1}',
            '{"github": true}',
            '{"github": {"project": true}}',
            '{"github": {"project": 0}}',
            '{"github": {"project": "3"}}',
            '{"github": {"project": 3, "extra": 1}}',
        ):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, "git-flow.json"),
            ):
                config.parse(text)

    def test_load_reads_the_working_tree_and_refuses_links(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / ".specify").mkdir()
        self.assertEqual(config.load(root), config.Config())
        (root / "real.json").write_text('{"remote": "upstream"}')
        (root / config.PATH).symlink_to(root / "real.json")
        with self.assertRaisesRegex(ValueError, "git-flow.json"):
            config.load(root)
        (root / config.PATH).unlink()
        (root / config.PATH).write_text('{"remote": "upstream"}')
        self.assertEqual(config.load(root).remote, "upstream")
