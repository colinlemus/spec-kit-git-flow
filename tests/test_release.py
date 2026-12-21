"""The README installs the manifest's version and the package ships its LICENSE."""

import re
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import ci

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = (ROOT / "extension.yml").read_text()
VERSION = re.search(r'^  version: "([^"]+)"$', MANIFEST, re.MULTILINE)[1]


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class ReleaseDocsTests(unittest.TestCase):
    def test_readme_installs_and_upgrades_the_manifest_version(self):
        readme = (ROOT / "README.md").read_text()
        archives = re.findall(r"/archive/refs/tags/(v[^/\s]+)\.zip", readme)
        branches = re.findall(r"--branch (\S+)", readme)
        tags = re.findall(r"tag `(v[0-9][^`]*)`", readme)
        self.assertEqual(len(archives), 3)
        self.assertEqual(len(branches), 1)
        for tag in (*archives, *branches, *tags):
            self.assertEqual(tag, f"v{VERSION}")
        self.assertIn(f"Install {VERSION} under", readme)

    def test_license_is_mit_and_shipped(self):
        license_text = (ROOT / "LICENSE").read_text()
        self.assertTrue(license_text.startswith("MIT License\n"))
        self.assertIn("Copyright (c) 2026 colinlemus\n", license_text)
        with TemporaryDirectory() as tmp:
            repo = Path(tmp) / "work"
            git(tmp, "init", "--quiet", "--template=", "-b", "main", str(repo))
            for name in (
                ".extensionignore",
                "LICENSE",
                "README.md",
                "extension.yml",
                "git_flow.py",
                "AGENTS.md",
                "tests/test_release.py",
                "tools/ci.py",
            ):
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / name).read_bytes())
            git(repo, "add", "-A")
            git(
                repo,
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "release",
            )
            sha = git(repo, "rev-parse", "HEAD")
            scratch = Path(tmp) / "scratch"
            scratch.mkdir()
            git(scratch, "init", "--quiet", "--template=", str(scratch / "repo"))
            with patch.object(ci, "ROOT", repo):
                shipped = set(ci.shipped(sha, scratch))
        self.assertEqual(
            shipped, {"LICENSE", "README.md", "extension.yml", "git_flow.py"}
        )


if __name__ == "__main__":
    unittest.main()
