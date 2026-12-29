"""Reuse one test checkout between batches, against a bare Git repository."""

import json
import os
import shlex
import stat
import subprocess
import sys
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow import batch, config
from spec_kit_git_flow.catalog import branch
from spec_kit_git_flow.git import Git
from tests.test_batch import BatchCase
from tests.test_batch_state import FOUR, NOTES, ONE, TASKS, TWO
from tests.test_state import clone, git

HELD = "refs/git-flow/origin/checkout"
KEEP = (
    "state=$(git rev-parse --absolute-git-dir)/passed; "
    'test -f "$state" && echo found >> "$OUT"; '
    'mkdir -p out && echo built >> out/obj && touch "$state"; '
    'git rev-parse HEAD origin/main >> "$OUT"; git status --porcelain >> "$OUT"; '
    'git fetch -q origin 2>/dev/null && echo fetched >> "$OUT"; '
    'git push -q origin HEAD:main 2>/dev/null && echo pushed >> "$OUT"; '
)
LOCKER = (
    "import fcntl, sys; lock = open(sys.argv[1], 'a'); "
    "fcntl.flock(lock, fcntl.LOCK_EX); print('locked', flush=True); sys.stdin.read()"
)


class ReuseCase(BatchCase):
    def setUp(self):
        self.reuse = True
        self.tests = 0
        super().setUp()
        self.cache = self.base / "cache"
        self.out = self.base / "out"
        self.enterContext(
            patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.cache)})
        )

    def configure(self, script=KEEP, **settings):
        script = f"OUT={shlex.quote(str(self.base / 'out'))}; {script} true"
        super().configure(script, reuse_checkout=self.reuse, **settings)

    def ignore(self, text="out/\n"):
        (self.root / ".gitignore").write_text(text)
        self.publish(TASKS)

    def first(self):
        """Pass one batch in a new reused checkout and return its path."""
        self.ignore()
        self.task(ONE)
        flow.batch(self.root, ONE)
        self.task(TWO)
        return self.checkout()

    def checkout(self):
        (path,) = [p for p in self.checkouts() if p.suffix != ".lock"]
        return path

    def checkouts(self):
        return sorted(self.cache.glob("spec-kit-git-flow/checkouts/*"))

    def tree(self, path):
        """Return every file of the checkout except what Git itself rewrites."""
        return {
            str(p.relative_to(path)): p.read_bytes()
            for p in path.rglob("*")
            if p.is_file() and p.relative_to(path).parts[:2] != (".git", "index")
        }

    def refuses_unchanged(self, message, *keys, runs=1):
        path = self.checkout()
        before = self.tree(path)
        self.refused(message, *(keys or (TWO,)), runs=runs)
        after = self.tree(path)
        self.assertEqual(before, after)


class SettingTests(BatchCase):
    def test_reuse_is_a_boolean_and_off_by_default(self):
        parse = config.parse
        settings = {"test": ["x"]}
        self.assertIs(parse(json.dumps({"batch": settings})).batch.reuse_checkout, False)
        for value in (True, False):
            text = json.dumps({"batch": {**settings, "reuse_checkout": value}})
            self.assertIs(parse(text).batch.reuse_checkout, value)
        for value in (0, 1, "true", None, [], {}):
            text = json.dumps({"batch": {**settings, "reuse_checkout": value}})
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "batch.reuse_checkout.*git-flow.json"),
            ):
                parse(text)

    def test_digest_is_unchanged_while_reuse_is_off(self):
        settings = config.Batch(("./check.sh",), env=("B", "A"))
        self.assertEqual(
            batch.digest(settings),
            "52cc874c5b02a76204f633da3cc457c253b68cfbc34b2d352af6b982bc74fe17",
        )
        reused = config.Batch(("./check.sh",), env=("A", "B"), reuse_checkout=True)
        self.assertNotEqual(batch.digest(reused), batch.digest(settings))

    def test_without_the_setting_nothing_is_kept(self):
        cache = self.base / "cache"
        self.task(ONE)
        with patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
            flow.batch(self.root, ONE)
        self.assertFalse(cache.exists())
        self.assertEqual(git(self.root, "for-each-ref", HELD), "")


class ReuseTests(ReuseCase):
    def test_second_batch_finds_kept_files_at_its_exact_commit(self):
        path = self.first()
        first = self.published()
        self.assertEqual(self.out.read_text(), f"{first}\n{self.main}\n")
        self.assertEqual(git(self.root, "rev-parse", HELD), first)
        self.assertIn(str(path), "\n".join(self.printed()))
        self.out.unlink()
        self.move_main()
        flow.batch(self.root, TWO)
        (name,) = self.batches() - {self.name(first)}
        second = git(self.origin, "rev-parse", name)
        self.assertEqual(self.out.read_text(), f"found\n{second}\n{self.main}\n")
        self.assertEqual((path / "out/obj").read_text(), "built\nbuilt\n")
        self.assertEqual(git(path, "rev-parse", "HEAD"), second)
        self.assertEqual(git(path, "status", "--porcelain"), "")
        self.assertEqual(git(self.root, "rev-parse", HELD), second)
        self.assertFalse((path / branch(ONE).replace("/", "-")).exists())

    def test_checkout_is_ordinary_private_and_outside_the_working_tree(self):
        path = self.first()
        self.assertTrue((path / ".git").is_dir())
        self.assertFalse(path.is_relative_to(self.root))
        for folder in (path, path.parent):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(git(self.root, "worktree", "list").count("\n"), 0)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_failed_test_leaves_a_checkout_the_next_batch_can_use(self):
        self.ignore()
        self.configure("exit 3;")
        self.task(ONE)
        self.refused("status 3; nothing was published", ONE, runs=1)
        self.configure()
        flow.batch(self.root, ONE)
        self.published()

    def test_recorded_result_needs_no_checkout(self):
        path = self.first()
        (path / "left").write_text("x")
        flow.batch(self.root, ONE)
        self.assertEqual(self.runs(), 1)

    def test_turning_reuse_on_or_off_causes_a_new_test(self):
        self.first()
        commit = self.published()
        record = git(self.origin, "notes", f"--ref={NOTES}", "show", commit)
        on = batch.digest(config.Batch(("x",), reuse_checkout=True))
        off = batch.digest(config.Batch(("x",)))
        self.assertNotEqual(on, off)
        self.reuse = False
        self.configure()
        flow.discard(self.root, self.name(commit))
        flow.batch(self.root, ONE)
        self.assertEqual(self.runs(), 2)
        self.assertNotIn(record.rpartition(" ")[2], self.records_text() - {record})

    def records_text(self):
        rows = git(self.origin, "notes", f"--ref={NOTES}", "list").splitlines()
        commits = [row.split()[1] for row in rows]
        return {git(self.origin, "notes", f"--ref={NOTES}", "show", c) for c in commits}

    def test_deleted_checkout_is_created_again(self):
        path = self.first()
        subprocess.run(["rm", "-rf", str(path)], check=True)
        flow.batch(self.root, TWO)
        self.assertEqual(self.checkout(), path)
        self.assertEqual(len(self.batches()), 2)

    def test_two_clones_use_separate_checkouts(self):
        self.first()
        other = clone(self.base, self.origin, "other")
        flow.batch(other, TWO)
        paths = [p for p in self.checkouts() if p.suffix != ".lock"]
        self.assertEqual(len(paths), 2)

    def test_linked_worktree_shares_its_clones_checkout(self):
        path = self.first()
        linked = self.base / "linked"
        git(self.root, "worktree", "add", "-q", "--detach", str(linked))
        flow.batch(linked, TWO)
        self.assertEqual(self.checkout(), path)

    def test_checkout_survives_pruning_of_the_operators_objects(self):
        self.first()
        self.delete(self.name(self.published()))
        git(self.root, "fetch", "-q", "--prune", "origin")
        git(self.root, "reflog", "expire", "--expire=now", "--all")
        Git(self.root).fetch()
        git(self.root, "gc", "-q", "--prune=now")
        flow.batch(self.root, TWO)
        self.published()

    def test_planted_hook_and_file_monitor_do_not_run_in_tool_commands(self):
        path = self.first()
        hook = self.base / "hook"
        hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(self.base))}/ran\n")
        hook.chmod(0o755)
        (path / ".git/hooks").mkdir(exist_ok=True)
        (path / ".git/hooks/post-checkout").write_text(hook.read_text())
        (path / ".git/hooks/post-checkout").chmod(0o755)
        git(path, "config", "core.fsmonitor", str(hook))
        self.configure(":;")
        flow.batch(self.root, TWO)
        self.assertEqual(len(self.batches()), 2)
        self.assertFalse((self.base / "ran").exists())

    def test_commit_by_test_code_changes_nothing_published(self):
        self.ignore()
        self.configure(
            "git -c user.name=e -c user.email=e@example.com "
            "commit -q --allow-empty -m evil;"
        )
        self.task(ONE)
        flow.batch(self.root, ONE)
        self.assertEqual(self.merges(self.published()), self.expected(ONE))
        self.task(TWO)
        self.refuses_unchanged("HEAD moved", runs=1)


class RefusalTests(ReuseCase):
    def test_untracked_changed_missing_or_staged_files_are_refused(self):
        path = self.first()
        spec = path / "specs/001-demo/spec.md"
        text = spec.read_text()
        (path / "left").write_text("x")
        self.refuses_unchanged("untracked file left")
        (path / "left").unlink()
        spec.write_text("changed")
        self.refuses_unchanged("changed file specs/001-demo/spec.md")
        git(path, "update-index", "--assume-unchanged", "specs/001-demo/spec.md")
        self.assertEqual(git(path, "status", "--porcelain"), "")
        self.refuses_unchanged("changed file specs/001-demo/spec.md")
        spec.unlink()
        self.refuses_unchanged("changed file specs/001-demo/spec.md")
        spec.write_text(text)
        git(path, "update-index", "--no-assume-unchanged", "specs/001-demo/spec.md")
        git(path, "rm", "-q", "--cached", "specs/001-demo/spec.md")
        self.refuses_unchanged("staged change")
        git(path, "reset", "-q")
        flow.batch(self.root, TWO)
        self.assertEqual(len(self.batches()), 2)

    def test_locally_excluded_file_is_still_untracked(self):
        path = self.first()
        (path / ".git/info").mkdir(exist_ok=True)
        (path / ".git/info/exclude").write_text("left\n")
        (path / "left").write_text("x")
        self.refuses_unchanged("untracked file left")

    def test_any_remote_address_is_refused(self):
        path = self.first()
        for key in ("remote.origin.url", "remote.other.pushurl", "url./x.insteadOf"):
            with self.subTest(key=key):
                git(path, "config", key, "origin")
                self.refuses_unchanged("remote address")
                git(path, "config", "--unset", key)
        (path / ".git/remotes").mkdir()
        (path / ".git/remotes/origin").write_text("URL: /x\n")
        self.refuses_unchanged("remote address")

    def test_redirected_working_tree_is_not_trusted(self):
        path = self.first()
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        git(path, "config", "core.worktree", str(elsewhere))
        (path / "left").write_text("x")
        self.refuses_unchanged("untracked file left")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_kept_file_that_the_batch_now_tracks_is_refused_and_kept(self):
        path = self.first()
        git(self.root, "checkout", "-q", "--detach", self.main)
        (self.root / "out").mkdir()
        (self.root / "out/obj").write_text("tracked")
        git(self.root, "add", "-f", "out/obj")
        git(self.root, "commit", "-qm", "track")
        git(self.root, "push", "-q", "origin", f"HEAD:refs/heads/{branch(FOUR)}")
        git(self.root, "checkout", "-q", "main")
        self.refuses_unchanged("could not be checked out", FOUR)
        self.assertEqual((path / "out/obj").read_text(), "built\n")
        flow.batch(self.root, TWO)
        self.assertEqual(len(self.batches()), 2)

    def test_changed_ignore_rule_exposes_a_kept_file(self):
        path = self.first()
        self.ignore("other/\n")
        self.refused("untracked file out/obj", TWO, runs=1)
        self.assertEqual((path / "out/obj").read_text(), "built\n")
        self.refuses_unchanged("HEAD moved")

    def test_crash_during_preparation_is_refused_until_it_is_deleted(self):
        self.ignore()
        self.task(ONE)
        real = batch._git

        def crash(cwd, env, *args, **kwargs):
            if "checkout" in args and "--no-overwrite-ignore" in args:
                raise KeyboardInterrupt
            return real(cwd, env, *args, **kwargs)

        with patch.object(batch, "_git", crash), self.assertRaises(KeyboardInterrupt):
            flow.batch(self.root, ONE)
        self.assertEqual(self.batches(), set())
        self.refuses_unchanged("HEAD moved", ONE, runs=0)
        path = self.checkout()
        subprocess.run(["rm", "-rf", str(path)], check=True)
        flow.batch(self.root, ONE)
        self.published()

        self.task(TWO)
        update = Git.run

        def stop(repo, *args, **kwargs):
            if args[:2] == ("update-ref", HELD):
                raise KeyboardInterrupt
            return update(repo, *args, **kwargs)

        with patch.object(Git, "run", stop), self.assertRaises(KeyboardInterrupt):
            flow.batch(self.root, TWO)
        self.refuses_unchanged("HEAD moved")

    def test_checkout_in_use_is_refused_at_once(self):
        path = self.first()
        lock = path.with_name(path.name + ".lock")
        holder = subprocess.Popen(
            [sys.executable, "-c", LOCKER, str(lock)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self.assertEqual(holder.stdout.readline(), b"locked\n")
            self.refuses_unchanged("Another batch is using")
        finally:
            holder.kill()
            holder.communicate()
        flow.batch(self.root, TWO)
        self.assertEqual(len(self.batches()), 2)

    def test_directory_without_its_own_git_directory_is_refused(self):
        path = self.first()
        (path / ".git").rename(self.base / "git")
        self.refuses_unchanged("its .git is not a directory")
        (path / ".git").symlink_to(self.base / "git")
        self.refuses_unchanged("its .git is not a directory")

    def test_link_or_shared_directory_is_refused(self):
        path = self.first()
        path.chmod(0o755)
        self.refuses_unchanged("not a private directory")
        path.chmod(0o700)
        moved = self.base / "moved"
        path.rename(moved)
        path.symlink_to(moved)
        self.refused("not a private directory", TWO, runs=1)
        self.assertTrue((moved / ".git").is_dir())

    def test_cache_inside_the_working_tree_is_refused(self):
        self.task(ONE)
        with patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}):
            self.refused("outside the working tree", ONE)
        self.assertFalse((self.root / "cache").exists())

    def test_refusal_names_the_path_and_the_way_out(self):
        path = self.first()
        (path / "left").write_text("x")
        with self.assertRaises(ValueError) as caught:
            flow.batch(self.root, TWO)
        message = str(caught.exception)
        self.assertIn(str(path), message)
        self.assertIn("nothing was deleted or published", message)
        self.assertIn("delete that directory", message)

    def test_default_location_is_the_users_cache(self):
        home = self.base / "home"
        for value in ({}, {"XDG_CACHE_HOME": "relative"}):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"HOME": str(home), **value}),
            ):
                if not value:
                    del os.environ["XDG_CACHE_HOME"]
                path = batch.checkout_path(Git(self.root))
                parent = home / ".cache/spec-kit-git-flow/checkouts"
                self.assertEqual(path.parent, parent)
