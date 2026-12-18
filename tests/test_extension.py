import base64
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import github_flow as flow
from spec_kit_github_flow.board import STATUSES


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
        self.feature = self.root / "specs/001-demo"
        self.feature.mkdir(parents=True)
        (self.feature / "spec.md").write_text("# Feature")
        (self.feature / "tasks.md").write_text("- [ ] T001 Work\n- [x] T002 Shipped\n")
        (self.root / ".specify/feature.json").write_text(
            json.dumps({"feature_directory": "specs/001-demo"})
        )

    @patch("github_flow.configure")
    @patch("github_flow.dispatch")
    @patch("github_flow.subprocess.run")
    def test_cli_targets_the_consumers_origin(self, run, dispatch, configure):
        run.return_value = Mock(returncode=0, stdout="git@github.com:demo/sample.git\n")
        with patch("github_flow.Path.cwd", return_value=self.root):
            for args in (["setup"], ["publish"]):
                with patch("sys.argv", ["github_flow.py", *args]):
                    flow.main()
            run.assert_not_called()
            for args in (["setup", "--github"], ["sync"]):
                with patch("sys.argv", ["github_flow.py", *args]):
                    flow.main()
        self.assertEqual(configure.call_args.args[0].repo, "demo/sample")
        self.assertEqual(dispatch.call_args.args[1].repo, "demo/sample")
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
        flow.configure(client)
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
                    flow.configure(client)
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

    def test_local_setup_preserves_guidance_and_installs_once(self):
        flow.setup(self.root)
        first = [p.read_bytes() for p in (self.rules, self.agents, self.workflow)]
        flow.setup(self.root)
        self.assertEqual(
            first, [p.read_bytes() for p in (self.rules, self.agents, self.workflow)]
        )
        self.assertIn("# Existing constitution", self.rules.read_text())
        self.assertIn("# Other instructions", self.agents.read_text())
        self.assertIn("Ready for Testing", self.rules.read_text())
        self.assertRegex(
            self.workflow.read_text(), r"colinlemus/spec-kit-github-flow@[a-f0-9]{40}\s"
        )
        self.assertNotIn("REPLACE_WITH", self.workflow.read_text())

    def test_setup_upgrades_only_exact_released_workflows(self):
        previous = (Path(__file__).parent / "fixtures/v0.2.0.yml").read_text()
        original = previous.replace(
            "name: Spec Kit GitHub Flow", "name: Spec Kit tasks"
        ).replace(
            "colinlemus/spec-kit-github-flow@141f9bca43ecc59e6b762049ac722ca3dc582195",
            "colinlemus/speckit-github@59be63b7727fbdc1dcf16414bc8b7bcf32f4b749",
        )
        v030 = flow.workflow().replace(
            flow.ACTION, "e1911b8231e0ddbf6035e80855747056cad9da70"
        )
        efficient_sync = flow.workflow().replace(
            flow.ACTION, "cf38509f1b664aeb2a902b0c786cebc7fc626af0"
        )
        lean_github_reads = flow.workflow().replace(
            flow.ACTION, "d79e7cc6b293695acdfd12507d07487c0469558c"
        )
        bounded_markdown = flow.workflow().replace(
            flow.ACTION, "8f7a1be30cd93c8697311943cff145a361c9a7b8"
        )
        self.workflow.parent.mkdir(parents=True)
        for old in (
            original,
            previous,
            v030,
            efficient_sync,
            lean_github_reads,
            bounded_markdown,
        ):
            for altered in (old + "custom: keep\n", old.replace("@", "@unknown")):
                self.workflow.write_text(altered)
                with self.assertRaises(ValueError):
                    flow.setup(self.root)
                self.assertEqual(self.workflow.read_text(), altered)
            self.workflow.write_text(old)
            flow.setup(self.root)
            self.assertNotEqual(self.workflow.read_text(), old)
            self.assertEqual(self.workflow.read_text(), flow.workflow())
            flow.setup(self.root)
            self.assertEqual(self.workflow.read_text(), flow.workflow())

    def test_crlf_upgrade_and_dispatch_preserve_customizations(self):
        self.workflow.parent.mkdir(parents=True)
        old = (Path(__file__).parent / "fixtures/v0.2.0.yml").read_text()
        mixed = old.replace("\n", "\r\n", 1).encode()
        self.workflow.write_bytes(mixed)
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertEqual(self.workflow.read_bytes(), mixed)

        self.workflow.write_bytes(old.replace("\n", "\r\n").encode())
        flow.setup(self.root)
        expected = flow.workflow().encode()
        self.assertEqual(self.workflow.read_bytes(), expected)
        checkout = expected.replace(b"\n", b"\r\n")
        self.workflow.write_bytes(checkout)
        flow.setup(self.root)
        self.assertEqual(self.workflow.read_bytes(), checkout)
        client = Mock(repo="demo/sample")
        client.rest.return_value = {"content": base64.b64encode(expected).decode()}
        flow.dispatch(self.root, client)
        client.rest.assert_called_with(
            "POST", "/actions/workflows/speckit.yml/dispatches", {"ref": "main"}
        )

    def test_public_pr_handler_is_scoped_and_matches_this_installation(self):
        text = flow.workflow()
        self.assertNotIn("pull_request_target", text)
        self.assertIn("  pull_request:\n", text)
        self.assertIn("synchronize", text)
        sync, reference = text.split("\n  reference:\n")
        self.assertIn("pull-requests: read", sync)
        self.assertIn("head.repo.full_name == github.repository", reference)
        self.assertIn("startsWith(github.head_ref, 'task/')", reference)
        self.assertIn("pull-requests: write", reference)
        self.assertNotIn("contents: write", reference)
        self.assertNotIn("checkout", reference)
        self.assertEqual((Path(flow.__file__).parent / flow.WORKFLOW).read_text(), text)

    def test_never_overwrite_another_workflow(self):
        self.workflow.parent.mkdir(parents=True)
        self.workflow.write_text("another workflow")
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertEqual(self.workflow.read_text(), "another workflow")
        self.assertEqual(self.rules.read_text(), "# Existing constitution\n")

    def test_symlink_target_refused_before_writing(self):
        self.agents.unlink()
        self.agents.symlink_to(self.rules)
        with self.assertRaises(ValueError):
            flow.setup(self.root)
        self.assertFalse(self.workflow.exists())

    @patch("github_flow.Client")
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
        with patch("github_flow.setup_board") as create, self.assertRaises(ValueError):
            flow.configure(client)
        create.assert_not_called()
        self.assertTrue(all(c.args[0] == "GET" for c in client.rest.call_args_list))

    def test_configure_new_project_and_label(self):
        client = Mock(repo="demo/sample")
        client.rest.return_value = {"variables": []}
        client.pages.return_value = []
        with patch("github_flow.setup_board", return_value=7):
            flow.configure(client)
        client.rest.assert_any_call(
            "POST",
            "/actions/variables",
            {"name": "SPECKIT_PROJECT_NUMBER", "value": "7"},
        )
        client.rest.assert_any_call(
            "POST", "/labels", {"name": "speckit", "color": "1864AB"}
        )

    def test_matching_published_workflow_dispatches_main_only(self):
        client = Mock(repo="demo/sample")
        flow.setup(self.root)
        client.rest.return_value = {
            "content": base64.b64encode(self.workflow.read_bytes()).decode()
        }
        flow.dispatch(self.root, client)
        client.rest.assert_called_with(
            "POST", "/actions/workflows/speckit.yml/dispatches", {"ref": "main"}
        )

    def test_dispatch_checks_origin_and_published_workflow(self):
        client = Mock()
        flow.setup(self.root)
        client.rest.return_value = {"sha": "different"}
        with self.assertRaises(ValueError):
            flow.dispatch(self.root, client)
        self.assertFalse(
            any(call.args[0] == "POST" for call in client.rest.call_args_list)
        )
