import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import git_flow
from spec_kit_git_flow import gitlab

RUN = subprocess.run
REMOTE = "git@gitlab.example.com:group/sub/proj.git"
ENCODED = "group%2Fsub%2Fproj"


def done(stdout="", code=0):
    return subprocess.CompletedProcess([], code, stdout, "token glpat-secret")


def lists(*rows):
    return [
        {"id": i, "position": position, "label": label}
        for i, (position, label) in enumerate(rows)
    ]


def label(name):
    return {"id": 1, "name": name}


class ProjectTests(unittest.TestCase):
    def test_ssh_https_and_self_hosted_forms(self):
        for url, expected in (
            ("git@gitlab.com:group/proj.git", ("gitlab.com", "group/proj")),
            ("git@gitlab.example.com:a/b/c.git", ("gitlab.example.com", "a/b/c")),
            ("gitlab.example.com:a/b", ("gitlab.example.com", "a/b")),
            ("ssh://git@gitlab.com/group/proj.git", ("gitlab.com", "group/proj")),
            ("ssh://git@git.corp:2222/a/b/c.git", ("git.corp", "a/b/c")),
            ("https://gitlab.com/group/sub/proj", ("gitlab.com", "group/sub/proj")),
            ("https://gitlab.com/group/proj.git/", ("gitlab.com", "group/proj")),
            ("https://git.corp:8443/a/b.git", ("git.corp", "a/b")),
            ("https://gitlab.com:443/group/proj", ("gitlab.com", "group/proj")),
            ("http://git.corp/a/b", ("git.corp", "a/b")),
            ("https://code.example.org/team/app", ("code.example.org", "team/app")),
        ):
            with self.subTest(url=url):
                self.assertEqual(gitlab.project(url), expected)

    def test_rejects_credentials_without_echoing_them(self):
        for url in (
            "https://oauth2:glpat-secret@gitlab.com/group/proj.git",
            "https://glpat-secret@gitlab.com/group/proj.git",
            "ssh://git:glpat-secret@gitlab.com/group/proj.git",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError) as caught:
                gitlab.project(url)
            self.assertNotIn("secret", str(caught.exception))
            self.assertNotIn("gitlab.com", str(caught.exception))

    def test_rejects_other_schemes_local_paths_and_short_paths(self):
        for url in (
            "git://gitlab.com/group/proj.git",
            "file:///srv/group/proj.git",
            "/srv/group/proj.git",
            "./group/proj",
            "../proj",
            "C:\\repos\\proj",
            "https://gitlab.com/proj.git",
            "git@gitlab.com:proj.git",
            "https://gitlab.com/group/../proj",
            "https://gitlab.com/group/proj?x=1",
            "https://gitlab.com/group//proj",
            "https://gitlab.com:bad/group/proj",
            "",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError) as caught:
                gitlab.project(url)
            if url:
                self.assertNotIn(url, str(caught.exception))


class ColumnsTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(
            patch("spec_kit_git_flow.gitlab.remote.subprocess.run")
        )

    def respond(self, boards, labels=None):
        replies = [done(json.dumps(boards))]
        if labels is not None:
            replies.append(done(json.dumps(labels)))
        self.run.side_effect = replies

    def test_board_label_lists_in_position_order_then_closed(self):
        self.respond(
            [
                {
                    "id": 4,
                    "lists": lists(
                        (2, label("QA")),
                        (0, label("To Do")),
                        (1, None),
                        (3, {"name": ""}),
                        (1, label("Doing")),
                    ),
                }
            ]
        )
        self.assertEqual(
            gitlab.columns("git@gitlab.com:group/proj.git"),
            (["To Do", "Doing", "QA", "Open", "Closed"], None),
        )
        self.run.assert_called_once()

    def test_first_board_is_the_lowest_id(self):
        self.respond(
            [
                {"id": 9, "lists": lists((0, label("Later")))},
                {"id": 3, "lists": lists((0, label("workflow::Doing")))},
            ]
        )
        columns, _ = gitlab.columns(REMOTE)
        self.assertEqual(columns, ["workflow::Doing", "Open", "Closed"])

    def test_board_of_teams_or_topics_is_not_a_workflow(self):
        self.respond(
            [{"id": 1, "lists": lists((0, label("UX")), (1, label("frontend")))}],
            [{"name": "workflow::To Do"}, {"name": "workflow::Doing"}],
        )
        self.assertEqual(
            gitlab.columns(REMOTE), (["workflow::To Do", "workflow::Doing"], None)
        )
        self.respond(
            [{"id": 1, "lists": lists((0, label("UX")), (1, label("frontend")))}], []
        )
        columns, reason = gitlab.columns(REMOTE)
        self.assertIsNone(columns)
        self.assertIn("workflow", reason)

    def test_hidden_open_list_is_left_out(self):
        self.respond(
            [{"id": 1, "hide_backlog_list": True, "lists": lists((0, label("Doing")))}]
        )
        self.assertEqual(gitlab.columns(REMOTE), (["Doing", "Closed"], None))

    def test_open_is_backlog_only_when_the_board_has_no_backlog_list(self):
        from spec_kit_git_flow.workflow import map_statuses

        self.respond(
            [{"id": 1, "lists": lists((0, label("To Do")), (1, label("Doing")))}]
        )
        self.assertEqual(map_statuses(gitlab.columns(REMOTE)[0])["backlog"], "To Do")
        self.respond(
            [{"id": 1, "lists": lists((0, label("Doing")), (1, label("Review")))}]
        )
        mapping = map_statuses(gitlab.columns(REMOTE)[0])
        self.assertEqual(
            [mapping[s] for s in ("backlog", "progress", "review", "done")],
            ["Open", "Doing", "Review", "Closed"],
        )

    def test_prioritized_scoped_labels_come_first_by_priority(self):
        self.respond(
            [],
            [
                {"name": "workflow::Done", "priority": 9},
                {"name": "workflow::Alpha"},
                {"name": "workflow::To Do", "priority": 1},
                {"name": "workflow::Doing", "priority": 5},
            ],
        )
        self.assertEqual(
            gitlab.columns(REMOTE)[0],
            ["workflow::To Do", "workflow::Doing", "workflow::Done", "workflow::Alpha"],
        )

    def test_argv_is_read_only_glab_api_with_hostname_and_encoded_path(self):
        self.respond([{"id": 1, "lists": lists((0, label("Doing")))}])
        gitlab.columns("https://git.corp:8443/group/sub/proj.git")
        args, kwargs = self.run.call_args
        self.assertEqual(
            args[0],
            [
                "glab",
                "api",
                "--hostname",
                "git.corp",
                f"projects/{ENCODED}/boards?per_page=100",
            ],
        )
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["timeout"], 60)
        self.assertNotIn("shell", kwargs)

    def test_scoped_workflow_labels_when_no_board_lists(self):
        for boards in ([], [{"id": 1, "lists": lists((0, None))}]):
            with self.subTest(boards=boards):
                self.respond(
                    boards,
                    [
                        {"name": "workflow::To Do"},
                        {"name": "frontend"},
                        {"name": "old-workflow::x"},
                        {"name": "workflow::In Review"},
                        {"name": "workflow::Done"},
                    ],
                )
                self.assertEqual(
                    gitlab.columns(REMOTE),
                    (
                        ["workflow::To Do", "workflow::In Review", "workflow::Done"],
                        None,
                    ),
                )
                self.assertEqual(
                    self.run.call_args.args[0][-1],
                    f"projects/{ENCODED}/labels?per_page=100&search=workflow%3A%3A",
                )

    def test_no_lists_and_no_labels_is_none(self):
        self.respond([], [{"name": "bug"}])
        columns, reason = gitlab.columns(REMOTE)
        self.assertIsNone(columns)
        self.assertIn("workflow::", reason)

    def test_failures_are_none_with_a_reason_and_no_secrets(self):
        for effect in (
            FileNotFoundError("glab"),
            subprocess.TimeoutExpired(["glab"], 60),
            [done("", 1)],
            [done("not json")],
            [done('{"message": "404 Project Not Found"}')],
            [done("[1, 2]")],
            [done('[{"id": 1, "lists": "x"}]'), done("{}")],
        ):
            with self.subTest(effect=effect):
                self.run.side_effect = effect
                columns, reason = gitlab.columns(REMOTE)
                self.assertIsNone(columns)
                self.assertTrue(reason)
                for secret in ("glpat", "gitlab.example.com", "group/sub", ENCODED):
                    self.assertNotIn(secret, reason)

    def test_glab_missing_says_so(self):
        self.run.side_effect = FileNotFoundError("glab")
        self.assertIn("glab", gitlab.columns(REMOTE)[1])

    def test_invalid_remote_raises_before_glab(self):
        with self.assertRaises(ValueError):
            gitlab.columns("https://user:glpat-secret@gitlab.com/a/b")
        self.run.assert_not_called()


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"
        RUN(["git", "init", "-q", str(self.root)], check=True)
        RUN(
            ["git", "-C", str(self.root), "remote", "add", "origin", REMOTE], check=True
        )
        self.glab = []
        self.reply = done(
            json.dumps(
                [
                    {
                        "id": 2,
                        "lists": lists(
                            (0, label("Todo")), (1, label("Doing")), (2, label("QA"))
                        ),
                    }
                ]
            )
        )

    def fake(self, argv, *args, **kwargs):
        if argv[0] == "glab":
            self.glab.append(argv)
            return self.reply
        return RUN(argv, *args, **kwargs)

    def cli(self, *argv):
        out, err = self.out, self.err = io.StringIO(), io.StringIO()
        with (
            patch("subprocess.run", side_effect=self.fake),
            patch("git_flow.Path.cwd", return_value=self.root),
            patch("sys.argv", ["git_flow.py", "setup", *argv]),
            patch("git_flow.Client", side_effect=AssertionError("GitHub call")),
            patch.dict(os.environ, {"SPECIFY_FEATURE_DIRECTORY": ""}),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            git_flow.main()
        return out.getvalue() + err.getvalue()

    def test_imports_statuses_once_without_printing_the_remote(self):
        out = self.cli("--gitlab")
        self.assertEqual(
            json.loads(self.config.read_text(encoding="utf-8")),
            {
                "statuses": {
                    "backlog": "Todo",
                    "progress": "Doing",
                    "review": "Doing",
                    "ready": "QA",
                    "done": "Closed",
                }
            },
        )
        self.assertIn("the GitLab board", out)
        self.assertEqual(
            self.glab[0][:4], ["glab", "api", "--hostname", "gitlab.example.com"]
        )
        before = self.config.read_bytes()
        out += self.cli("--gitlab")
        self.assertEqual(self.config.read_bytes(), before)
        self.assertIn("already set", out)
        self.assertEqual(len(self.glab), 1)
        for secret in (REMOTE, "group/sub", ENCODED, "glpat"):
            self.assertNotIn(secret, out)

    def test_glab_failure_keeps_defaults_and_succeeds(self):
        self.reply = done("", 1)
        out = self.cli("--gitlab")
        self.assertFalse(self.config.exists())
        self.assertIn("default statuses", out)
        self.assertTrue((self.root / "AGENTS.md").exists())
        self.assertNotIn(REMOTE, out)
        self.assertNotIn("glpat", out)

    def test_set_statuses_never_contact_gitlab(self):
        for text in ('{"statuses": {}}', '{"statuses": {"progress": "Doing"}}'):
            with self.subTest(text=text):
                self.config.write_text(text, encoding="utf-8")
                out = self.cli("--gitlab")
                self.assertEqual(self.glab, [])
                self.assertIn("already set", out)
                self.assertEqual(self.config.read_text(encoding="utf-8"), text)

    def test_a_configured_github_board_must_have_the_mapped_names(self):
        text = '{"github": {"project": 5}}'
        self.config.write_text(text, encoding="utf-8")
        client = object()
        missing = RuntimeError("Missing project Status options: Todo, Doing")
        with (
            patch("git_flow.github_client", return_value=client) as owner,
            patch("git_flow.Board", side_effect=missing) as board,
            self.assertRaises(SystemExit) as caught,
        ):
            self.cli("--gitlab")
        self.assertEqual(caught.exception.code, 1)
        self.assertIn(
            "Missing project Status options: Todo, Doing", self.err.getvalue()
        )
        self.assertNotIn("usage:", self.err.getvalue())
        self.assertEqual(self.config.read_text(encoding="utf-8"), text)
        owner.assert_called_once_with(REMOTE)
        mapped = {
            "backlog": "Todo",
            "progress": "Doing",
            "review": "Doing",
            "ready": "QA",
            "done": "Closed",
        }
        board.assert_called_once_with(client, 5, lifecycle=True, statuses=mapped)
        with (
            patch("git_flow.github_client", return_value=client),
            patch("git_flow.Board") as board,
        ):
            self.cli("--gitlab")
        self.assertEqual(
            json.loads(self.config.read_text(encoding="utf-8")),
            {"github": {"project": 5}, "statuses": mapped},
        )

    def test_without_a_github_board_gitlab_import_never_contacts_github(self):
        with patch("git_flow.github_client", side_effect=AssertionError("GitHub")):
            self.cli("--gitlab")
        self.assertIn("statuses", json.loads(self.config.read_text(encoding="utf-8")))

    def test_plain_setup_does_not_call_glab(self):
        self.cli()
        self.assertEqual(self.glab, [])

    def test_gitlab_and_github_together_is_an_argparse_error(self):
        with self.assertRaises(SystemExit) as caught:
            self.cli("--gitlab", "--github")
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("not allowed with", self.err.getvalue())
        self.assertEqual(self.glab, [])
        self.assertFalse((self.root / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main()
