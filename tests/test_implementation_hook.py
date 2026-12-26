"""Check the agent handoff even when Spec Kit is not installed."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ImplementationHookTests(unittest.TestCase):
    def test_after_implement_dispatches_without_a_condition_or_prompt(self):
        manifest = (ROOT / "extension.yml").read_text()
        event = re.search(r"(?m)^  after_implement:\n((?:    .+\n)+)", manifest)
        self.assertIsNotNone(event)
        self.assertIn("    command: speckit.git-flow.implement\n", event[1])
        self.assertIn("    optional: false\n", event[1])
        self.assertNotIn("condition:", event[1])
        self.assertIn(
            "    - name: speckit.git-flow.implement\n      file: commands/implement.md",
            manifest,
        )

    def test_only_the_hook_uses_the_guarded_review_path(self):
        for name, args in (
            ("implement", "review KEY --implemented"),
            ("review", "review KEY"),
        ):
            with self.subTest(command=name):
                text = (ROOT / "commands" / f"{name}.md").read_text()
                self.assertEqual(re.findall(r"git_flow\.py ([^`]+)`", text), [args])
