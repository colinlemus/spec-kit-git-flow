import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(
    r'^  version: "([^"]+)"$', (ROOT / "extension.yml").read_text(), re.MULTILINE
)[1]
REPOSITORY = "https://github.com/colinlemus/spec-kit-git-flow"
OLD = "spec-kit-github-flow"
RENAMED = (
    "The repository was renamed from `colinlemus/spec-kit-github-flow`; "
    "its old archive and commit URLs redirect."
)


class NameTests(unittest.TestCase):
    def test_manifest_points_at_the_renamed_repository(self):
        manifest = (ROOT / "extension.yml").read_text()
        self.assertIn(f"  repository: {REPOSITORY}\n", manifest)

    def test_readme_installs_from_the_renamed_repository(self):
        readme = (ROOT / "README.md").read_text()
        archive = f"{REPOSITORY}/archive/refs/tags/v{VERSION}.zip"
        self.assertEqual(readme.count(f"--from {archive}\n"), 2)
        self.assertEqual(readme.count(f"--from {archive} --force\n"), 1)
        self.assertIn("specify extension remove github-flow\n", readme)
        self.assertEqual(readme.count(RENAMED), 1)

    def test_current_files_do_not_name_the_old_repository(self):
        files = [
            ROOT / "README.md",
            ROOT / "extension.yml",
            ROOT / "git_flow.py",
            *sorted((ROOT / "commands").glob("*.md")),
            *sorted((ROOT / "spec_kit_git_flow").rglob("*.py")),
            *sorted((ROOT / "tools").glob("*.py")),
        ]
        for path in files:
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if OLD in line and line != RENAMED:
                    self.fail(f"{path.relative_to(ROOT)}:{number} names {OLD}")


if __name__ == "__main__":
    unittest.main()
