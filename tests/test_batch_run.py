"""Run the reviewed batch test command with a controlled environment."""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import git_flow as flow
from spec_kit_git_flow.batch import environment
from spec_kit_git_flow.config import PATH
from tests.test_state import TASKS, Repository

ROOT = Path(__file__).resolve().parent.parent
HARNESS = """import json, sys
from spec_kit_git_flow import batch, config
reviewed = config.parse(json.dumps({"batch": json.loads(sys.argv[1])}))
print("reason:", batch.run_test(reviewed.batch, sys.argv[2], sys.argv[3]))
"""
GIT = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}
PLANTED = {
    "GH_TOKEN": "planted-token",
    "SSH_AUTH_SOCK": "/planted/agent",
    "SSH_ASKPASS": "/planted/askpass",
    "GIT_DIR": "/planted/git",
    "GIT_ASKPASS": "/planted/git-askpass",
    "AWS_SECRET_ACCESS_KEY": "planted-key",
    "EDITOR": "planted-editor",
    "HOME": "/planted/home",
}


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.checkout = self.base / "checkout"
        self.home = self.base / "home"
        self.checkout.mkdir()
        self.home.mkdir()

    def run_batch(self, *test, planted=None, **settings):
        """Run the command in a child process and return its exact output."""
        env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT)}
        env["PYTHONCOERCECLOCALE"] = "0"
        data = json.dumps({"test": test, **settings})
        result = subprocess.run(
            [sys.executable, "-B", "-c", HARNESS, data, self.checkout, self.home],
            env={**env, "PYTHONDONTWRITEBYTECODE": "1", **(planted or {})},
            input="typed input",
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout + result.stderr


class EnvironmentTests(RunnerCase):
    def test_default_environment_is_exact(self):
        basic = {
            "PATH": "/bin",
            "LANG": "en",
            "LC_ALL": "C",
            "LC_CTYPE": "C",
            "TMPDIR": "/t",
        }
        with patch.dict(os.environ, {**basic, **PLANTED}, clear=True):
            self.assertEqual(
                environment((), self.home), {**basic, **GIT, "HOME": str(self.home)}
            )
        with patch.dict(os.environ, {"PATH": "/bin"}, clear=True):
            self.assertEqual(
                environment((), self.home),
                {"PATH": "/bin", **GIT, "HOME": str(self.home)},
            )

    def test_the_command_receives_only_that_environment(self):
        output = self.run_batch("env", planted=PLANTED)
        rows = dict(row.split("=", 1) for row in output.splitlines() if "=" in row)
        self.assertEqual(
            rows, {"PATH": os.environ["PATH"], **GIT, "HOME": str(self.home)}
        )
        self.assertNotIn("planted", output)

    def test_listed_names_are_passed_and_only_named_in_the_output(self):
        planted = {**PLANTED, "CARGO_HOME": "/value/cargo", "EMPTY": ""}
        check = (
            "import os, sys; e = os.environ; "
            "sys.exit(e['CARGO_HOME'] != '/value/cargo' or e['EMPTY'] != '' "
            "or 'EDITOR' in e or 'UNSET_NAME' in e)"
        )
        output = self.run_batch(
            sys.executable,
            "-c",
            check,
            planted=planted,
            env=["CARGO_HOME", "EMPTY", "UNSET_NAME"],
        )
        self.assertEqual(
            output,
            "Passing CARGO_HOME, EMPTY to the test command\n"
            "UNSET_NAME is not set; the test command runs without it\n"
            "reason: None\n",
        )

    def test_home_is_the_operators_only_when_listed_and_set(self):
        show = "import os; print('home', os.environ['HOME'])"
        command = (sys.executable, "-c", show)
        output = self.run_batch(*command, planted=PLANTED, env=["HOME"])
        self.assertIn("home /planted/home\n", output)
        output = self.run_batch(*command, planted=PLANTED)
        self.assertIn(f"home {self.home}\n", output)
        output = self.run_batch(*command, env=["HOME"])
        self.assertIn(f"home {self.home}\n", output)
        self.assertIn("HOME is not set", output)

    def test_no_value_is_printed_when_the_command_fails(self):
        planted = {**PLANTED, "PRIVATE_THING": "hidden-value"}
        for test in (("false",), ("./missing",), ("sleep", "30")):
            with self.subTest(test=test):
                output = self.run_batch(
                    *test, planted=planted, env=["PRIVATE_THING", "HOME"], timeout=1
                )
                self.assertIn("PRIVATE_THING", output)
                self.assertNotIn("hidden-value", output)
                self.assertNotIn("planted", output)


class CommandTests(RunnerCase):
    def reason(self, *test, **settings):
        return self.run_batch(*test, **settings).rpartition("reason: ")[2].strip()

    def test_result_says_why_the_command_failed(self):
        script = self.checkout / "check.sh"
        script.write_text("#!/bin/sh\nexit 0\n")
        self.assertIn("could not be started", self.reason("./check.sh"))
        script.chmod(0o755)
        self.assertEqual(self.reason("./check.sh"), "None")
        self.assertIn("could not be started", self.reason("./missing"))
        self.assertIn("status 3", self.reason("sh", "-c", "exit 3"))
        self.assertIn("signal 9", self.reason("sh", "-c", "kill -9 $$"))

    def test_arguments_are_never_read_by_a_shell(self):
        argument = "$(touch made); `touch made` > made"
        output = self.run_batch("echo", argument)
        self.assertIn(argument + "\n", output)
        self.assertEqual(list(self.checkout.iterdir()), [])

    def test_the_command_runs_in_the_checkout_without_input(self):
        code = (
            "import os, sys; "
            "sys.exit(sys.stdin.read() != '' or os.getcwd() != sys.argv[1])"
        )
        reason = self.reason(sys.executable, "-c", code, str(self.checkout))
        self.assertEqual(reason, "None")

    def gone(self, pid):
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.05)
        return False

    def test_time_limit_ends_the_command_and_its_children(self):
        started = time.monotonic()
        script = "sleep 40 & echo $! > child; echo $$ > parent; wait"
        reason = self.reason("sh", "-c", script, timeout=5)
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("5 second limit", reason)
        for name in ("child", "parent"):
            pid = int((self.checkout / name).read_text())
            self.assertTrue(self.gone(pid), name)

    def test_children_left_behind_by_a_passing_command_are_ended(self):
        script = "sleep 40 >/dev/null 2>&1 & echo $! > child"
        self.assertEqual(self.reason("sh", "-c", script), "None")
        self.assertTrue(self.gone(int((self.checkout / "child").read_text())))


class ReviewedSettingsTests(Repository):
    def test_local_edits_never_change_the_reviewed_command(self):
        path = self.root / PATH
        path.write_text(json.dumps({"batch": {"test": ["reviewed"], "limit": 2}}))
        self.publish(TASKS)
        local = {"batch": {"test": ["local"], "limit": 9, "env": ["HOME"]}}
        path.write_text(json.dumps(local))
        with flow.fetched(self.root) as (_, _, _, reviewed):
            self.assertEqual(reviewed.batch.test, ("reviewed",))
            self.assertEqual((reviewed.batch.limit, reviewed.batch.env), (2, ()))
        path.unlink()
        with flow.fetched(self.root) as (_, _, _, reviewed):
            self.assertEqual(reviewed.batch.test, ("reviewed",))


if __name__ == "__main__":
    unittest.main()
