import hashlib
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tools import ci

SHA = "a" * 40
GOOD = b"verified wheel"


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
        self.enterContext(patch("tools.ci.Client", return_value=self.client))
        self.enterContext(patch("builtins.print"))
        self.dirty = ""
        self.branch = "task/007-T002"
        self.remote = SHA
        self.origin = "git@github.com:demo/tools.git"
        self.suite = (0, "Ran 5 tests in 0.1s\n\nOK\n")
        self.calls = []
        self.enterContext(patch("tools.ci.subprocess.run", side_effect=self.fake_run))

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
            elif command == "remote":
                out = self.origin
            elif command == "fetch":
                code = 0 if self.remote else 128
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

    def test_success_records_status_and_scrubs_credentials(self):
        self.assertEqual(ci.main([]), 0)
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

    def test_unsafe_revisions_are_refused_before_any_status(self):
        for field, value in (
            ("dirty", " M flow.py"),
            ("branch", ""),
            ("remote", ""),
            ("remote", "b" * 40),
            ("origin", "https://example.com/demo/tools"),
        ):
            with self.subTest(field=field, value=value):
                self.setUp()
                setattr(self, field, value)
                self.assertEqual(ci.main([]), 1)
                self.client.rest.assert_not_called()
                self.assertFalse(self.ran("worktree"))
                self.download.assert_not_called()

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
