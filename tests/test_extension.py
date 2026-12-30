import argparse
import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import git_flow as flow
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.github.board import STATUSES
from spec_kit_git_flow.stages import DEFAULTS


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"SPECIFY_FEATURE_DIRECTORY": ""}))
        (self.root / ".specify/memory").mkdir(parents=True)
        self.rules = self.root / ".specify/memory/constitution.md"
        self.rules.write_text("# Existing constitution\n")
        self.agents = self.root / "AGENTS.md"
        self.agents.write_text("# Other instructions\n")
        self.workflow = self.root / ".github/workflows/speckit.yml"
        self.config = self.root / ".specify/git-flow.json"
        self.legacy = self.root / ".specify/github-flow.json"
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Feature")
        (self.feature / "tasks.md").write_text("- [ ] T001 Work\n- [x] T002 Shipped\n")
        (self.root / ".specify/feature.json").write_text(
            json.dumps({"feature_directory": "specs/001-demo"})
        )

    @patch("git_flow.configure")
    @patch("git_flow.sync")
    @patch.object(Git, "url", autospec=True)
    def test_cli_targets_the_configured_remote(self, url, sync, configure):
        url.return_value = "git@github.com:demo/sample.git"
        self.config.write_text('{"remote": "upstream"}')
        with (
            patch("git_flow.Path.cwd", return_value=self.root),
            patch.object(flow.Client, "login", return_value="Demo"),
        ):
            for args in (["setup"], ["publish"]):
                with patch("sys.argv", ["git_flow.py", *args]):
                    flow.main()
            url.assert_not_called()
            for args in (["setup", "--github"], ["sync"]):
                with patch("sys.argv", ["git_flow.py", *args]):
                    flow.main()
        self.assertEqual(configure.call_args.args[0].repo, "demo/sample")
        self.assertEqual(configure.call_args.args[1], self.root)
        sync.assert_called_once_with(self.root, None)
        url.assert_called_once()
        self.assertEqual(url.call_args.args[0].remote, "upstream")

    def main(self, *argv):
        stderr = io.StringIO()
        with (
            patch("git_flow.Path.cwd", return_value=self.root),
            patch("sys.argv", ["git_flow.py", *argv]),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as caught,
        ):
            flow.main()
        return caught.exception.code, stderr.getvalue()

    @patch("git_flow.configure")
    @patch.object(Git, "url", autospec=True)
    def test_setup_github_checks_the_owner_before_any_write(self, url, configure):
        url.return_value = "git@github.com:demo/sample.git"
        before = self.agents.read_text()
        with (
            patch.object(flow.Client, "login", return_value="intruder") as login,
            patch.object(flow.Client, "rest") as rest,
        ):
            code, stderr = self.main("setup", "--github")
        self.assertEqual(code, 1)
        self.assertIn("owner (demo)", stderr)
        self.assertIn("intruder", stderr)
        login.assert_called_once_with()
        rest.assert_not_called()
        configure.assert_not_called()
        self.assertEqual(self.agents.read_text(), before)
        self.assertFalse(self.config.exists())

    def test_runtime_errors_print_one_line_without_usage(self):
        code, stderr = self.main("review", "bogus")
        self.assertEqual(code, 1)
        self.assertEqual(stderr, "error: Expected a task key like 001:T001\n")
        code, stderr = self.main("review")
        self.assertEqual(code, 2)
        self.assertIn("usage:", stderr)

    def test_empty_sync_argument_separator_cannot_invoke_bulk(self):
        with patch("git_flow.sync") as sync:
            code, _ = self.main("sync", "--")
        self.assertEqual(code, 2)
        sync.assert_not_called()

    def test_every_command_and_option_has_help(self):
        parser = flow.parser()
        self.assertTrue(parser.description)
        commands = next(
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        )
        helped = {a.dest: a.help for a in commands._choices_actions}
        self.assertEqual(set(helped), {"setup", "publish", "sync", "batch", "status", "review"})
        options = set()
        for name, command in commands.choices.items():
            self.assertTrue(helped[name], name)
            for action in command._actions:
                if not isinstance(action, argparse._HelpAction):
                    self.assertTrue(action.help, f"{name} {action.dest}")
                    options.add(action.dest)
        self.assertEqual(
            options,
            {
                "github",
                "gitlab",
                "project",
                "board",
                "json",
                "key",
                "implemented",
                "isolate",
                "discard",
            },
        )

    def test_review_before_pushing_says_to_push_first(self):
        git = Mock(main="main", remote="origin")
        git.task_branches.return_value = {"task/001-T001": "a" * 40}
        git.ahead.return_value = False
        tasks = [Mock(key="001:T001", done=False)]
        with self.assertRaisesRegex(
            ValueError, "no commits that are not on main.*push your task branch first"
        ):
            flow._reviewable(git, tasks, "b" * 40, "001:T001")

    def test_publish_accepts_a_feature_path_through_a_symlink(self):
        link = Path(self.enterContext(TemporaryDirectory())) / "link"
        link.symlink_to(self.root)
        with (
            patch.dict(
                os.environ, {"SPECIFY_FEATURE_DIRECTORY": str(link / "specs/001-demo")}
            ),
            patch("builtins.print") as output,
        ):
            flow.publish(self.root)
        self.assertIn("task/001-T001", str(output.call_args_list))
        (self.root / "specs/003-linked").symlink_to(self.feature)
        outside = self.root / "outside"
        outside.mkdir()
        for location in (
            str(link / "specs/003-linked"),
            "specs/003-linked",
            str(link / "outside"),
            str(link / "specs/../outside"),
            str(link / "specs/001-demo/.."),
        ):
            with (
                self.subTest(location=location),
                patch.dict(os.environ, {"SPECIFY_FEATURE_DIRECTORY": location}),
                self.assertRaises(ValueError),
            ):
                flow.publish(self.root)

    def test_setup_moves_the_legacy_project_into_git_flow_json(self):
        self.config.write_text('{"remote": "upstream", "main": "trunk"}\n')
        self.legacy.write_text('{"project": 11}\n')
        with patch("builtins.print") as output:
            flow.setup(self.root)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"remote": "upstream", "main": "trunk", "github": {"project": 11}},
        )
        self.assertIn("Moved project 11", str(output.call_args_list))
        first = self.config.read_bytes()
        with patch("builtins.print") as output:
            flow.setup(self.root)
        self.assertEqual(self.config.read_bytes(), first)
        self.assertNotIn("Moved", str(output.call_args_list))

    def test_setup_migration_without_git_flow_json_and_with_the_same_project(self):
        self.legacy.write_text('{"project": 11}')
        flow.setup(self.root)
        self.assertEqual(
            json.loads(self.config.read_text()), {"github": {"project": 11}}
        )
        self.legacy.write_text('{"project": 11}')
        before = self.config.read_bytes()
        flow.setup(self.root)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.config.read_bytes(), before)

    def test_setup_refuses_unsafe_migrations_before_writing(self):
        other = self.root / "other.json"
        other.write_text('{"project": 11}')
        cases = {
            "conflict": ('{"github": {"project": 3}}', '{"project": 11}', "project 3"),
            "invalid legacy": (None, '{"project": 0}', "github-flow.json"),
            "invalid config": ('{"github": 3}', '{"project": 11}', "git-flow.json"),
            "linked legacy": (None, other, "linked"),
            "linked config": (other, '{"project": 11}', "linked"),
        }
        for case, (config, legacy, error) in cases.items():
            with self.subTest(case=case):
                for path, value in ((self.config, config), (self.legacy, legacy)):
                    path.unlink(missing_ok=True)
                    if isinstance(value, Path):
                        path.symlink_to(value)
                    elif value is not None:
                        path.write_text(value)
                rules = self.rules.read_bytes()
                with self.assertRaisesRegex(ValueError, error):
                    flow.setup(self.root)
                self.assertEqual(self.rules.read_bytes(), rules)
                self.assertTrue(self.legacy.is_symlink() or self.legacy.exists())
                if isinstance(config, str):
                    self.assertEqual(self.config.read_text(), config)
                elif config is None:
                    self.assertFalse(self.config.exists())
                self.assertEqual(other.read_text(), '{"project": 11}')

    def configured_client(self):
        client = Mock(owner="demo")
        client.rest.return_value = {
            "variables": [{"name": "SPECKIT_PROJECT_NUMBER", "value": "11"}]
        }
        return client

    def test_setup_reads_only_one_project_page_for_10000_cards(self):
        def read(query, *, login, number, after=None):
            self.assertTrue(query.startswith("query"))
            self.assertEqual((login, number), ("demo", 11))
            start = int(after or 0)
            end = start + 100
            project = {
                "id": "project",
                "public": False,
                "closed": False,
                "field": {
                    "id": "status",
                    "options": [{"id": s, "name": s} for s in STATUSES],
                },
                "items": {
                    "nodes": [
                        {"id": f"item-{i}", "content": None} for i in range(start, end)
                    ],
                    "pageInfo": {"hasNextPage": end < 10000, "endCursor": str(end)},
                },
            }
            return {"user": {"projectV2": project}}

        client = self.configured_client()
        client.graphql.side_effect = read
        client.pages.return_value = [{"name": "speckit"}]
        flow.configure(client, self.root)
        pages = [c for c in client.graphql.call_args_list if "items(" in c.args[0]]
        self.assertEqual(len(pages), 1)
        self.assertIsNone(pages[0].kwargs["after"])
        self.assertTrue(all(c.args[0] == "GET" for c in client.rest.call_args_list))

    def test_invalid_existing_project_stops_setup_before_writes(self):
        for project, error in (
            (None, "accessible"),
            ({"public": True, "closed": False}, "private"),
            ({"public": False, "closed": True}, "open"),
            ({"id": "p", "public": False, "closed": False}, "Missing project Status"),
        ):
            with self.subTest(project=project):
                client = self.configured_client()
                client.graphql.return_value = {"user": {"projectV2": project}}
                with self.assertRaisesRegex(RuntimeError, error):
                    flow.configure(client, self.root)
                self.assertTrue(
                    all(
                        c.args[0].startswith("query")
                        for c in client.graphql.call_args_list
                    )
                )
                self.assertFalse(self.config.exists())
                client.rest.assert_called_once_with(
                    "GET", "/actions/variables?per_page=100&page=1"
                )
                client.pages.assert_not_called()

    def test_preview_rejects_cycle_outside_selected_feature(self):
        other = self.root / "specs/002-other"
        other.mkdir()
        (other / "spec.md").write_text("# Other")
        (other / "tasks.md").write_text(
            "- [ ] T001 First (depends on T002)\n- [ ] T002 Next (depends on T001)"
        )
        with self.assertRaisesRegex(ValueError, "cycle") as caught:
            flow.publish(self.root)
        for key in ("002:T001", "002:T002"):
            self.assertIn(key, str(caught.exception))

    def test_long_forward_chain_with_shared_blocker(self):
        rows = [
            f"- [ ] T{i:03} Step (depends on T{i + 1:03} and T1500)"
            for i in range(1, 1500)
        ]
        (self.feature / "tasks.md").write_text("\n".join([*rows, "- [ ] T1500 End"]))
        flow.validate(flow.catalog(self.root / "specs"))

    def released_workflows(self):
        current = (Path(__file__).parent / "fixtures/speckit-006.yml").read_text()
        previous = (Path(__file__).parent / "fixtures/v0.2.0.yml").read_text()
        original = previous.replace(
            "name: Spec Kit GitHub Flow", "name: Spec Kit tasks"
        ).replace(
            "colinlemus/spec-kit-github-flow@141f9bca43ecc59e6b762049ac722ca3dc582195",
            "colinlemus/speckit-github@59be63b7727fbdc1dcf16414bc8b7bcf32f4b749",
        )
        pin = "4c02ac41b9fce8a6df91e7613d301346cbe06bd2"
        return [original, previous, current] + [
            current.replace(pin, sha)
            for sha in (
                "e1911b8231e0ddbf6035e80855747056cad9da70",
                "cf38509f1b664aeb2a902b0c786cebc7fc626af0",
                "d79e7cc6b293695acdfd12507d07487c0469558c",
                "8f7a1be30cd93c8697311943cff145a361c9a7b8",
            )
        ]

    def test_local_setup_adds_guidance_once_and_installs_no_workflow(self):
        flow.setup(self.root)
        first = [p.read_bytes() for p in (self.rules, self.agents)]
        flow.setup(self.root)
        self.assertEqual(first, [p.read_bytes() for p in (self.rules, self.agents)])
        self.assertFalse(self.workflow.exists())
        for path, heading in ((self.rules, "constitution"), (self.agents, "Other")):
            text = path.read_text()
            self.assertIn(heading, text)
            self.assertEqual(text.count("## Spec Kit Git Flow"), 1)
            self.assertNotIn("## Spec Kit GitHub Flow", text)
            self.assertIn("Sync on reviewed main", text)
            self.assertNotIn("main workflow", text)

    def test_setup_removes_only_exact_released_workflows(self):
        self.workflow.parent.mkdir(parents=True)
        for old in self.released_workflows():
            for altered in (old + "custom: keep\n", old.replace("@", "@unknown")):
                self.workflow.write_text(altered)
                rules = self.rules.read_text()
                with self.assertRaisesRegex(ValueError, "by hand"):
                    flow.setup(self.root)
                self.assertEqual(self.workflow.read_text(), altered)
                self.assertEqual(self.rules.read_text(), rules)
            for text in (old, old.replace("\n", "\r\n")):
                self.workflow.write_bytes(text.encode())
                flow.setup(self.root)
                self.assertFalse(self.workflow.exists())
        self.workflow.write_bytes(old.replace("\n", "\r\n", 1).encode())
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertTrue(self.workflow.exists())

    def test_never_remove_another_workflow(self):
        self.workflow.parent.mkdir(parents=True)
        self.workflow.write_text("another workflow")
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertEqual(self.workflow.read_text(), "another workflow")
        self.assertEqual(self.rules.read_text(), "# Existing constitution\n")

    def test_every_released_guidance_block_is_replaced(self):
        self.assertEqual(len(flow.RELEASED_GUIDANCE), 8)
        for old in flow.RELEASED_GUIDANCE:
            self.assertTrue(old.startswith(tuple(h + "\n" for h in flow.HEADINGS)))
            self.agents.write_text("# Other instructions\n\n" + old + "\n## Later\n")
            self.rules.write_text(old)
            flow.setup(self.root)
            self.assertEqual(
                self.agents.read_text(),
                "# Other instructions\n\n" + flow.GUIDANCE + "\n## Later\n",
            )
            self.assertEqual(self.rules.read_text(), flow.GUIDANCE)

    def test_the_0_4_0_guidance_is_a_released_block(self):
        self.assertIn("sync command on reviewed main", flow.RELEASED_GUIDANCE[1])
        self.assertIn("main workflow owns", flow.RELEASED_GUIDANCE[0])
        self.assertTrue(flow.GUIDANCE.startswith("## Spec Kit Git Flow\n"))
        self.assertNotIn("GitHub Flow", flow.GUIDANCE)

    def test_current_guidance_is_left_unchanged(self):
        text = "# Other instructions\n\n" + flow.GUIDANCE + "\nLocal note.\n"
        self.agents.write_text(text)
        with patch("builtins.print") as output:
            flow.setup(self.root)
        self.assertEqual(self.agents.read_text(), text)
        self.assertNotIn("AGENTS.md", str(output.call_args_list))

    def test_customized_guidance_under_either_heading_is_kept(self):
        for heading in ("## Spec Kit GitHub Flow", "## Spec Kit Git Flow"):
            custom = f"# Rules\n\n{heading}\n\nOur own process.\n"
            self.rules.write_text(custom)
            self.agents.write_text(custom)
            with patch("builtins.print") as output:
                flow.setup(self.root)
            self.assertEqual(self.rules.read_text(), custom)
            self.assertEqual(self.agents.read_text(), custom)
            printed = str(output.call_args_list)
            self.assertIn("customized", printed)
            self.assertIn("AGENTS.md", printed)
            self.assertIn("constitution.md", printed)

    def test_guidance_is_appended_to_files_without_it(self):
        self.rules.unlink()
        flow.setup(self.root)
        self.assertEqual(
            self.agents.read_text(), "# Other instructions\n\n" + flow.GUIDANCE
        )
        self.assertEqual(self.rules.read_text(), flow.GUIDANCE)

    def test_symlink_target_refused_before_writing(self):
        self.agents.unlink()
        self.agents.symlink_to(self.rules)
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertFalse(self.workflow.exists())

    @patch("git_flow.Client")
    def test_publish_offline_uses_active_feature(self, client):
        other = self.root / "specs/002-other"
        other.mkdir()
        (other / "spec.md").write_text("# Other")
        (other / "tasks.md").write_text("- [ ] T003 Work (depends on 001:T001)")
        with patch("builtins.print") as output:
            flow.publish(self.root)
        self.assertIn("task/001-T001", str(output.call_args_list))
        self.assertNotIn("task/001-T002", str(output.call_args_list))
        self.assertNotIn("task/002-T003", str(output.call_args_list))
        with (
            patch.dict(os.environ, {"SPECIFY_FEATURE_DIRECTORY": str(other)}),
            patch("builtins.print") as output,
        ):
            flow.publish(self.root)
            self.assertIn("task/002-T003", str(output.call_args_list))
        client.assert_not_called()

    def test_bad_feature_and_invalid_dependencies_stop_publication(self):
        for location in ("../001-demo", "specs/001-unknown", "/tmp/001-demo"):
            with (
                patch.dict(os.environ, {"SPECIFY_FEATURE_DIRECTORY": location}),
                self.assertRaises(ValueError),
            ):
                flow.publish(self.root)
        (self.feature / "tasks.md").write_text("- [ ] T001 Work (depends on T004)")
        with self.assertRaises(ValueError):
            flow.publish(self.root)

    def test_origin_requires_exact_github_repo(self):
        for url in [
            "git@github.com:demo/sample.git",
            "https://github.com/demo/sample",
            "ssh://git@github.com/demo/sample.git",
        ]:
            self.assertEqual(flow.repository(url), "demo/sample")
        for url in [
            "https://evil.com/demo/sample",
            "https://github.com.evil.com/demo/sample",
            "https://user:secret@github.com/demo/sample",
            "git@github.com:demo/sample/extra",
            "git@github.com:demo/..",
        ]:
            with self.assertRaises(ValueError):
                flow.repository(url)

    def test_board_setup_respects_existing_configuration(self):
        client = Mock(repo="demo/sample")
        client.rest.return_value = {
            "variables": [{"name": "SPECKIT_PROJECT_NUMBER", "value": "invalid"}]
        }
        with patch("git_flow.setup_board") as create, self.assertRaises(ValueError):
            flow.configure(client, self.root)
        create.assert_not_called()
        self.assertTrue(all(c.args[0] == "GET" for c in client.rest.call_args_list))

    def test_configure_new_project_and_label(self):
        client = Mock(repo="demo/sample")
        client.rest.return_value = {"variables": []}
        client.pages.return_value = []
        client.graphql.return_value = {
            "user": {"projectV2": {"public": False, "closed": False, "field": None}}
        }
        self.config.write_text('{"remote": "upstream", "main": "trunk"}')
        with (
            patch("git_flow.setup_board", return_value=7),
            patch("git_flow.Board") as board,
        ):
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 7, lifecycle=True, statuses=DEFAULTS)
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"remote": "upstream", "main": "trunk", "github": {"project": 7}},
        )
        self.assertNotIn("/actions/variables", str(client.rest.call_args_list[1:]))
        client.rest.assert_any_call(
            "POST", "/labels", {"name": "speckit", "color": "1864AB"}
        )

    def test_configure_migrates_the_actions_variable_once(self):
        client = self.configured_client()
        client.pages.return_value = [{"name": "speckit"}]
        options = [{"id": s, "name": s} for s in STATUSES]
        client.graphql.return_value = {
            "user": {
                "projectV2": {
                    "public": False,
                    "closed": False,
                    "field": {"options": options},
                }
            }
        }
        with patch("git_flow.Board") as board, patch("builtins.print") as output:
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 11, lifecycle=True, statuses=DEFAULTS)
        self.assertEqual(
            json.loads(self.config.read_text()), {"github": {"project": 11}}
        )
        self.assertTrue(all(c.args[0] == "GET" for c in client.rest.call_args_list))
        self.assertIn("SPECKIT_PROJECT_TOKEN", str(output.call_args_list))
        client.rest.reset_mock()
        with (
            patch("git_flow.Board") as board,
            patch("git_flow.setup_board") as new,
        ):
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 11, lifecycle=True, statuses=DEFAULTS)
        new.assert_not_called()
        client.rest.assert_not_called()

    def test_invalid_config_stops_before_remote_reads(self):
        for text in (
            '{"github": {}}',
            '{"github": {"project": 0}}',
            '{"github": {"project": true}}',
            '{"project": 4}',
            '{"remote": "-x"}',
            "[1]",
            "nope",
        ):
            with self.subTest(text=text):
                self.config.write_text(text)
                client = Mock(repo="demo/sample")
                with self.assertRaisesRegex(ValueError, "git-flow.json"):
                    flow.configure(client, self.root)
                self.assertFalse(client.mock_calls)
                self.assertEqual(self.config.read_text(), text)

    def test_configure_refuses_a_linked_config(self):
        target = self.root / "elsewhere.json"
        target.write_text("{}")
        self.config.symlink_to(target)
        client = Mock(repo="demo/sample")
        with self.assertRaisesRegex(ValueError, "linked"):
            flow.configure(client, self.root)
        self.assertFalse(client.mock_calls)
        self.assertEqual(target.read_text(), "{}")


CUSTOM = ("Todo", "Doing", "In Review", "QA", "Done")
MAPPED = {
    "backlog": "Todo",
    "progress": "Doing",
    "review": "In Review",
    "ready": "QA",
    "done": "Done",
}


class ProjectStatusesTests(unittest.TestCase):
    """Setup adopts an owner's private project and imports its Status options once."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"
        self.enterContext(patch("builtins.print"))

    def client(self, options, project=None, user=True):
        client = Mock(owner="demo")
        client.pages.return_value = [{"name": "speckit"}]
        if project is None:
            project = {"id": "project", "public": False, "closed": False}
        if project:
            project = {
                "field": {
                    "id": "status",
                    "options": [
                        {"id": f"o{i}", "name": n} for i, n in enumerate(options)
                    ],
                },
                "items": {
                    "nodes": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                },
                **project,
            }

        def read(query, *, login, number, **page):
            self.assertTrue(query.startswith("query"))
            self.assertEqual(login, "demo")
            return {"user": {"projectV2": project} if user else None}

        client.graphql.side_effect = read
        return client

    def board_reads(self, client):
        return [c for c in client.graphql.call_args_list if "after" in c.kwargs]

    def option_reads(self, client):
        return [c for c in client.graphql.call_args_list if "after" not in c.kwargs]

    def test_adopting_a_custom_project_records_it_and_its_statuses_once(self):
        self.config.write_text('{"remote": "upstream"}')
        client = self.client(CUSTOM)
        flow.configure(client, self.root, project=5)
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"remote": "upstream", "github": {"project": 5}, "statuses": MAPPED},
        )
        self.assertEqual(len(self.option_reads(client)), 1)
        self.assertEqual(self.option_reads(client)[0].kwargs["number"], 5)
        self.assertEqual(len(self.board_reads(client)), 1)
        client.rest.assert_not_called()
        before = self.config.read_bytes()
        client = self.client(["Other", "Names", "Here"])
        client.graphql.side_effect = None
        client.graphql.return_value = {"user": {"projectV2": None}}
        with patch("git_flow.Board") as board:
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 5, lifecycle=True, statuses=MAPPED)
        client.graphql.assert_not_called()
        self.assertEqual(self.config.read_bytes(), before)

    def test_adopting_a_default_project_records_only_the_project(self):
        client = self.client(list(STATUSES))
        flow.configure(client, self.root, project=5)
        self.assertEqual(
            json.loads(self.config.read_text()), {"github": {"project": 5}}
        )

    def test_a_configured_gitlab_host_is_refused_before_github(self):
        text = '{"gitlab": {"board": 3}}'
        self.config.write_text(text)
        client = self.client(CUSTOM)
        for project in (None, 5):
            with (
                self.subTest(project=project),
                self.assertRaisesRegex(
                    ValueError, "Configure one host: .* GitLab board 3"
                ),
            ):
                flow.configure(client, self.root, project=project)
        self.assertFalse(client.mock_calls)
        self.assertEqual(self.config.read_text(), text)

    def test_an_existing_statuses_key_is_never_reimported(self):
        self.config.write_text(json.dumps({"statuses": {"progress": "Doing"}}))
        client = self.client(
            ["Backlog", "Doing", "Code Review", "Ready for Testing", "Done", "Extra"]
        )
        flow.configure(client, self.root, project=5)
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"statuses": {"progress": "Doing"}, "github": {"project": 5}},
        )
        self.assertEqual(self.option_reads(client), [])
        self.assertEqual(len(self.board_reads(client)), 1)

    def test_public_closed_missing_or_foreign_projects_are_refused(self):
        for statuses in (None, {"progress": "Doing"}):
            for project, user in (
                ({"id": "project", "public": True, "closed": False}, True),
                ({"id": "project", "public": False, "closed": True}, True),
                ({"id": "project", "closed": False}, True),
                (False, True),
                (None, False),
            ):
                with self.subTest(statuses=statuses, project=project, user=user):
                    text = json.dumps({"statuses": statuses}) if statuses else "{}"
                    self.config.write_text(text)
                    client = self.client(CUSTOM, project=project, user=user)
                    with self.assertRaisesRegex(
                        RuntimeError, "private, open project #5"
                    ):
                        flow.configure(client, self.root, project=5)
                    self.assertEqual(self.config.read_text(), text)
                    client.pages.assert_not_called()
                    client.rest.assert_not_called()

    def test_a_different_configured_project_is_never_switched(self):
        text = '{"github": {"project": 3}}'
        self.config.write_text(text)
        client = self.client(CUSTOM)
        with self.assertRaisesRegex(ValueError, "project 3"):
            flow.configure(client, self.root, project=5)
        self.assertFalse(client.mock_calls)
        self.assertEqual(self.config.read_text(), text)
        flow.configure(client, self.root, project=3)
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"github": {"project": 3}, "statuses": MAPPED},
        )

    def test_a_configured_project_still_imports_once(self):
        self.config.write_text('{"github": {"project": 11}}')
        client = self.client(CUSTOM)
        flow.configure(client, self.root)
        self.assertEqual(
            json.loads(self.config.read_text()),
            {"github": {"project": 11}, "statuses": MAPPED},
        )
        client.rest.assert_not_called()

    def test_a_new_board_keeps_the_defaults(self):
        client = self.client(list(STATUSES))
        client.rest.return_value = {"variables": []}
        with patch("git_flow.setup_board", return_value=7) as new:
            flow.configure(client, self.root)
        new.assert_called_once_with(client, DEFAULTS)
        self.assertEqual(
            json.loads(self.config.read_text()), {"github": {"project": 7}}
        )

    def test_mapped_names_missing_from_the_board_stop_before_writes(self):
        for text, project in (
            ('{"statuses": {"review": "QA Review"}}', 5),
            ('{"github": {"project": 5}, "statuses": {"review": "QA Review"}}', None),
            ("{}", 5),
        ):
            with self.subTest(text=text):
                self.config.write_text(text)
                options = ["x" * 60, "Doing", "Done"] if text == "{}" else CUSTOM
                client = self.client(options)
                with self.assertRaisesRegex(RuntimeError, "Missing project Status"):
                    flow.configure(client, self.root, project=project)
                self.assertEqual(self.config.read_text(), text)
                client.pages.assert_not_called()

    @patch("git_flow.setup")
    @patch("git_flow.configure")
    @patch.object(Git, "url", autospec=True)
    def test_project_needs_github_and_a_positive_number(self, url, configure, setup):
        url.return_value = "git@github.com:demo/sample.git"
        with patch("git_flow.Path.cwd", return_value=self.root):
            for args in (
                ["setup", "--project", "5"],
                ["setup", "--github", "--project", "0"],
                ["setup", "--github", "--project", "x"],
            ):
                with (
                    self.subTest(args=args),
                    patch("sys.argv", ["git_flow.py", *args]),
                    patch("sys.stderr"),
                    self.assertRaises(SystemExit),
                ):
                    flow.main()
            setup.assert_not_called()
            configure.assert_not_called()
            with (
                patch(
                    "sys.argv", ["git_flow.py", "setup", "--github", "--project", "5"]
                ),
                patch.object(flow.Client, "login", return_value="demo"),
            ):
                flow.main()
        self.assertEqual(configure.call_args.kwargs, {"project": 5})


def git(cwd, *args):
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class SyncTests(unittest.TestCase):
    """Sync runs the GitHub host only when main configures it."""

    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        origin = base / "origin.git"
        git(base, "init", "--quiet", "--bare", "-b", "main", str(origin))
        self.root = base / "work"
        git(base, "clone", "--quiet", str(origin), str(self.root))
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Demo")
        (self.feature / "tasks.md").write_text("- [ ] T001 Reviewed\n")
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"
        self.legacy = self.root / ".specify/github-flow.json"
        self.config.write_text('{"github": {"project": 4}}\n')
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "publish")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        self.main = git(self.root, "rev-parse", "HEAD")
        (self.feature / "tasks.md").write_text(
            "- [ ] T001 Draft\n- [ ] T002 Local only\n"
        )
        git(self.root, "commit", "--quiet", "-am", "unpushed draft")
        self.config.write_text('{"github": {"project": 9}}\n')
        self.client = Mock(repo="demo/sample", owner="demo")
        self.client.login.return_value = "DeMo"
        self.github = self.enterContext(
            patch("git_flow.Client", return_value=self.client)
        )
        self.url = "git@github.com:demo/sample.git"
        self.enterContext(patch.object(Git, "url", side_effect=lambda: self.url))
        self.origin = origin
        self.issues = self.enterContext(patch("git_flow.issues", return_value={}))
        self.flow_sync = self.enterContext(patch("git_flow.flow_sync"))
        self.board = self.enterContext(patch("git_flow.Board"))
        self.output = self.enterContext(patch("builtins.print"))

    def task_branches(self):
        return git(
            self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/task/"
        )

    def publish(self, tasks=None, config=None, legacy=None):
        """Replace main with reviewed tasks and host configuration."""
        git(self.root, "reset", "--quiet", "--hard", self.main)
        if tasks is not None:
            (self.feature / "tasks.md").write_text(tasks)
        for path, text in ((self.config, config), (self.legacy, legacy)):
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(text)
        git(self.root, "add", "--all", ".")
        git(self.root, "commit", "--quiet", "--allow-empty", "-m", "publish")
        git(self.root, "push", "--quiet", "--force", "origin", "HEAD:main")

    def assert_no_github_writes(self):
        self.flow_sync.assert_not_called()
        self.assertEqual(self.task_branches(), "")

    def test_sync_reads_reviewed_main_not_the_working_tree(self):
        flow.sync(self.root)
        self.github.assert_called_with("demo/sample")
        client, board, tasks, known = self.flow_sync.call_args.args
        self.assertIs(client, self.client)
        self.assertEqual([t.text for t in tasks], ["Reviewed"])
        self.board.assert_called_once_with(
            self.client, 4, lifecycle=True, statuses=DEFAULTS
        )
        self.assertIs(board, self.board.return_value)
        self.assertIs(known, self.issues.return_value)
        self.issues.assert_called_once_with(self.client)
        self.assertEqual(
            git(self.origin, "rev-parse", "refs/heads/task/001-T001"), self.main
        )
        self.assertEqual(self.task_branches(), "refs/heads/task/001-T001")
        self.assertNotIn("github.com", str(self.output.call_args_list))
        self.assertEqual(
            self.flow_sync.call_args.kwargs,
            {"statuses": DEFAULTS, "stages": {"001:T001": "backlog"}, "main": "main"},
        )

    def test_sync_passes_git_stages_and_the_configured_main(self):
        tree = self.main + "^{tree}"
        work = git(self.root, "commit-tree", tree, "-p", self.main, "-m", "work")
        merge = git(
            self.root,
            "commit-tree",
            tree,
            "-p",
            self.main,
            "-p",
            work,
            "-m",
            "Merge branch 'task/001-T001'",
        )
        git(self.root, "push", "--quiet", "origin", f"{merge}:refs/heads/trunk")
        self.config.write_text('{"main": "trunk"}\n')
        flow.sync(self.root)
        kwargs = self.flow_sync.call_args.kwargs
        self.assertEqual(kwargs["main"], "trunk")
        self.assertEqual(kwargs["stages"], {"001:T001": "ready"})
        self.assertEqual(self.task_branches(), "")

    def test_sync_maps_statuses_from_reviewed_main(self):
        reviewed = {"review": "In Review", "ready": "QA"}
        config = {"github": {"project": 4}, "statuses": reviewed}
        self.publish(config=json.dumps(config))
        self.config.write_text('{"statuses": {"review": "Draft"}}')
        flow.sync(self.root)
        expected = dict(DEFAULTS, **reviewed)
        self.board.assert_called_once_with(
            self.client, 4, lifecycle=True, statuses=expected
        )
        self.assertEqual(self.flow_sync.call_args.kwargs["statuses"], expected)
        self.assertIn("0 In Review, 0 QA", str(self.output.call_args_list[-2]))
        self.assertIn(
            "0 merged task branches deleted", str(self.output.call_args_list[-1])
        )

    def test_only_the_owner_can_sync(self):
        self.client.login.return_value = "collaborator"
        with self.assertRaisesRegex(ValueError, "owner"):
            flow.sync(self.root)
        self.assert_no_github_writes()
        self.board.assert_not_called()
        self.issues.assert_not_called()
        self.assertEqual(self.client.mock_calls, [unittest.mock.call.login()])

    def test_a_github_remote_without_the_host_syncs_with_git_only(self):
        for config in (None, '{"remote": "origin"}'):
            with self.subTest(config=config):
                self.publish(config=config)
                with patch("git_flow.Client", side_effect=AssertionError("client")):
                    flow.sync(self.root)
                self.issues.assert_not_called()
                self.flow_sync.assert_not_called()
                self.board.assert_not_called()
                self.assertEqual(self.task_branches(), "refs/heads/task/001-T001")
                git(self.origin, "update-ref", "-d", "refs/heads/task/001-T001")

    def test_the_host_needs_a_github_remote_before_any_write(self):
        for url in (None, "https://gitlab.com/demo/sample.git"):
            with self.subTest(url=url):
                self.url = url or str(self.origin)
                with (
                    patch("git_flow.Client", side_effect=AssertionError("client")),
                    self.assertRaisesRegex(ValueError, "GitHub.com"),
                ):
                    flow.sync(self.root)
                self.assert_no_github_writes()
                self.board.assert_not_called()
                self.issues.assert_not_called()

    def test_legacy_config_on_main_still_runs_the_host_with_a_warning(self):
        self.publish(legacy='{"project": 6}\n')
        flow.sync(self.root)
        self.board.assert_called_once_with(
            self.client, 6, lifecycle=True, statuses=DEFAULTS
        )
        self.flow_sync.assert_called_once()
        self.assertIn("run setup", str(self.output.call_args_list))
        self.assertEqual(self.task_branches(), "refs/heads/task/001-T001")

    def test_the_host_key_wins_over_the_legacy_file(self):
        self.publish(config='{"github": {"project": 4}}', legacy='{"project": 6}')
        flow.sync(self.root)
        self.board.assert_called_once_with(
            self.client, 4, lifecycle=True, statuses=DEFAULTS
        )

    def test_tasks_with_closed_issues_get_no_branch(self):
        self.publish(
            tasks="- [ ] T001 Closed\n- [ ] T002 Open\n- [ ] T003 New\n",
            config='{"github": {"project": 4}}',
        )
        self.issues.return_value = {
            "001:T001": {"state": "closed"},
            "001:T002": {"state": "open"},
        }
        flow.sync(self.root)
        self.assertEqual(
            self.task_branches().split(),
            ["refs/heads/task/001-T002", "refs/heads/task/001-T003"],
        )
        self.assertIs(self.flow_sync.call_args.args[3], self.issues.return_value)

    def test_unreadable_github_state_stops_before_branches(self):
        for target in ("board", "issues"):
            with self.subTest(target=target):
                failing = getattr(self, target)
                failing.side_effect = RuntimeError(target)
                with self.assertRaisesRegex(RuntimeError, target):
                    flow.sync(self.root)
                failing.side_effect = None
                self.assert_no_github_writes()

    def test_unsafe_or_invalid_main_stops_before_remote_writes(self):
        cases = {
            "config": {"config": '{"github": {"project": -1}}'},
            "legacy": {"legacy": '{"project": "4"}'},
            "tasks": {"tasks": "- [ ] T001 Work (depends on T009)\n"},
            "link": None,
        }
        for case, changes in cases.items():
            with self.subTest(case=case):
                if changes is None:
                    git(self.root, "reset", "--quiet", "--hard", self.main)
                    (self.root / "specs/002-link").symlink_to("001-demo")
                    git(self.root, "add", ".")
                    git(self.root, "commit", "--quiet", "-m", case)
                    git(self.root, "push", "--quiet", "--force", "origin", "HEAD:main")
                else:
                    self.publish(**changes)
                with self.assertRaises(ValueError):
                    flow.sync(self.root)
                self.github.assert_not_called()
                self.board.assert_not_called()
                self.assert_no_github_writes()


class GitLabSyncTests(unittest.TestCase):
    """Sync runs the GitLab host when reviewed main configures its board."""

    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.origin = base / "origin.git"
        git(base, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        self.root = base / "work"
        git(base, "clone", "--quiet", str(self.origin), str(self.root))
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Demo")
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"
        self.legacy = self.root / ".specify/github-flow.json"
        self.publish("- [ ] T001 Reviewed\n", '{"gitlab": {"board": 7}}\n')
        self.url = "git@gitlab.example.com:group/demo.git"
        self.enterContext(patch.object(Git, "url", side_effect=lambda: self.url))
        self.order = []
        self.client = Mock()
        self.client.require_maintainer.side_effect = lambda: self.order.append(
            "maintainer"
        )
        self.lab = self.enterContext(
            patch("git_flow.gitlab.Client", return_value=self.client)
        )
        self.board = self.enterContext(patch("git_flow.GitLabBoard"))
        self.board.return_value.load.side_effect = lambda: self.order.append("load")
        self.host = self.enterContext(patch("git_flow.GitLabHost"))
        self.known = {}
        self.host.return_value.issues.side_effect = lambda: (
            self.order.append("issues"),
            self.known,
        )[1]
        self.tracker = self.enterContext(patch("spec_kit_git_flow.tracker.sync"))
        self.github = self.enterContext(
            patch("git_flow.Client", side_effect=AssertionError("github"))
        )
        self.github_board = self.enterContext(patch("git_flow.Board"))
        self.github_issues = self.enterContext(patch("git_flow.issues"))
        self.flow_sync = self.enterContext(patch("git_flow.flow_sync"))
        self.output = self.enterContext(patch("builtins.print"))

    def publish(self, tasks, config, legacy=None):
        (self.feature / "tasks.md").write_text(tasks)
        self.config.write_text(config)
        if legacy is None:
            self.legacy.unlink(missing_ok=True)
        else:
            self.legacy.write_text(legacy)
        git(self.root, "add", "--all", ".")
        git(self.root, "commit", "--quiet", "--allow-empty", "-m", "publish")
        git(self.root, "push", "--quiet", "--force", "origin", "HEAD:main")

    def task_branches(self):
        return git(
            self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/task/"
        ).split()

    def assert_no_github(self):
        self.github.assert_not_called()
        self.github_board.assert_not_called()
        self.github_issues.assert_not_called()
        self.flow_sync.assert_not_called()

    def assert_no_writes(self):
        self.tracker.assert_not_called()
        self.assertEqual(self.task_branches(), [])

    def test_sync_selects_gitlab_from_reviewed_main(self):
        self.config.write_text('{"github": {"project": 4}}\n')
        flow.sync(self.root)
        self.lab.assert_called_once_with("gitlab.example.com", "group/demo")
        self.assertEqual(self.order, ["maintainer", "load", "issues"])
        self.board.assert_called_once_with(self.client, 7, DEFAULTS)
        self.host.assert_called_once_with(self.client, "main")
        host, board, tasks, statuses, stages = self.tracker.call_args.args
        self.assertIs(host, self.host.return_value)
        self.assertIs(board, self.board.return_value)
        self.assertEqual([t.text for t in tasks], ["Reviewed"])
        self.assertEqual(statuses, DEFAULTS)
        self.assertEqual(stages, {"001:T001": "backlog"})
        self.assertIs(self.tracker.call_args.kwargs["known"], self.known)
        self.assertEqual(self.task_branches(), ["refs/heads/task/001-T001"])
        self.assert_no_github()
        self.assertNotIn("gitlab.example.com", str(self.output.call_args_list))

    def test_reviewed_statuses_and_main_reach_the_gitlab_host(self):
        reviewed = {"review": "In Review"}
        config = {"gitlab": {"board": 7}, "main": "main", "statuses": reviewed}
        self.publish("- [ ] T001 Reviewed\n", json.dumps(config))
        flow.sync(self.root)
        expected = dict(DEFAULTS, **reviewed)
        self.board.assert_called_once_with(self.client, 7, expected)
        self.assertEqual(self.tracker.call_args.args[3], expected)

    def test_tasks_with_closed_issues_get_no_branch(self):
        self.publish(
            "- [ ] T001 Closed\n- [ ] T002 Open\n- [ ] T003 New\n",
            '{"gitlab": {"board": 7}}',
        )
        self.known = {"001:T001": {"state": "closed"}, "001:T002": {"state": "open"}}
        flow.sync(self.root)
        self.assertEqual(
            self.task_branches(),
            ["refs/heads/task/001-T002", "refs/heads/task/001-T003"],
        )

    def test_the_gitlab_key_wins_over_the_legacy_github_file(self):
        self.publish("- [ ] T001 Reviewed\n", '{"gitlab": {"board": 7}}', "{}")
        flow.sync(self.root)
        self.tracker.assert_called_once()
        self.assert_no_github()
        self.assertNotIn("deprecated", str(self.output.call_args_list))

    def test_invalid_remotes_stop_before_any_write(self):
        for url in (
            str(self.origin),
            "https://user:secret@gitlab.example.com/group/demo.git",
            "https://gitlab.example.com/demo.git",
        ):
            with self.subTest(url=url):
                self.url = url
                with self.assertRaisesRegex(ValueError, "GitLab") as caught:
                    flow.sync(self.root)
                self.assertNotIn("secret", str(caught.exception))
                self.lab.assert_not_called()
                self.board.assert_not_called()
                self.assert_no_writes()
                self.assert_no_github()

    def test_unreadable_gitlab_state_stops_before_branches(self):
        failures = {
            "maintainer": self.client.require_maintainer,
            "load": self.board.return_value.load,
            "issues": self.host.return_value.issues,
        }
        steps = list(failures)
        for name, failing in failures.items():
            with self.subTest(name=name):
                self.order.clear()
                recorded, failing.side_effect = failing.side_effect, RuntimeError(name)
                with self.assertRaisesRegex(RuntimeError, name):
                    flow.sync(self.root)
                failing.side_effect = recorded
                self.assertEqual(self.order, steps[: steps.index(name)])
                self.assert_no_writes()
                self.assert_no_github()

    def test_github_selection_never_builds_a_gitlab_client(self):
        self.publish("- [ ] T001 Reviewed\n", '{"github": {"project": 4}}')
        self.url = "git@github.com:demo/sample.git"
        client = Mock(repo="demo/sample", owner="demo")
        client.login.return_value = "demo"
        self.github.side_effect = None
        self.github.return_value = client
        self.github_issues.return_value = {}
        flow.sync(self.root)
        self.flow_sync.assert_called_once()
        self.github_board.assert_called_once_with(
            client, 4, lifecycle=True, statuses=DEFAULTS
        )
        self.lab.assert_not_called()
        self.board.assert_not_called()
        self.host.assert_not_called()
        self.tracker.assert_not_called()
