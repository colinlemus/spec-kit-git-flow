"""Run the discovered suite without the developer's system or global Git config."""

import os
import subprocess
import unittest
from tempfile import TemporaryDirectory

ISOLATED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}
os.environ.update(ISOLATED)


class GitIsolationTests(unittest.TestCase):
    def test_git_reads_no_system_or_global_config(self):
        for key, value in ISOLATED.items():
            self.assertEqual(os.environ[key], value)
        with TemporaryDirectory() as empty:
            listed = subprocess.run(
                ["git", "config", "--list", "--show-origin"],
                cwd=empty,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(listed.stdout, "")
