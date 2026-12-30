import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import git_flow as flow

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(
    r'^  version: "([^"]+)"$', (ROOT / "extension.yml").read_text(), re.MULTILINE
)[1]
ENTRY = ".specify/extensions/git-flow/git_flow.py"
COMMANDS = {
    "setup": "setup",
    "publish": "publish",
    "sync": "sync",
    "status": "status",
    "review": "review KEY",
    "batch": "batch KEY",
    "implement": "review KEY --implemented",
}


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
        self.assertIn(
            f'version: "{VERSION}"', (installed / "extension.yml").read_text()
        )
        self.assertIn(
            f'"version": "{VERSION}"', (installed.parent / ".registry").read_text()
        )
        for path in ("README.md", "LICENSE", "spec_kit_git_flow/github/issues.py"):
            self.assertTrue((installed / path).is_file(), path)
        skills = project / ".claude/skills"
        self.assertEqual(
            sorted(p.name for p in skills.glob("speckit-git-flow-*")),
            [f"speckit-git-flow-{name}" for name in sorted(COMMANDS)],
        )
        for name, args in COMMANDS.items():
            skill = skills / f"speckit-git-flow-{name}" / "SKILL.md"
            self.assertTrue(skill.is_file(), skill)
            self.assertIn(f"{ENTRY} {args}", skill.read_text())

        hooks = (project / ".specify/extensions.yml").read_text()
        for event, command in (
            ("after_tasks", "publish"),
            ("after_implement", "implement"),
        ):
            match = re.search(rf"(?m)^  {event}:\n((?:  (?:- |  ).*(?:\n|$))+)", hooks)
            self.assertIsNotNone(match, hooks)
            self.assertIn(
                "  - extension: git-flow\n"
                f"    command: speckit.git-flow.{command}\n"
                "    enabled: true\n"
                "    optional: false",
                match[1],
            )

        agents = project / "AGENTS.md"
        agents.write_text("# Existing guidance\n\n" + flow.GUIDANCE_16)
        constitution = project / ".specify/memory/constitution.md"
        original = constitution.read_text()
        workflow = project / ".github/workflows/speckit.yml"
        run("python3", "-B", ENTRY, "setup")
        self.assertIn("# Existing guidance", agents.read_text())
        self.assertEqual(agents.read_text(), "# Existing guidance\n\n" + flow.GUIDANCE)
        self.assertNotEqual(constitution.read_text(), original)
        self.assertFalse(workflow.exists())
        self.assertFalse((project / ".github").exists())
        files = (agents, constitution)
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
        run(cli, "extension", "remove", "git-flow", "--force")
        self.assertFalse(installed.exists())
        self.assertFalse((skills / "speckit-git-flow-publish" / "SKILL.md").exists())
        self.assertEqual([path.read_bytes() for path in files], snapshot)
