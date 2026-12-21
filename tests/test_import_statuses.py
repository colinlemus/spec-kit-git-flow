import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

import git_flow


class ImportStatusesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"

    def run_import(self, columns):
        out = io.StringIO()
        with redirect_stdout(out):
            result = git_flow.import_statuses(self.root, columns, "board X")
        return result, out.getvalue()

    def test_writes_mapping_once_keeping_other_keys(self):
        self.config.write_text('{"github": {"project": 3}}\n', encoding="utf-8")
        result, out = self.run_import(["Todo", "Doing", "In Review", "QA", "Done"])
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["github"], {"project": 3})
        self.assertEqual(
            data["statuses"],
            {
                "backlog": "Todo",
                "progress": "Doing",
                "review": "In Review",
                "ready": "QA",
                "done": "Done",
            },
        )
        self.assertTrue(result)
        self.assertIn("board X", out)
        self.assertIn("review → In Review", out)
        before = self.config.read_bytes()
        result, out = self.run_import(["A", "B", "C"])
        self.assertFalse(result)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertIn("already", out)

    def test_existing_empty_statuses_key_is_never_reimported(self):
        self.config.write_text('{"statuses": {}}\n', encoding="utf-8")
        result, _ = self.run_import(["Todo", "Doing", "Done"])
        self.assertFalse(result)
        self.assertEqual(self.config.read_text(encoding="utf-8"), '{"statuses": {}}\n')

    def test_defaults_and_unusable_columns_write_nothing(self):
        for columns in (
            ["Backlog", "In Progress", "Code Review", "Ready for Testing", "Done"],
            [],
            ["Done"],
            None,
        ):
            with self.subTest(columns=columns):
                result, out = self.run_import(columns)
                self.assertFalse(result)
                self.assertFalse(self.config.exists())
                self.assertIn("default statuses", out)

    def test_creates_config_when_absent(self):
        self.assertTrue(self.run_import(["Todo", "Doing", "Done"])[0])
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"statuses"})

    def test_refuses_linked_or_invalid_config(self):
        self.config.write_text('{"bogus": 1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_import(["Todo", "Doing", "Done"])
        self.config.unlink()
        target = self.root / "elsewhere.json"
        target.write_text("{}", encoding="utf-8")
        self.config.symlink_to(target)
        with self.assertRaises(ValueError):
            self.run_import(["Todo", "Doing", "Done"])
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_names_over_the_config_limit_keep_defaults(self):
        result, out = self.run_import(["x" * 60, "Doing", "Done"])
        self.assertFalse(result)
        self.assertFalse(self.config.exists())
        self.assertIn("default statuses", out)
        self.assertNotIn("no other workflow", out)
        self.assertIn("board X column", out)
        self.assertIn("60 characters", out)
        self.assertNotIn("x" * 50, out)

    def test_invisible_characters_are_named_by_code_point(self):
        for char in ("\x1b", "\u2028", "\u200b"):
            shown = f"U+{ord(char):04X}"
            name = f"Do{char}ing" if char != "\u200b" else f"Q{char}A" + "y" * 60
            with self.subTest(shown=shown):
                result, out = self.run_import(["Todo", name, "Done"])
                self.assertFalse(result)
                self.assertFalse(self.config.exists())
                self.assertIn(shown, out)
                self.assertNotIn(char, out)
                self.assertIn("default statuses", out)

    def test_names_are_described_safely(self):
        self.assertEqual(git_flow._shown("Doing"), '"Doing"')
        self.assertEqual(git_flow._shown("A\x00B\u00a0C"), '"A<U+0000>B<U+00A0>C"')
        long = git_flow._shown("z" * 200)
        self.assertLess(len(long), 80)
        self.assertIn("200 characters", long)


if __name__ == "__main__":
    unittest.main()
