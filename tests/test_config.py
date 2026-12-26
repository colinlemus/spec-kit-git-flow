import json
import unittest
from pathlib import Path

from spec_kit_git_flow import config
from spec_kit_git_flow.stages import DEFAULTS

ROOT = Path(__file__).resolve().parent.parent


class DuplicateKeyTests(unittest.TestCase):
    def test_top_level_duplicates_are_refused_by_name(self):
        text = '{"statuses": {"review": "In Review"}, "statuses": {}}'
        with self.assertRaisesRegex(ValueError, r'duplicate key "statuses".*git-flow'):
            config.parse(text)

    def test_nested_duplicates_are_refused_by_name(self):
        for text, key in (
            ('{"statuses": {"review": "A", "review": "B"}}', "review"),
            ('{"github": {"project": 1, "project": 2}}', "project"),
            ('{"remote": "origin", "remote": "origin"}', "remote"),
            ('{"other": {"x": 1, "x": 1}}', "x"),
        ):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, f'duplicate key "{key}"'),
            ):
                config.parse(text)

    def test_duplicate_key_with_invisible_characters_is_described(self):
        text = '{"a\\u202eb": 1, "a\\u202eb": 2}'
        with self.assertRaises(ValueError) as caught:
            config.parse(text)
        message = str(caught.exception)
        self.assertNotIn("\u202e", message)
        self.assertIn("U+202E", message)


class StatusNameTests(unittest.TestCase):
    def parse_review(self, name):
        return config.parse(json.dumps({"statuses": {"review": name}})).statuses

    def test_format_characters_are_refused_and_described(self):
        for character in ("\u202e", "\u200b", "\ufeff", "\u200e", "\u2066", "\u00ad"):
            with self.subTest(code=f"U+{ord(character):04X}"):
                with self.assertRaises(ValueError) as caught:
                    self.parse_review(f"In{character}Review")
                message = str(caught.exception)
                self.assertNotIn(character, message)
                self.assertIn(f"U+{ord(character):04X}", message)
                self.assertIn("statuses.review", message)
                self.assertIn("git-flow.json", message)

    def test_control_and_separator_characters_are_described(self):
        for character in ("\n", "\x00", "\x7f", "\x85", "\u2028", "\u2029", "\ud800"):
            with self.subTest(code=f"U+{ord(character):04X}"):
                with self.assertRaises(ValueError) as caught:
                    self.parse_review(f"In{character}Review")
                message = str(caught.exception)
                self.assertNotIn(character, message)
                self.assertIn(f"U+{ord(character):04X}", message)

    def test_surrounding_whitespace_and_length_are_still_refused(self):
        for name in (" Doing", "Doing ", "\u3000Doing", "", "x" * 51):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "git-flow.json"),
            ):
                self.parse_review(name)

    def test_visible_unicode_names_are_accepted(self):
        for name in ("Done 🎉", "Café", "Révision", "完成", "レビュー", "Fertig ✓"):
            with self.subTest(name=name):
                self.assertEqual(self.parse_review(name), dict(DEFAULTS, review=name))


class AutoReviewTests(unittest.TestCase):
    def test_auto_review_defaults_off_for_existing_configs(self):
        self.assertIs(config.parse("{}").auto_review, False)
        settings = config.Config("up", "trunk", None, dict(DEFAULTS), 5)
        self.assertEqual(settings.gitlab, 5)
        self.assertIs(settings.auto_review, False)

    def test_auto_review_accepts_booleans_with_or_without_a_host(self):
        for host in ({}, {"github": {"project": 3}}, {"gitlab": {"board": 5}}):
            for enabled in (True, False):
                with self.subTest(host=host, enabled=enabled):
                    text = json.dumps(dict(host, auto_review=enabled))
                    self.assertIs(config.parse(text).auto_review, enabled)

    def test_auto_review_refuses_non_booleans(self):
        for value in (0, 1, 1.0, "true", "false", None, {}, []):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "auto_review.*boolean.*git-flow"),
            ):
                config.parse(json.dumps({"auto_review": value}))


class LegacyActionsIssuesTests(unittest.TestCase):
    def parse(self, issues, **options):
        data = dict(github={"project": 3}, legacy_actions_issues=issues, **options)
        return config.parse(json.dumps(data))

    def test_migration_is_optional_and_independent_of_auto_review(self):
        self.assertEqual(config.Config().legacy_actions_issues, {})
        self.assertEqual(config.parse("{}").legacy_actions_issues, {})
        issues = {"001:T001": 1, "1234:A02": 2, "003:L123456789": 3}
        settings = self.parse(issues)
        self.assertEqual(settings.legacy_actions_issues, issues)
        self.assertIs(settings.auto_review, False)
        settings = self.parse(issues, auto_review=True)
        self.assertEqual(settings.legacy_actions_issues, issues)
        self.assertIs(settings.auto_review, True)

    def test_only_github_can_configure_legacy_issues(self):
        for host in ({}, {"gitlab": {"board": 5}}):
            for issues in ({}, {"001:T001": 1}):
                with (
                    self.subTest(host=host, issues=issues),
                    self.assertRaisesRegex(ValueError, "legacy_actions_issues.*github"),
                ):
                    config.parse(json.dumps(dict(host, legacy_actions_issues=issues)))

    def test_requires_object_with_canonical_task_keys(self):
        for value in (None, [], "001:T001", 1):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "object for legacy_actions_issues"),
            ):
                self.parse(value)
        for key in (
            "001",
            "01:T001",
            "001-T001",
            "001:t001",
            "001:T01",
            "001:X01",
            "001:L123",
            "001:T001\n",
            "００１:T001",
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "task key"):
                self.parse({key: 1})

    def test_requires_unique_positive_issue_numbers(self):
        for number in (True, False, None, 0, -1, 1.0, "1", [], {}):
            with (
                self.subTest(number=number),
                self.assertRaisesRegex(ValueError, "positive"),
            ):
                self.parse({"001:T001": number})
        with self.assertRaisesRegex(ValueError, "duplicate issue"):
            self.parse({"001:T001": 5, "002:T001": 5})
        with self.assertRaisesRegex(ValueError, 'duplicate key "001:T001"'):
            config.parse(
                '{"github": {"project": 3}, '
                '"legacy_actions_issues": {"001:T001": 5, "001:T001": 6}}'
            )


class HostTests(unittest.TestCase):
    def test_gitlab_board_is_parsed(self):
        settings = config.parse('{"gitlab": {"board": 12}}')
        self.assertEqual(settings.gitlab, 12)
        self.assertIsNone(settings.github)

    def test_hosts_default_to_none(self):
        settings = config.parse("{}")
        self.assertIsNone(settings.gitlab)
        self.assertIsNone(settings.github)
        self.assertEqual(config.parse('{"github": {"project": 3}}').gitlab, None)

    def test_positional_fields_are_unchanged(self):
        settings = config.Config("up", "trunk", 3)
        self.assertEqual((settings.github, settings.gitlab), (3, None))

    def test_invalid_gitlab_values_are_refused(self):
        for value in (
            None,
            {},
            [],
            12,
            {"board": 0},
            {"board": -1},
            {"board": "12"},
            {"board": True},
            {"board": 1.0},
            {"board": 1, "project": 2},
            {"project": 2},
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, r'"gitlab": \{"board": N\}'),
            ):
                config.parse(json.dumps({"gitlab": value}))

    def test_both_hosts_are_refused(self):
        text = json.dumps({"github": {"project": 1}, "gitlab": {"board": 2}})
        with self.assertRaisesRegex(ValueError, "Configure one host: github or gitlab"):
            config.parse(text)

    def test_unknown_keys_name_gitlab(self):
        with self.assertRaisesRegex(ValueError, "gitlab"):
            config.parse('{"bitbucket": {}}')

    def test_gitlab_duplicate_keys_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'duplicate key "board"'):
            config.parse('{"gitlab": {"board": 1, "board": 2}}')

    def test_gitlab_is_loaded_from_disk(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".specify").mkdir()
            (root / config.PATH).write_text('{"gitlab": {"board": 5}}', "utf-8")
            self.assertEqual(config.load(root).gitlab, 5)


class ExistingConfigTests(unittest.TestCase):
    def test_this_repository_config_still_parses(self):
        path = ROOT / config.PATH
        if not path.exists():
            self.skipTest("no committed config")
        self.assertIsInstance(config.load(ROOT), config.Config)

    def test_fixture_configs_still_parse(self):
        for path in sorted((ROOT / "tests").rglob("git-flow.json")):
            with self.subTest(path=path):
                config.parse(path.read_text(encoding="utf-8"))

    def test_remote_and_main_refuse_invisible_characters(self):
        for text in (
            json.dumps({"remote": "orig\u202ein"}),
            json.dumps({"main": "ma\u200bin"}),
            json.dumps({"main": "main\ufeff"}),
            json.dumps({"remote": "origin\n"}),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                config.parse(text)
            self.assertTrue(str(caught.exception).isprintable())


if __name__ == "__main__":
    unittest.main()
