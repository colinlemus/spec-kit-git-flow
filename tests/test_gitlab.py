import copy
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


def board(id, name, *names, hide=False):
    rows = [
        {"id": 500 + i, "position": i, "label": {"id": 1000 + i, "name": n}}
        for i, n in enumerate(names)
    ]
    return {"id": id, "name": name, "hide_backlog_list": hide, "lists": rows}


TEAM = board(4, "Team", "Todo", "Doing", "QA")
TOPICS = board(1, "Topics", "UX", "frontend")
TEAM_STATUSES = {
    "backlog": "Todo",
    "progress": "Doing",
    "review": "Doing",
    "ready": "QA",
    "done": "Closed",
}
CREATED_STATUSES = {
    "backlog": "Backlog",
    "progress": "In Progress",
    "review": "Code Review",
    "ready": "Ready for Testing",
    "done": "Closed",
}
DENIED = (
    "GitLab user demo needs Maintainer or Owner access to this project "
    "(access level 30, needs 40)"
)


class NotFound(RuntimeError):
    pass


class Host:
    """A fake GitLab project client recording every call."""

    def __init__(self, boards=(), labels=(), level=40):
        self.boards = {b["id"]: copy.deepcopy(b) for b in boards}
        self.labels = [{"id": 900 + i, "name": n} for i, n in enumerate(labels)]
        self.level = level
        self.calls = []
        self.next = 70

    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "PUT", "DELETE")]

    def require_maintainer(self):
        self.calls.append(("ACCESS",))
        if self.level < 40:
            raise RuntimeError(DENIED)

    def get(self, endpoint, params=None):
        self.calls.append(("GET", endpoint))
        _, id = endpoint.split("/")
        if int(id) not in self.boards:
            raise NotFound("HTTP 404")
        return copy.deepcopy(self.boards[int(id)])

    def pages(self, endpoint, params=None):
        self.calls.append(("PAGES", endpoint))
        rows = {"boards": list(self.boards.values()), "labels": self.labels}
        return iter(copy.deepcopy(rows[endpoint]))

    def post(self, endpoint, data):
        if ("ACCESS",) not in self.calls:
            raise AssertionError("write before the access check")
        self.calls.append(("POST", endpoint, data))
        self.next += 1
        if endpoint == "boards":
            self.boards[self.next] = board(self.next, data["name"])
            return copy.deepcopy(self.boards[self.next])
        if endpoint == "labels":
            self.labels.append({"id": self.next, "name": data["name"]})
            return copy.deepcopy(self.labels[-1])
        _, id, _ = endpoint.split("/")
        found = next(r for r in self.labels if r["id"] == data["label_id"])
        rows = self.boards[int(id)]["lists"]
        row = {"id": self.next, "position": len(rows), "label": dict(found)}
        rows.append(row)
        return row


class ConfigureTests(unittest.TestCase):
    """setup --gitlab adopts or creates the board, records it and imports once."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"

    def run_setup(self, client, board=None):
        out = io.StringIO()
        with redirect_stdout(out):
            git_flow.configure_gitlab(client, self.root, board=board)
        text = out.getvalue()
        for secret in ("http", "://", "gitlab.com", "glab api"):
            self.assertNotIn(secret, text)
        return text

    def saved(self):
        return json.loads(self.config.read_text(encoding="utf-8"))

    def test_creates_the_board_records_it_and_imports_its_statuses(self):
        client = Host()
        out = self.run_setup(client)
        self.assertEqual(
            self.saved(), {"gitlab": {"board": 71}, "statuses": CREATED_STATUSES}
        )
        writes = client.writes()
        self.assertEqual(writes[0], ("POST", "boards", {"name": "Spec Kit Git Flow"}))
        self.assertEqual(
            [c[2]["name"] for c in writes if c[1] == "labels"],
            ["Backlog", "In Progress", "Code Review", "Ready for Testing", "speckit"],
        )
        self.assertEqual(
            writes[-1], ("POST", "labels", {"name": "speckit", "color": "#1864AB"})
        )
        self.assertEqual(len([c for c in writes if c[1] == "boards/71/lists"]), 4)
        self.assertLess(client.calls.index(("ACCESS",)), client.calls.index(writes[0]))
        self.assertIn("Created GitLab board Spec Kit Git Flow (#71)", out)
        self.assertIn("Imported statuses from GitLab board #71", out)
        self.assertIn("GitLab board #71\n", out)
        self.assertIn("Review and commit .specify/git-flow.json", out)

    def test_rerunning_keeps_the_config_and_never_reimports(self):
        client = Host()
        self.run_setup(client)
        before = self.config.read_bytes()
        client.calls.clear()
        with (
            patch("git_flow.gitlab_board.setup_board", side_effect=AssertionError),
            patch("git_flow.gitlab_board.columns", side_effect=AssertionError),
        ):
            out = self.run_setup(client)
            self.run_setup(client, board=71)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(client.writes(), [])
        self.assertIn("GitLab board #71", out)

    def test_adopting_a_working_team_board_is_read_only(self):
        self.config.write_text('{"remote": "upstream"}', encoding="utf-8")
        client = Host([TOPICS, TEAM], ["Todo", "Doing", "QA", "speckit"])
        out = self.run_setup(client, board=4)
        self.assertEqual(
            self.saved(),
            {"remote": "upstream", "gitlab": {"board": 4}, "statuses": TEAM_STATUSES},
        )
        self.assertEqual(client.writes(), [])
        self.assertIn("Using GitLab board Team (#4)", out)

    def test_the_first_working_board_is_chosen(self):
        client = Host([TOPICS, TEAM], ["Todo", "Doing", "QA"])
        self.run_setup(client)
        self.assertEqual(self.saved()["gitlab"], {"board": 4})
        self.assertEqual(
            client.writes(),
            [("POST", "labels", {"name": "speckit", "color": "#1864AB"})],
        )

    def test_a_board_without_the_mapped_lists_stops_before_local_writes(self):
        for text, chosen, missing in (
            (
                None,
                1,
                "Backlog, In Progress, Code Review, Ready for Testing",
            ),
            (
                '{"statuses": {"review": "QA Review"}}',
                4,
                "Backlog, In Progress, QA Review, Ready for Testing",
            ),
        ):
            with self.subTest(text=text):
                if text is None:
                    self.config.unlink(missing_ok=True)
                else:
                    self.config.write_text(text, encoding="utf-8")
                client = Host([TOPICS, TEAM])
                with (
                    redirect_stdout(io.StringIO()),
                    self.assertRaisesRegex(
                        RuntimeError, f"board {chosen} has no label list for: {missing}"
                    ),
                ):
                    git_flow.configure_gitlab(client, self.root, board=chosen)
                if text is None:
                    self.assertFalse(self.config.exists())
                else:
                    self.assertEqual(self.config.read_text(encoding="utf-8"), text)
                self.assertEqual(client.writes(), [])

    def test_existing_statuses_are_never_reimported(self):
        settings = {"remote": "upstream", "main": "trunk", "statuses": TEAM_STATUSES}
        self.config.write_text(json.dumps(settings), encoding="utf-8")
        client = Host([TEAM], ["Todo", "Doing", "QA", "speckit"])
        with patch("git_flow.gitlab_board.columns", side_effect=AssertionError):
            out = self.run_setup(client)
        self.assertEqual(self.saved(), {**settings, "gitlab": {"board": 4}})
        self.assertNotIn("Imported", out)

    def test_the_speckit_label_is_created_only_when_missing(self):
        client = Host([TEAM], ["Todo", "Doing", "QA", "SpecKit"])
        self.run_setup(client)
        self.assertEqual(client.writes(), [])

    def test_a_configured_github_host_is_refused(self):
        text = '{"github": {"project": 5}}'
        self.config.write_text(text, encoding="utf-8")
        for chosen in (None, 4):
            with self.subTest(board=chosen):
                client = Host([TEAM])
                with self.assertRaisesRegex(
                    ValueError, "Configure one host: .* GitHub project 5"
                ):
                    git_flow.configure_gitlab(client, self.root, board=chosen)
                self.assertEqual(client.calls, [])
                self.assertEqual(self.config.read_text(encoding="utf-8"), text)

    def test_a_configured_board_is_never_switched(self):
        text = '{"gitlab": {"board": 3}}'
        self.config.write_text(text, encoding="utf-8")
        client = Host([TEAM, board(3, "Ours", "Todo", "Doing", "QA")], ["speckit"])
        with self.assertRaisesRegex(
            ValueError, "names GitLab board 3; refusing to switch to board 4"
        ):
            git_flow.configure_gitlab(client, self.root, board=4)
        self.assertEqual(client.calls, [])
        self.assertEqual(self.config.read_text(encoding="utf-8"), text)
        self.run_setup(client, board=3)
        self.assertEqual(
            self.saved(), {"gitlab": {"board": 3}, "statuses": TEAM_STATUSES}
        )
        self.assertEqual(client.writes(), [])

    def test_a_non_maintainer_is_refused_before_any_write(self):
        for text in (None, '{"remote": "upstream"}'):
            with self.subTest(text=text):
                if text is not None:
                    self.config.write_text(text, encoding="utf-8")
                client = Host(level=30)
                with self.assertRaisesRegex(RuntimeError, "Maintainer or Owner"):
                    git_flow.configure_gitlab(client, self.root)
                self.assertEqual(client.calls, [("ACCESS",)])
                if text is None:
                    self.assertFalse(self.config.exists())
                else:
                    self.assertEqual(self.config.read_text(encoding="utf-8"), text)

    def test_invalid_config_stops_before_gitlab(self):
        for text in ('{"gitlab": {}}', '{"gitlab": {"board": 0}}', "nope"):
            with self.subTest(text=text):
                self.config.write_text(text, encoding="utf-8")
                client = Host()
                with self.assertRaisesRegex(ValueError, "git-flow.json"):
                    git_flow.configure_gitlab(client, self.root)
                self.assertEqual(client.calls, [])
                self.assertEqual(self.config.read_text(encoding="utf-8"), text)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / ".specify").mkdir()
        self.config = self.root / ".specify/git-flow.json"
        self.agents = self.root / "AGENTS.md"
        RUN(["git", "init", "-q", str(self.root)], check=True)
        RUN(
            ["git", "-C", str(self.root), "remote", "add", "origin", REMOTE], check=True
        )
        self.glab = []
        self.host = Host([TEAM], ["Todo", "Doing", "QA"])
        self.client = self.enterContext(
            patch("git_flow.gitlab.Client", return_value=self.host)
        )

    def fake(self, argv, *args, **kwargs):
        if argv[0] == "glab":
            self.glab.append(argv)
            raise AssertionError("glab")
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

    def failed(self, code, *argv):
        with self.assertRaises(SystemExit) as caught:
            self.cli(*argv)
        self.assertEqual(caught.exception.code, code)
        return self.err.getvalue()

    def test_setup_gitlab_configures_the_host_without_printing_the_remote(self):
        out = self.cli("--gitlab")
        self.client.assert_called_once_with("gitlab.example.com", "group/sub/proj")
        self.assertEqual(
            json.loads(self.config.read_text(encoding="utf-8")),
            {"gitlab": {"board": 4}, "statuses": TEAM_STATUSES},
        )
        self.assertTrue(self.agents.exists())
        self.assertIn("GitLab board #4", out)
        self.assertEqual(self.glab, [])
        for secret in (REMOTE, "group/sub", ENCODED, "gitlab.example.com", "http"):
            self.assertNotIn(secret, out)

    def test_the_board_option_reaches_configure(self):
        with patch("git_flow.configure_gitlab") as configure:
            self.cli("--gitlab", "--board", "4")
        configure.assert_called_once_with(self.host, self.root, board=4)

    def test_board_needs_gitlab_and_a_positive_id(self):
        for argv in (
            ("--board", "4"),
            ("--github", "--board", "4"),
            ("--gitlab", "--board", "0"),
            ("--gitlab", "--board", "x"),
        ):
            with self.subTest(argv=argv):
                err = self.failed(2, *argv)
                self.assertIn("usage:", err)
                if "--gitlab" not in argv:
                    self.assertIn("--board needs --gitlab", err)
                else:
                    self.assertIn("expected a positive board ID", err)
                self.assertFalse(self.agents.exists())
                self.client.assert_not_called()

    def test_a_non_maintainer_is_refused_before_the_guidance(self):
        self.host.level = 30
        err = self.failed(1, "--gitlab")
        self.assertEqual(err, f"error: {DENIED}\n")
        self.assertEqual(self.host.calls, [("ACCESS",)])
        self.assertFalse(self.agents.exists())
        self.assertFalse(self.config.exists())

    def test_a_remote_that_is_not_a_gitlab_project_is_refused_before_writes(self):
        url = "https://oauth2:glpat-secret@gitlab.example.com/group/proj.git"
        RUN(["git", "-C", str(self.root), "remote", "set-url", "origin", url])
        err = self.failed(1, "--gitlab")
        self.assertIn("Expected a GitLab SSH or HTTP(S) remote", err)
        self.assertNotIn("glpat", err)
        self.assertNotIn("gitlab.example.com", err)
        self.client.assert_not_called()
        self.assertFalse(self.agents.exists())

    def test_plain_setup_does_not_contact_gitlab(self):
        self.cli()
        self.assertEqual(self.glab, [])
        self.client.assert_not_called()
        self.assertFalse(self.config.exists())

    def test_gitlab_and_github_together_is_an_argparse_error(self):
        err = self.failed(2, "--gitlab", "--github")
        self.assertIn("not allowed with", err)
        self.assertEqual(self.glab, [])
        self.client.assert_not_called()
        self.assertFalse(self.agents.exists())


if __name__ == "__main__":
    unittest.main()
