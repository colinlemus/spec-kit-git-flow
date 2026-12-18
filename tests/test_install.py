import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ".specify/extensions/github-flow/github_flow.py"


class InstallTests(unittest.TestCase):
    def test_install_setup_and_preview_without_github(self):
        cli = os.environ.get("SPECIFY_TEST_CLI")
        if cli is None:
            cli = shutil.which("specify")
            if cli is None:
                self.skipTest("Spec Kit CLI is not installed")
        elif not Path(cli).is_absolute() or not shutil.which(cli):
            self.fail(f"SPECIFY_TEST_CLI must be an absolute executable path: {cli!r}")

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = home / "demo"
        project.mkdir()
        gh = home / "gh"
        gh.write_text('#!/bin/sh\n: > "$HOME/gh-called"\nexit 1\n')
        gh.chmod(0o700)

        def run(*args):
            result = subprocess.run(
                args,
                cwd=project,
                check=False,
                env={
                    "HOME": str(home),
                    "PATH": f"{home}{os.pathsep}{os.environ['PATH']}",
                    "GIT_ALLOW_PROTOCOL": "",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_TERMINAL_PROMPT": "0",
                },
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        run(
            cli,
            "init",
            "--here",
            "--integration",
            "claude",
            "--script",
            "sh",
            "--ignore-agent-tools",
            "--non-interactive",
        )
        run("git", "init", "--quiet", "-b", "main")
        run(cli, "extension", "add", "--dev", ROOT)
        installed = (project / ENTRY).parent
        self.assertFalse((installed / ".git").exists())
        self.assertFalse((installed / "tests").exists())
        skills = project / ".claude/skills"
        for verb in ("setup", "publish", "sync"):
            skill = skills / f"speckit-github-flow-{verb}" / "SKILL.md"
            self.assertTrue(skill.is_file(), skill)
            self.assertIn(f"{ENTRY} {verb}", skill.read_text())

        hooks = (project / ".specify/extensions.yml").read_text()
        event = re.search(r"(?m)^  after_tasks:\n((?:  (?:- |  ).*(?:\n|$))+)", hooks)
        self.assertIsNotNone(event, hooks)
        self.assertIn(
            "  - extension: github-flow\n"
            "    command: speckit.github-flow.publish\n"
            "    enabled: true\n"
            "    optional: false",
            event[1],
        )

        agents = project / "AGENTS.md"
        agents.write_text("# Existing guidance\n")
        constitution = project / ".specify/memory/constitution.md"
        original = constitution.read_text()
        workflow = project / ".github/workflows/speckit.yml"
        run("python3", "-B", ENTRY, "setup")
        self.assertIn("# Existing guidance", agents.read_text())
        self.assertNotEqual(agents.read_text(), "# Existing guidance\n")
        self.assertNotEqual(constitution.read_text(), original)
        self.assertIn("workflow_dispatch:", workflow.read_text())
        self.assertIn("name: Spec Kit GitHub Flow", workflow.read_text())
        self.assertIn("colinlemus/spec-kit-github-flow@", workflow.read_text())
        files = (agents, constitution, workflow)
        snapshot = [path.read_bytes() for path in files]
        run("python3", "-B", ENTRY, "setup")
        self.assertEqual([path.read_bytes() for path in files], snapshot)

        feature = project / "specs/001-demo"
        feature.mkdir(parents=True)
        (feature / "spec.md").write_text("# Demo\n")
        (feature / "tasks.md").write_text("- [ ] T001 Create a demo.\n")
        (project / ".specify/feature.json").write_text(
            '{"feature_directory":"specs/001-demo"}\n'
        )
        self.assertIn("task/001-T001", run("python3", "-B", ENTRY, "publish"))
        self.assertEqual(run("git", "remote"), "")
        self.assertFalse((home / "gh-called").exists())
        run(cli, "extension", "remove", "github-flow", "--force")
        self.assertFalse(installed.exists())
        self.assertFalse((skills / "speckit-github-flow-publish" / "SKILL.md").exists())
        self.assertEqual([path.read_bytes() for path in files], snapshot)
