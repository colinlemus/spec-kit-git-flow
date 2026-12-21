import hashlib
import os
import re
import subprocess
import sys
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from spec_kit_git_flow import config
from tools import ci

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40
GOOD = b"verified wheel"
NOTE = "ci/local: success · 5 tests passed with specify 1.0.13"
RUN = subprocess.run
LOAD = config.load
MANIFEST = 'schema_version: "1.0"\nextension:\n  id: demo\n  version: "{}"\n'
SHIPPED = "/*\n!extension.yml\n!pkg/\npkg/?*\n!pkg/*.py\n"


def gitlab_client(test, client):
    module = ModuleType("spec_kit_git_flow.gitlab.client")
    module.Client = Mock(return_value=client)
    test.enterContext(
        patch.dict(sys.modules, {"spec_kit_git_flow.gitlab.client": module})
    )
    return module.Client


def gitlab_settings(test, board=5):
    load = LOAD
    test.enterContext(
        patch(
            "tools.ci.config.load",
            side_effect=lambda root: SimpleNamespace(
                **{**asdict(load(root)), "gitlab": {"board": board}}
            ),
        )
    )


def git(cwd, *args):
    return RUN(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class Response:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.data


class CITests(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "XDG_CACHE_HOME": str(self.cache),
                    "GH_TOKEN": "secret-token",
                    "GITHUB_TOKEN": "secret-token",
                    "OPENAI_API_KEY": "secret-token",
                },
            )
        )
        self.enterContext(patch.object(ci, "DIGEST", hashlib.sha256(GOOD).hexdigest()))
        self.download = self.enterContext(
            patch("tools.ci.urllib.request.urlopen", return_value=Response(GOOD))
        )
        self.client = Mock()
        self.make = self.enterContext(
            patch("tools.ci.Client", return_value=self.client)
        )
        self.output = self.enterContext(patch("builtins.print"))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".specify").mkdir()
        self.settings('{"github": {"project": 1}}')
        self.enterContext(patch.object(ci, "ROOT", self.root))
        self.dirty = ""
        self.branch = "task/007-T002"
        self.remote = SHA
        self.origin = "git@github.com:demo/tools.git"
        self.suite = (0, "Ran 5 tests in 0.1s\n\nOK\n")
        self.notes = ""
        self.pushed = 0
        self.noted = 0
        self.calls = []
        self.added = None
        self.removed = 0
        self.release = self.enterContext(patch.object(ci, "release"))
        self.enterContext(patch("tools.ci.subprocess.run", side_effect=self.fake_run))

    def settings(self, text):
        path = self.root / ".specify/git-flow.json"
        path.unlink(missing_ok=True)
        if text is not None:
            path.write_text(text)

    def fake_run(self, args, **kwargs):
        args = [str(a) for a in args]
        self.calls.append((args, kwargs))
        out, code = "", 0
        if args[0] == "git":
            command = args[1]
            if command == "status":
                out = self.dirty
            elif command == "symbolic-ref":
                out, code = (self.branch, 0) if self.branch else ("", 1)
            elif args[1:] == ["rev-parse", "HEAD"]:
                out = SHA
            elif args[1:] == ["rev-parse", "FETCH_HEAD"]:
                out = self.remote
            elif command == "rev-parse":
                out = "c" * 40
            elif command == "remote":
                out, code = (self.origin, 0) if self.origin else ("", 2)
            elif command == "fetch" and args[-1].startswith("refs/heads/"):
                code = 0 if self.remote else 128
            elif command == "ls-remote":
                out = self.notes
            elif command == "push":
                code = self.pushed
            elif command == "notes":
                code = self.noted
            elif args[1:3] == ["worktree", "add"] and self.added:
                raise self.added
            elif args[1:3] == ["worktree", "remove"]:
                code = self.removed
        elif args[-1] == "--version":
            out = "specify 1.0.13\n"
        elif "unittest" in args:
            if isinstance(self.suite, BaseException):
                raise self.suite
            code, out = self.suite
        return subprocess.CompletedProcess(args, code, out, "")

    def statuses(self):
        return [c.args[2]["state"] for c in self.client.rest.call_args_list]

    def ran(self, word):
        return [args for args, _ in self.calls if word in args]

    def printed(self):
        return "\n".join(str(c.args) for c in self.output.call_args_list)

    def recorded(self):
        (notes,) = self.ran("notes")
        self.assertEqual(notes[-3:], ["-m", notes[-2], SHA])
        temp = notes[2].removeprefix("--ref=")
        self.assertRegex(temp, r"^refs/notes/ci-local-[0-9]+$")
        (push,) = self.ran("push")
        self.assertEqual(push[-1], f"{temp}:refs/notes/ci")
        self.assertIn("--no-follow-tags", push)
        self.assertIn("--no-recurse-submodules", push)
        self.assertEqual(self.ran("update-ref")[-1][-1], temp)
        return notes[-2], push

    def test_success_records_status_and_scrubs_credentials(self):
        self.assertEqual(ci.main([]), 0)
        self.assertEqual(self.recorded()[0], NOTE)
        self.assertEqual(self.statuses(), ["pending", "success"])
        method, path, body = self.client.rest.call_args.args
        self.assertEqual((method, path), ("POST", f"/statuses/{SHA}"))
        self.assertEqual(body["context"], "ci/local")
        self.assertEqual(body["description"], "5 tests passed with specify 1.0.13")
        ((_args, kwargs),) = [c for c in self.calls if "unittest" in c[0]]
        env = kwargs["env"]
        self.assertFalse(
            {"GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "XDG_CACHE_HOME"} & set(env)
        )
        self.assertNotEqual(env["HOME"], os.environ.get("HOME"))
        self.assertTrue(env["SPECIFY_TEST_CLI"].endswith("/cli/bin/specify"))
        worktree = self.ran("worktree")
        self.assertEqual(worktree[0][1:3], ["worktree", "add"])
        self.assertIn("--detach", worktree[0])
        self.assertEqual(worktree[0][-1], SHA)
        self.assertEqual(worktree[1][1:3], ["worktree", "remove"])
        self.assertEqual(str(kwargs["cwd"]), worktree[0][-2])
        self.release.assert_called_once_with("origin", SHA)
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_dependencies_install_only_from_the_hashed_lock(self):
        self.assertEqual(ci.main([]), 0)
        (venv,) = [(a, k) for a, k in self.calls if "venv" in a]
        (pip,) = [(a, k) for a, k in self.calls if "pip" in a]
        for args, kwargs in (venv, pip):
            self.assertEqual(args[1:3], ["-I", "-m"])
            self.assertNotEqual(Path(kwargs["cwd"]), self.root)
            self.assertNotIn("XDG_CACHE_HOME", kwargs["env"])
        args = pip[0]
        for flag in ("--require-hashes", "--only-binary=:all:", "--no-deps"):
            self.assertIn(flag, args)
        locks = [args[i + 1] for i, a in enumerate(args) if a == "-r"]
        self.assertEqual(locks[0], str(self.root / "tools/specify-requirements.txt"))
        self.assertEqual(len(locks), 2)
        self.assertNotIn(ci.WHEEL, [Path(a).name for a in args])

    def test_verified_wheel_is_pinned_by_digest_for_pip(self):
        texts = []

        def capture(args, **kwargs):
            if "pip" in [str(a) for a in args]:
                lock = [str(a) for a in args][-1]
                texts.append(Path(lock).read_text())
            return self.fake_run(args, **kwargs)

        with patch("tools.ci.subprocess.run", side_effect=capture):
            self.assertEqual(ci.main([]), 0)
        (text,) = texts
        self.assertRegex(
            text.strip(),
            rf"^file:///\S+/{re.escape(ci.WHEEL)} --hash=sha256:{ci.DIGEST}$",
        )

    def test_lock_pins_the_whole_closure_with_hashes(self):
        text = (ROOT / "tools/specify-requirements.txt").read_text()
        blocks = re.split(r"\n(?=\S)", text.strip())
        names = set()
        for block in blocks:
            head, *hashes = [line.strip(" \\") for line in block.splitlines()]
            name, version = head.split("==")
            self.assertRegex(name, r"^[a-z0-9-]+$")
            self.assertRegex(version, r"^[0-9][0-9a-z.]*$")
            self.assertTrue(hashes, name)
            for line in hashes:
                self.assertRegex(line, r"^--hash=sha256:[0-9a-f]{64}$")
            names.add(name)
        self.assertEqual(len(names), len(blocks))
        self.assertLessEqual(
            {
                "click",
                "colorama",
                "json5",
                "packaging",
                "pathspec",
                "pyyaml",
                "readchar",
                "rich",
                "typer",
            },
            names,
        )
        self.assertNotIn("specify-cli", names)

    def test_failed_status_post_still_records_the_note(self):
        for failures in (
            [RuntimeError("secret-token refused"), None],
            [None, OSError("secret-token gone")],
        ):
            with self.subTest(failures=failures):
                self.client.rest.reset_mock()
                self.output.reset_mock()
                self.calls.clear()
                self.client.rest.side_effect = failures
                self.assertEqual(ci.main([]), 0)
                self.assertEqual(self.recorded()[0], NOTE)
                self.assertTrue(self.ran("unittest"))
                self.assertIn("warning", self.printed())
                self.assertNotIn("secret", self.printed())

    def test_released_version_with_other_shipped_files_is_refused(self):
        self.release.side_effect = ci.CIError(
            "v1.1.0 already tags other shipped files; bump the version in extension.yml"
        )
        self.assertEqual(ci.main([]), 1)
        self.assertIn("bump the version in extension.yml", self.printed())
        self.client.rest.assert_not_called()
        self.assertFalse(self.ran("worktree") or self.ran("notes"))
        self.download.assert_not_called()

    def test_interrupted_worktree_add_is_removed(self):
        for removed in (0, 128):
            with self.subTest(removed=removed):
                self.calls.clear()
                self.added = subprocess.TimeoutExpired("git", 120)
                self.removed = removed
                self.assertEqual(ci.main([]), 1)
                worktree = self.ran("worktree")
                source = worktree[0][-2]
                self.assertEqual(
                    worktree[1][1:],
                    ["worktree", "remove", "--force", "--force", source],
                )
                if removed:
                    self.assertEqual(worktree[2][1:], ["worktree", "unlock", source])
                    self.assertEqual(worktree[3][1:], ["worktree", "prune"])
                else:
                    self.assertEqual(len(worktree), 2)
                self.assertFalse(self.ran("unittest"))
                self.assertTrue(self.recorded()[0].startswith("ci/local: failure · "))

    def test_unsafe_revisions_are_refused_before_any_status(self):
        for field, value in (
            ("dirty", " M flow.py"),
            ("branch", ""),
            ("remote", ""),
            ("remote", "b" * 40),
            ("origin", ""),
        ):
            with self.subTest(field=field, value=value):
                self.setUp()
                setattr(self, field, value)
                self.assertEqual(ci.main([]), 1)
                self.client.rest.assert_not_called()
                self.assertFalse(self.ran("worktree"))
                self.assertFalse(self.ran("notes"))
                self.download.assert_not_called()

    def test_existing_remote_notes_are_leased(self):
        self.notes = f"{'d' * 40}\trefs/notes/ci\n"
        self.assertEqual(ci.main([]), 0)
        _text, push = self.recorded()
        self.assertIn(f"--force-with-lease=refs/notes/ci:{'c' * 40}", push)
        (fetch,) = [a for a in self.ran("fetch") if a[-1].startswith("+refs/notes")]
        self.assertEqual(fetch[-1], f"+refs/notes/ci:{push[-1].split(':')[0]}")

    def test_missing_identity_reports_clear_error_and_pushes_nothing(self):
        self.noted = 128
        self.assertEqual(ci.main([]), 1)
        self.assertFalse(self.ran("push"))
        (notes,) = self.ran("notes")
        self.assertEqual(self.ran("update-ref")[-1][-1], notes[2][len("--ref=") :])
        self.assertIn("user.name and user.email", self.printed())

    def test_github_status_only_with_github_host_on_github(self):
        for text, origin, legacy, posted in (
            ('{"github": {"project": 1}}', self.origin, False, True),
            (None, self.origin, True, True),
            (None, self.origin, False, False),
            ('{"remote": "origin"}', self.origin, False, False),
            (
                '{"github": {"project": 1}}',
                "https://example.com/demo/tools",
                False,
                False,
            ),
        ):
            with self.subTest(text=text, origin=origin, legacy=legacy):
                self.client.rest.reset_mock()
                self.make.reset_mock()
                self.calls.clear()
                self.settings(text)
                legacy_path = self.root / ".specify/github-flow.json"
                legacy_path.unlink(missing_ok=True)
                if legacy:
                    legacy_path.write_text('{"project": 1}\n')
                self.origin = origin
                self.assertEqual(ci.main([]), 0)
                self.assertEqual(self.recorded()[0], NOTE)
                self.assertEqual(bool(self.make.called), posted)
                self.assertEqual(
                    self.statuses(), ["pending", "success"] if posted else []
                )
                if posted:
                    self.make.assert_called_once_with("demo/tools")

    def gitlab(self):
        gitlab_settings(self)
        self.lab = Mock()
        self.settings('{"remote": "origin"}')
        self.origin = "git@gitlab.example.com:group/sub/tools.git"
        return gitlab_client(self, self.lab)

    def posted(self):
        return [c.args for c in self.lab.post.call_args_list]

    def test_gitlab_host_posts_pending_then_result(self):
        for suite, code, state, description in (
            (self.suite, 0, "success", "5 tests passed with specify 1.0.13"),
            (
                (1, "Ran 5 tests\n\nFAILED (failures=1)\n"),
                1,
                "failed",
                "The offline suite failed or skipped tests",
            ),
        ):
            with self.subTest(state=state):
                self.setUp()
                make = self.gitlab()
                self.suite = suite
                self.assertEqual(ci.main([]), code)
                make.assert_called_once_with("gitlab.example.com", "group/sub/tools")
                self.lab.require_maintainer.assert_called_once_with()
                self.assertEqual(
                    self.posted(),
                    [
                        (
                            f"statuses/{SHA}",
                            {
                                "state": "pending",
                                "name": "ci/local",
                                "description": "Running the offline suite",
                            },
                        ),
                        (
                            f"statuses/{SHA}",
                            {
                                "state": state,
                                "name": "ci/local",
                                "description": description,
                            },
                        ),
                    ],
                )
                self.make.assert_not_called()
                self.client.rest.assert_not_called()
                self.assertTrue(
                    self.recorded()[0].startswith(
                        f"ci/local: {'success' if code == 0 else 'failure'} · "
                    )
                )

    def test_gitlab_post_failure_warns_and_still_records_the_note(self):
        for failures in (
            [RuntimeError("secret-token refused"), None],
            [None, OSError("secret-token gone")],
            [ValueError("secret-token bad"), ValueError("secret-token bad")],
        ):
            with self.subTest(failures=failures):
                self.setUp()
                self.gitlab()
                self.lab.post.side_effect = failures
                self.assertEqual(ci.main([]), 0)
                self.assertEqual(self.recorded()[0], NOTE)
                self.assertEqual(len(self.posted()), 2)
                self.assertIn(
                    "ci: warning: could not post the ci/local", self.printed()
                )
                self.assertNotIn("secret", self.printed())
                self.assertNotIn("gitlab.example.com", self.printed())

    def test_gitlab_access_or_client_failure_posts_nothing_and_records_note(self):
        for where in ("require", "client"):
            with self.subTest(where=where):
                self.setUp()
                make = self.gitlab()
                error = RuntimeError("secret-token stderr")
                if where == "require":
                    self.lab.require_maintainer.side_effect = error
                else:
                    make.side_effect = error
                self.assertEqual(ci.main([]), 0)
                self.assertEqual(self.recorded()[0], NOTE)
                self.lab.post.assert_not_called()
                self.assertIn("ci: warning: ", self.printed())
                self.assertNotIn("secret", self.printed())

    def test_gitlab_invalid_remote_warns_without_posting(self):
        for origin in (
            "https://user:secret@gitlab.example.com/group/tools.git",
            "/srv/secret/tools.git",
            "https://gitlab.example.com/tools",
        ):
            with self.subTest(origin=origin):
                self.setUp()
                make = self.gitlab()
                self.origin = origin
                self.assertEqual(ci.main([]), 0)
                self.assertEqual(self.recorded()[0], NOTE)
                make.assert_not_called()
                self.lab.post.assert_not_called()
                self.assertIn("ci: warning: ", self.printed())
                self.assertNotIn("secret", self.printed())
                self.assertNotIn("gitlab.example.com", self.printed())

    def test_gitlab_host_never_posts_to_github(self):
        self.gitlab()
        (self.root / ".specify/github-flow.json").write_text('{"project": 1}\n')
        self.origin = "git@github.com:demo/tools.git"
        self.assertEqual(ci.main([]), 0)
        self.make.assert_not_called()
        self.client.rest.assert_not_called()
        self.assertEqual(len(self.posted()), 2)

    def test_github_host_never_imports_the_gitlab_client(self):
        make = gitlab_client(self, Mock())
        self.assertEqual(ci.main([]), 0)
        make.assert_not_called()
        self.assertEqual(self.statuses(), ["pending", "success"])

    def test_bad_digest_fails_before_anything_runs(self):
        self.download.return_value = Response(b"tampered")
        self.assertEqual(ci.main([]), 1)
        self.assertEqual(self.statuses(), ["pending", "failure"])
        self.assertFalse(
            self.ran("venv") or self.ran("install") or self.ran("unittest")
        )
        self.assertFalse(any(self.cache.rglob("*.whl")))

    def test_cached_wheel_is_verified_again(self):
        self.assertEqual(ci.main([]), 0)
        (cached,) = self.cache.rglob("*.whl")
        self.download.reset_mock()
        self.assertEqual(ci.main([]), 0)
        self.download.assert_not_called()
        cached.write_bytes(b"tampered")
        self.assertEqual(ci.main([]), 1)
        self.assertEqual(self.statuses()[-1], "failure")
        self.assertFalse(cached.exists())

    def test_failing_skipping_or_crashing_suites_record_failure(self):
        for suite in (
            (1, "Ran 5 tests\n\nFAILED (failures=1)\n"),
            (0, "Ran 5 tests\n\nOK (skipped=1)\n"),
            subprocess.TimeoutExpired("unittest", 900),
        ):
            with self.subTest(suite=suite):
                self.client.rest.reset_mock()
                self.calls.clear()
                self.suite = suite
                self.assertEqual(ci.main([]), 1)
                self.assertEqual(self.statuses(), ["pending", "failure"])
                self.assertEqual(self.ran("worktree")[-1][2], "remove")
                self.assertTrue(self.recorded()[0].startswith("ci/local: failure · "))


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.bare = self.base / "secret-remote.git"
        git(self.base, "init", "--quiet", "--bare", "-b", "main", str(self.bare))
        git(self.bare, "config", "core.hooksPath", str(self.bare / "hooks"))
        self.root = self.base / "work"
        git(self.base, "clone", "--quiet", "-o", "forge", str(self.bare), "work")
        for key, value in (
            ("user.name", "t"),
            ("user.email", "t@example.com"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(self.root / ".git/hooks")),
        ):
            git(self.root, "config", key, value)
        (self.root / ".specify").mkdir()
        (self.root / "extension.yml").write_text(MANIFEST.format("1.0.0"))
        self.sha = self.commit('{"remote": "forge"}\n')
        self.output = self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(ci, "ROOT", self.root))
        self.enterContext(
            patch("tools.ci.Client", side_effect=AssertionError("GitHub client"))
        )
        self.result = (True, "3 tests passed with specify 1.0.13")
        self.enterContext(patch.object(ci, "suite", side_effect=lambda *a: self.result))
        self.run = self.enterContext(
            patch("tools.ci.subprocess.run", wraps=subprocess.run)
        )

    def commit(self, settings):
        (self.root / ".specify/git-flow.json").write_text(settings)
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "--allow-empty", "-m", "work")
        git(self.root, "push", "--quiet", "forge", "HEAD:refs/heads/task/008-T006")
        git(self.root, "checkout", "--quiet", "-B", "task/008-T006")
        return git(self.root, "rev-parse", "HEAD")

    def remote_note(self, sha):
        return git(self.bare, "notes", "--ref=ci", "show", sha)

    def remote_notes(self):
        return git(self.bare, "notes", "--ref=ci", "list").splitlines()

    def printed(self):
        return "\n".join(str(c.args) for c in self.output.call_args_list)

    def pushes(self):
        return [c.args[0] for c in self.run.call_args_list if c.args[0][1] == "push"]

    def clean(self):
        self.assertFalse(
            git(self.root, "for-each-ref", "--format=%(refname)", "refs/notes/")
        )
        self.assertFalse(
            git(self.root, "for-each-ref", "--format=%(refname)", "refs/ci-local/")
        )
        self.assertNotIn("secret", self.printed())

    def test_plain_remote_records_note_on_exact_commit(self):
        self.assertEqual(ci.main([]), 0)
        self.assertEqual(
            self.remote_note(self.sha),
            "ci/local: success · 3 tests passed with specify 1.0.13",
        )
        self.assertEqual(len(self.remote_notes()), 1)
        self.assertIn(
            "ci/local: success · 3 tests passed with specify 1.0.13", self.printed()
        )
        self.clean()

    def test_rerun_replaces_note(self):
        self.assertEqual(ci.main([]), 0)
        self.result = (False, "The offline suite failed or skipped tests")
        self.assertEqual(ci.main([]), 1)
        self.assertEqual(
            self.remote_note(self.sha),
            "ci/local: failure · The offline suite failed or skipped tests",
        )
        self.assertEqual(len(self.remote_notes()), 1)
        self.clean()

    def test_notes_for_other_commits_are_preserved(self):
        other = self.base / "other"
        git(self.base, "clone", "--quiet", str(self.bare), "other")
        for key, value in (("user.name", "o"), ("user.email", "o@example.com")):
            git(other, "config", key, value)
        git(other, "fetch", "--quiet", "origin", "task/008-T006")
        git(other, "checkout", "--quiet", "FETCH_HEAD")
        git(other, "commit", "--quiet", "--allow-empty", "-m", "other")
        elsewhere = git(other, "rev-parse", "HEAD")
        git(other, "push", "--quiet", "origin", "HEAD:refs/heads/other")
        git(other, "notes", "--ref=ci", "add", "-m", "ci/local: success · 1", elsewhere)
        git(other, "push", "--quiet", "origin", "refs/notes/ci")
        self.assertEqual(ci.main([]), 0)
        self.assertEqual(self.remote_note(elsewhere), "ci/local: success · 1")
        self.assertTrue(self.remote_note(self.sha).startswith("ci/local: success"))
        self.assertEqual(len(self.remote_notes()), 2)
        self.clean()

    def test_github_host_on_plain_remote_posts_no_status(self):
        self.sha = self.commit('{"remote": "forge", "github": {"project": 1}}\n')
        self.assertEqual(ci.main([]), 0)
        self.assertTrue(self.remote_note(self.sha).startswith("ci/local: success"))
        self.clean()

    def test_gitlab_host_on_plain_remote_warns_and_records_note(self):
        gitlab_settings(self)
        make = gitlab_client(self, Mock())
        self.assertEqual(ci.main([]), 0)
        make.assert_not_called()
        self.assertTrue(self.remote_note(self.sha).startswith("ci/local: success"))
        self.assertIn("ci: warning: ", self.printed())
        self.clean()

    def test_rejected_notes_push_fails_without_retry(self):
        hook = self.bare / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\necho secret refused >&2\nexit 1\n")
        hook.chmod(0o755)
        self.assertEqual(ci.main([]), 1)
        self.assertEqual(len(self.pushes()), 1)
        self.assertFalse(
            git(self.bare, "for-each-ref", "--format=%(refname)", "refs/notes/")
        )
        self.assertIn("rejected", self.printed())
        self.clean()

    def test_concurrent_notes_update_is_not_clobbered(self):
        def racing(args, **kwargs):
            if args[:2] == ["git", "push"] and "refs/notes/ci" in args[-1]:
                RUN(
                    ["git", "update-ref", "refs/notes/ci", self.sha],
                    cwd=self.bare,
                    check=True,
                )
            return RUN(args, **kwargs)

        self.run.side_effect = racing
        self.assertEqual(ci.main([]), 1)
        self.assertEqual(len(self.pushes()), 1)
        self.assertEqual(git(self.bare, "rev-parse", "refs/notes/ci"), self.sha)
        self.clean()


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.bare = self.base / "secret-remote.git"
        git(self.base, "init", "--quiet", "--bare", "-b", "main", str(self.bare))
        self.root = self.clone("work")
        self.write(
            {
                "extension.yml": MANIFEST.format("1.0.0"),
                ".extensionignore": SHIPPED,
                "pkg/flow.py": "one\n",
                "pkg/data.json": "{}\n",
                "tests/test_flow.py": "one\n",
            }
        )
        self.tagged = self.commit("release")
        git(self.root, "tag", "-a", "-m", "release", "v1.0.0")
        git(self.root, "push", "--quiet", "origin", "main", "v1.0.0")
        self.enterContext(patch.object(ci, "ROOT", self.root))
        self.output = self.enterContext(patch("builtins.print"))

    def clone(self, name):
        git(self.base, "clone", "--quiet", str(self.bare), name)
        path = self.base / name
        for key, value in (
            ("user.name", "t"),
            ("user.email", "t@example.com"),
            ("commit.gpgsign", "false"),
            ("tag.gpgsign", "false"),
        ):
            git(path, "config", key, value)
        return path

    def write(self, files, root=None):
        for name, text in files.items():
            path = (root or self.root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, message, root=None):
        git(root or self.root, "add", "-A")
        git(root or self.root, "commit", "--quiet", "--allow-empty", "-m", message)
        return git(root or self.root, "rev-parse", "HEAD")

    def check(self, sha=None):
        return ci.release("origin", sha or git(self.root, "rev-parse", "HEAD"))

    def refused(self, sha=None):
        with self.assertRaises(ci.CIError) as caught:
            self.check(sha)
        message = str(caught.exception)
        self.assertIn("v1.0.0", message)
        self.assertIn("bump the version in extension.yml", message)
        self.assertNotIn("secret", message)
        return message

    def leftovers(self):
        return git(self.root, "for-each-ref", "--format=%(refname)", "refs/ci-local/")

    def test_tagged_commit_and_unshipped_changes_pass(self):
        self.assertIsNone(self.check(self.tagged))
        self.write(
            {
                "tests/test_flow.py": "two\n",
                "pkg/data.json": "[]\n",
                "README.notes": "x\n",
                ".extensionignore": SHIPPED + "# reviewed\n",
            }
        )
        self.assertIsNone(self.check(self.commit("tests only")))
        self.assertFalse(self.leftovers())

    def test_shipped_change_under_released_version_is_refused(self):
        for files in (
            {"pkg/flow.py": "two\n"},
            {"pkg/new.py": "new\n"},
            {".extensionignore": SHIPPED + "!tests/\n"},
        ):
            with self.subTest(files=files):
                git(self.root, "reset", "--quiet", "--hard", self.tagged)
                git(self.root, "clean", "-fdq")
                self.write(files)
                self.refused(self.commit("shipped"))
        git(self.root, "rm", "--quiet", "pkg/flow.py")
        self.refused(self.commit("removed"))

    def test_bumped_version_passes(self):
        self.write({"pkg/flow.py": "two\n", "extension.yml": MANIFEST.format("1.1.0")})
        self.assertIsNone(self.check(self.commit("bump")))
        self.assertFalse(self.leftovers())

    def test_local_only_tag_is_checked(self):
        git(self.root, "push", "--quiet", "origin", ":refs/tags/v1.0.0")
        self.write({"pkg/flow.py": "two\n"})
        self.refused(self.commit("shipped"))

    def test_remote_tag_at_unknown_commit_is_fetched_privately(self):
        git(self.root, "tag", "-d", "v1.0.0")
        git(self.root, "push", "--quiet", "origin", ":refs/tags/v1.0.0")
        other = self.clone("other")
        self.write({"pkg/flow.py": "elsewhere\n"}, other)
        self.commit("elsewhere", other)
        git(other, "tag", "-a", "-m", "other", "v1.0.0")
        git(other, "push", "--quiet", "origin", "v1.0.0")
        self.refused()
        self.assertFalse(self.leftovers())
        self.assertFalse(git(self.root, "tag", "--list"))
        self.assertNotIn("secret", str(self.output.call_args_list))

    def test_unreadable_remote_or_manifest_is_refused(self):
        sha = git(self.root, "rev-parse", "HEAD")
        with self.assertRaises(ci.CIError) as caught:
            ci.release("missing", sha)
        self.assertNotIn("secret", str(caught.exception))
        for text in ("extension:\n  id: demo\n", 'version: "1.0.0"\n'):
            with self.subTest(text=text):
                self.write({"extension.yml": text})
                with self.assertRaises(ci.CIError) as caught:
                    self.check(self.commit("manifest"))
                self.assertIn("extension.yml", str(caught.exception))
