import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import git_flow as flow
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.github.board import STATUSES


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
        self.config = self.root / ".specify/github-flow.json"
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Feature")
        (self.feature / "tasks.md").write_text("- [ ] T001 Work\n- [x] T002 Shipped\n")
        (self.root / ".specify/feature.json").write_text(
            json.dumps({"feature_directory": "specs/001-demo"})
        )

    @patch("git_flow.configure")
    @patch("git_flow.sync")
    @patch("git_flow.subprocess.run")
    def test_cli_targets_the_consumers_origin(self, run, sync, configure):
        run.return_value = Mock(returncode=0, stdout="git@github.com:demo/sample.git\n")
        with patch("git_flow.Path.cwd", return_value=self.root):
            for args in (["setup"], ["publish"]):
                with patch("sys.argv", ["git_flow.py", *args]):
                    flow.main()
            run.assert_not_called()
            for args in (["setup", "--github"], ["sync"]):
                with patch("sys.argv", ["git_flow.py", *args]):
                    flow.main()
        self.assertEqual(configure.call_args.args[0].repo, "demo/sample")
        self.assertEqual(configure.call_args.args[1], self.root)
        sync.assert_called_once_with(self.root)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["git", "remote", "get-url", "origin"])

    def configured_client(self):
        client = Mock(owner="demo")
        client.rest.return_value = {
            "variables": [{"name": "SPECKIT_PROJECT_NUMBER", "value": "11"}]
        }
        return client

    def test_setup_reads_only_one_project_page_for_10000_cards(self):
        def read(query, *, login, number, after):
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
        self.assertEqual(client.graphql.call_count, 1)
        self.assertIsNone(client.graphql.call_args.kwargs["after"])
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
                client.graphql.assert_called_once()
                self.assertTrue(client.graphql.call_args.args[0].startswith("query"))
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
            self.assertEqual(text.count("## Spec Kit GitHub Flow"), 1)
            self.assertIn("sync command on reviewed main", text)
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

    def test_released_guidance_is_replaced_and_custom_guidance_kept(self):
        old = flow.RELEASED_GUIDANCE[0]
        self.agents.write_text("# Other instructions\n\n" + old + "\n## Later\n")
        custom = "# Rules\n\n## Spec Kit GitHub Flow\n\nOur own process.\n"
        self.rules.write_text(custom)
        with patch("builtins.print") as output:
            flow.setup(self.root)
        self.assertEqual(
            self.agents.read_text(),
            "# Other instructions\n\n" + flow.GUIDANCE + "\n## Later\n",
        )
        self.assertEqual(self.rules.read_text(), custom)
        self.assertIn("customized", str(output.call_args_list))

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
        with patch("git_flow.setup_board", return_value=7):
            flow.configure(client, self.root)
        self.assertEqual(json.loads(self.config.read_text()), {"project": 7})
        self.assertNotIn("/actions/variables", str(client.rest.call_args_list[1:]))
        client.rest.assert_any_call(
            "POST", "/labels", {"name": "speckit", "color": "1864AB"}
        )

    def test_configure_migrates_the_actions_variable_once(self):
        client = self.configured_client()
        client.pages.return_value = [{"name": "speckit"}]
        with patch("git_flow.Board") as board, patch("builtins.print") as output:
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 11, lifecycle=True)
        self.assertEqual(json.loads(self.config.read_text()), {"project": 11})
        self.assertTrue(all(c.args[0] == "GET" for c in client.rest.call_args_list))
        self.assertIn("SPECKIT_PROJECT_TOKEN", str(output.call_args_list))
        client.rest.reset_mock()
        with (
            patch("git_flow.Board") as board,
            patch("git_flow.setup_board") as new,
        ):
            flow.configure(client, self.root)
        board.assert_called_once_with(client, 11, lifecycle=True)
        new.assert_not_called()
        client.rest.assert_not_called()

    def test_invalid_config_stops_before_remote_reads(self):
        for text in ("{}", '{"project": 0}', '{"project": true}', "[1]", "nope"):
            with self.subTest(text=text):
                self.config.write_text(text)
                client = Mock(repo="demo/sample")
                with self.assertRaisesRegex(ValueError, "github-flow.json"):
                    flow.configure(client, self.root)
                self.assertFalse(client.mock_calls)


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
    """Sync reads only reviewed main and lets only the owner write."""

    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        origin = base / "origin.git"
        git(base, "init", "--quiet", "--bare", "-b", "main", str(origin))
        self.root = base / "work"
        git(base, "clone", "--quiet", str(origin), str(self.root))
        feature = self.root / "specs/001-demo"
        feature.mkdir(parents=True)
        (feature / "spec.md").write_text("# Demo")
        (feature / "tasks.md").write_text("- [ ] T001 Reviewed\n")
        (self.root / ".specify").mkdir()
        (self.root / ".specify/github-flow.json").write_text('{"project": 4}\n')
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "publish")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        self.main = git(self.root, "rev-parse", "HEAD")
        (feature / "tasks.md").write_text("- [ ] T001 Draft\n- [ ] T002 Local only\n")
        git(self.root, "commit", "--quiet", "-am", "unpushed draft")
        (self.root / ".specify/github-flow.json").write_text('{"project": 9}\n')
        self.client = Mock(repo="demo/sample", owner="demo")
        self.client.login.return_value = "DeMo"
        self.github = self.enterContext(
            patch("git_flow.Client", return_value=self.client)
        )
        self.enterContext(
            patch.object(Git, "url", return_value="git@github.com:demo/sample.git")
        )
        self.origin = origin
        self.flow_sync = self.enterContext(patch("git_flow.flow_sync"))
        self.board = self.enterContext(patch("git_flow.Board"))
        self.enterContext(patch("builtins.print"))

    def task_branches(self):
        return git(
            self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/task/"
        )

    def test_sync_reads_reviewed_main_not_the_working_tree(self):
        flow.sync(self.root)
        self.github.assert_called_once_with("demo/sample")
        client, board, tasks = self.flow_sync.call_args.args
        self.assertIs(client, self.client)
        self.assertEqual([t.text for t in tasks], ["Reviewed"])
        self.board.assert_called_once_with(self.client, 4, lifecycle=True)
        self.assertIs(board, self.board.return_value)
        self.assertEqual(
            git(self.origin, "rev-parse", "refs/heads/task/001-T001"), self.main
        )
        self.assertEqual(self.task_branches(), "refs/heads/task/001-T001")

    def test_only_the_owner_can_sync(self):
        self.client.login.return_value = "collaborator"
        with self.assertRaisesRegex(ValueError, "owner"):
            flow.sync(self.root)
        self.assertEqual(git(self.root, "for-each-ref", "refs/git-flow"), "")
        self.assertEqual(self.task_branches(), "")
        self.flow_sync.assert_not_called()
        self.board.assert_not_called()
        self.assertEqual(self.client.mock_calls, [unittest.mock.call.login()])

    def test_other_hosts_sync_with_git_only(self):
        with (
            patch.object(Git, "url", return_value=str(self.origin)),
            patch("git_flow.Client", side_effect=AssertionError("GitHub client")),
        ):
            flow.sync(self.root)
        self.flow_sync.assert_not_called()
        self.board.assert_not_called()
        self.assertEqual(self.task_branches(), "refs/heads/task/001-T001")

    def test_missing_config_on_main_syncs_without_a_board(self):
        git(self.root, "rm", "--quiet", "-f", ".specify/github-flow.json")
        git(self.root, "commit", "--quiet", "-m", "drop config")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        flow.sync(self.root)
        self.board.assert_not_called()
        self.assertIsNone(self.flow_sync.call_args.args[1])

    def test_unsafe_or_invalid_main_stops_before_remote_writes(self):
        cases = {
            "config": ('{"project": -1}', ValueError),
            "link": (None, ValueError),
        }
        for case, (config, error) in cases.items():
            with self.subTest(case=case):
                git(self.root, "reset", "--quiet", "--hard", self.main)
                if config:
                    (self.root / ".specify/github-flow.json").write_text(config)
                else:
                    (self.root / "specs/002-link").symlink_to("001-demo")
                git(self.root, "add", ".")
                git(self.root, "commit", "--quiet", "-m", case)
                git(self.root, "push", "--quiet", "--force", "origin", "HEAD:main")
                with self.assertRaises(error):
                    flow.sync(self.root)
                self.flow_sync.assert_not_called()
                self.board.assert_not_called()
                self.assertEqual(self.task_branches(), "")


class RunSyncTests(unittest.TestCase):
    def test_board_is_optional_and_catalog_is_validated_before_reads(self):
        client = Mock(repo="demo/sample", owner="demo")
        specs = Path(self.enterContext(TemporaryDirectory())) / "specs"
        folder = specs / "001-demo"
        folder.mkdir(parents=True)
        (folder / "spec.md").write_text("# Demo")
        (folder / "tasks.md").write_text("- [ ] T001 Work")
        with (
            patch("git_flow.flow_sync") as sync,
            patch("git_flow.Board") as board,
            patch("builtins.print") as output,
        ):
            flow.run_sync(client, specs, None)
        board.assert_not_called()
        self.assertIsNone(sync.call_args.args[1])
        self.assertIn("skipping board", str(output.call_args_list))
        with (
            patch("git_flow.flow_sync") as sync,
            patch("git_flow.Board") as board,
        ):
            flow.run_sync(client, specs, 4)
        board.assert_called_once_with(client, 4, lifecycle=True)
        self.assertIs(sync.call_args.args[1], board.return_value)
        (folder / "tasks.md").write_text("- [ ] T001 Work (depends on T009)")
        with (
            patch("git_flow.flow_sync") as sync,
            patch("git_flow.Board") as board,
            self.assertRaises(ValueError),
        ):
            flow.run_sync(client, specs, 4)
        board.assert_not_called()
        sync.assert_not_called()
        self.assertFalse(client.mock_calls)
