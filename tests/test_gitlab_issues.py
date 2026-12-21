import copy
import unittest
from unittest.mock import patch

from spec_kit_git_flow import tracker
from spec_kit_git_flow.github.issues import issue_key as github_key
from spec_kit_git_flow.gitlab.board import Board
from spec_kit_git_flow.gitlab.client import ApiError
from spec_kit_git_flow.gitlab.issues import GitLabHost, normalize
from spec_kit_git_flow.tasks import parse

LISTS = ["Backlog", "In Progress", "Code Review", "Ready for Testing", "Blocked"]
WEB = "https://gitlab.example.com/group/demo"


def mark(key, project=42):
    return f"<!-- gitlab-{project}-spec-task:{key} -->"


class Fake:
    """A recording GitLab project client with issues, notes, links and MRs."""

    host = "gitlab.example.com"
    path = "group/demo"
    project_id = 42

    def __init__(self):
        self.web_url = WEB
        self.members = [
            {"id": 1, "access_level": 40},
            {"id": 2, "access_level": 30},
            {"id": 3, "access_level": 50},
        ]
        self.rows = []
        self.notes = {}
        self.links = {}
        self.mrs = []
        self.lists = list(LISTS)
        self.refuse = None
        self.calls = []

    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "PUT", "DELETE")]

    def add(self, description, author=1, state="opened", labels=(), title=None):
        iid = len(self.rows) + 1
        row = {
            "id": 1000 + iid,
            "iid": iid,
            "project_id": 42,
            "title": title or f"Issue {iid}",
            "description": description,
            "state": state,
            "labels": list(labels),
            "author": {"id": author, "username": f"user{author}"},
        }
        self.rows.append(row)
        return row

    def row(self, iid):
        return self.rows[iid - 1]

    def project(self):
        self.calls.append(("PROJECT",))
        return {"id": 42, "web_url": self.web_url, "path_with_namespace": self.path}

    def get(self, endpoint, params=None):
        self.calls.append(("GET", endpoint))
        assert endpoint == "boards/7", endpoint
        rows = [
            {"id": 500 + i, "position": i, "label": {"id": 900 + i, "name": name}}
            for i, name in enumerate(self.lists)
        ]
        return {"id": 7, "name": "Spec Kit Git Flow", "lists": rows}

    def pages(self, endpoint, params=None):
        self.calls.append(("PAGES", endpoint, params))
        parts = endpoint.split("/")
        if endpoint == "members/all":
            return copy.deepcopy(self.members)
        if endpoint == "issues":
            return copy.deepcopy(self.rows)
        if endpoint == "merge_requests":
            return copy.deepcopy(self.mrs)
        if parts[-1] == "notes":
            return [{"body": b} for b in self.notes.get(endpoint, [])]
        if parts[-1] == "links":
            return [
                {"id": self.row(iid)["id"], "iid": iid, "link_type": kind}
                for iid, kind in self.links.get(int(parts[1]), [])
            ]
        raise AssertionError(endpoint)

    def post(self, endpoint, data):
        self.calls.append(("POST", endpoint, data))
        parts = endpoint.split("/")
        if endpoint == "issues":
            labels = [n for n in data["labels"].split(",") if n]
            row = self.add(data["description"], labels=labels, title=data["title"])
            return copy.deepcopy(row)
        if parts[-1] == "notes":
            self.notes.setdefault(endpoint, []).append(data["body"])
            return {"id": 1, "body": data["body"]}
        if parts[-1] == "links":
            if self.refuse and data["link_type"] == "is_blocked_by":
                raise ApiError(
                    f"GitLab API POST failed (HTTP {self.refuse})", self.refuse
                )
            pair = (data["target_issue_iid"], data["link_type"])
            self.links.setdefault(int(parts[1]), []).append(pair)
            return {}
        raise AssertionError(endpoint)

    def put(self, endpoint, data):
        self.calls.append(("PUT", endpoint, data))
        assert "labels" not in data
        row = self.row(int(endpoint.split("/")[1]))
        if "description" in data:
            row["description"] = data["description"]
        add = [n for n in data.get("add_labels", "").split(",") if n]
        remove = data.get("remove_labels", "").split(",")
        row["labels"] = [n for n in row["labels"] if n not in remove]
        row["labels"] += [n for n in add if n not in row["labels"]]
        event = data.get("state_event")
        if event:
            row["state"] = "closed" if event == "close" else "opened"
        return copy.deepcopy(row)

    def delete(self, endpoint):
        raise AssertionError(endpoint)


def mr(iid, state="opened", source="task/001-T001", target="main", project=42, **kw):
    return {
        "iid": iid,
        "state": state,
        "source_branch": source,
        "target_branch": target,
        "source_project_id": project,
        "target_project_id": 42,
        **kw,
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.client = Fake()
        self.host = GitLabHost(self.client)
        self.output = self.enterContext(patch("builtins.print"))


class Issues(Base):
    """Task issues are this project's marked issues by current Maintainers."""

    def test_marker_matches_the_tracker_and_is_normalized(self):
        self.assertEqual(self.host.marker("001:T001"), mark("001:T001"))
        found = tracker.MARK.fullmatch(mark("001:T001"))
        self.assertEqual(found.groups(), ("gitlab-42", "001", "T001"))
        self.client.add("Text\n\n" + mark("001:T001"), labels=["speckit", "Backlog"])
        self.client.add("Done\n" + mark("001:T002"), author=3, state="closed")
        found = self.host.issues()
        self.assertEqual(
            found["001:T001"],
            {
                "number": 1,
                "id": 1001,
                "node": 1,
                "state": "open",
                "title": "Issue 1",
                "body": "Text\n\n" + mark("001:T001"),
                "labels": ["speckit", "Backlog"],
            },
        )
        self.assertEqual(found["001:T002"]["state"], "closed")
        reads = [c for c in self.client.calls if c[0] == "PAGES"]
        self.assertEqual(
            reads,
            [
                ("PAGES", "members/all", {"per_page": 100}),
                ("PAGES", "issues", {"state": "all", "per_page": 100}),
            ],
        )

    def test_untrusted_authors_and_other_projects_are_not_ours(self):
        self.client.add(mark("001:T001"), author=2, title="[001 T001] Copy")
        self.client.add(mark("001:T002"), author=9, title="[001 T002] Copy")
        self.client.add(mark("001:T003", project=43), title="Moved")
        self.client.add("[001 T004] no marker", author=2, title="[001 T004] X")
        self.client.add(mark("001:T001"), author={"id": [1]})
        self.client.add("Plain bug report", title="Bug")
        self.assertEqual(self.host.issues(), {})

    def test_marker_rules_raise(self):
        cases = {
            "Multiple task markers": (mark("001:T001") + mark("001:T002"), "X"),
            "Missing project task marker": ("No marker", "[001 T001] Find"),
            "Missing project task marker on #1": (
                mark("001:T001", project=43),
                "[001 T001] Find",
            ),
        }
        for message, (body, title) in cases.items():
            with self.subTest(message=message):
                self.client.rows.clear()
                self.client.add(body, title=title)
                with self.assertRaisesRegex(ValueError, message):
                    self.host.issues()

    def test_duplicate_keys_raise(self):
        self.client.add(mark("001:T001"))
        self.client.add(mark("001:T001"), author=3, state="closed")
        with self.assertRaisesRegex(ValueError, "Duplicate issues for 001:T001"):
            self.host.issues()

    def test_github_parsing_ignores_gitlab_markers(self):
        github = type(
            "C",
            (),
            {"name": "demo", "owner": "me", "same_repository": lambda s, n: False},
        )()
        issue = {"number": 1, "user": {"login": "me"}, "body": mark("001:T001")}
        self.assertIsNone(github_key(github, issue))

    def test_unexpected_issue_shapes_raise(self):
        good = {"iid": 1, "id": 2, "state": "opened", "labels": []}
        self.assertEqual(normalize(dict(good, description=None))["body"], "")
        with self.assertRaisesRegex(RuntimeError, "unexpected issue"):
            normalize(None)
        for change in (
            {"iid": "1"},
            {"iid": 0},
            {"id": None},
            {"state": "locked"},
            {"labels": [{"name": "x"}]},
            {"description": 5},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(RuntimeError, "unexpected issue"),
            ):
                normalize(dict(good, **change))


class Links(Base):
    """Source links point at the project's GitLab web pages."""

    def test_link_forms(self):
        self.assertEqual(self.host.link(""), f"{WEB}/-/tree/main")
        self.assertEqual(
            self.host.link("", "task/001-T001"), f"{WEB}/-/tree/task/001-T001"
        )
        self.assertEqual(self.host.link("", "a b#c"), f"{WEB}/-/tree/a%20b%23c")
        self.assertEqual(
            self.host.link("specs/001-x/"), f"{WEB}/-/tree/main/specs/001-x/"
        )
        self.assertEqual(
            self.host.link("specs/001-x/spec.md"),
            f"{WEB}/-/blob/main/specs/001-x/spec.md",
        )
        self.assertEqual(
            GitLabHost(self.client, "trunk").link("README.md"),
            f"{WEB}/-/blob/trunk/README.md",
        )
        self.assertEqual(self.client.calls.count(("PROJECT",)), 2)

    def test_rendered_body_uses_tree_and_blob_links(self):
        task = parse("001-search", "- [ ] T001 Find [doc](doc.md)")[0]
        body = tracker.render(self.host.link, task)
        self.assertIn(f"[001-search]({WEB}/-/tree/main/specs/001-search/spec.md)", body)
        self.assertIn(f"({WEB}/-/tree/main/specs/001-search/tasks.md#L1)", body)
        self.assertIn(f"[Branch: task/001-T001]({WEB}/-/tree/task/001-T001)", body)
        self.assertIn(f"[doc]({WEB}/-/tree/main/specs/001-search/doc.md)", body)

    def test_web_url_must_be_https_on_the_client_host(self):
        for url in (
            "http://gitlab.example.com/group/demo",
            "https://evil.example.com/group/demo",
            "https://user:pw@gitlab.example.com/group/demo",
            "https://gitlab.example.com/",
            "https://gitlab.example.com/group/demo?x=1",
            None,
        ):
            with self.subTest(url=url):
                self.client.web_url = url
                with self.assertRaisesRegex(RuntimeError, "web address") as caught:
                    GitLabHost(self.client).link("")
                self.assertNotIn("evil", str(caught.exception))
        self.client.web_url = "https://GitLab.Example.com:8443/group/demo/"
        self.assertEqual(
            GitLabHost(self.client).link(""),
            "https://GitLab.Example.com:8443/group/demo/-/tree/main",
        )


class Writes(Base):
    """Issue writes add, never replace, and repeat safely."""

    def test_create_posts_description_and_comma_labels(self):
        issue = self.host.create("[001 T001] Find", "Body", ["speckit", "x"])
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "POST",
                    "issues",
                    {
                        "title": "[001 T001] Find",
                        "description": "Body",
                        "labels": "speckit,x",
                    },
                )
            ],
        )
        self.assertEqual(
            (issue["number"], issue["id"], issue["state"], issue["labels"]),
            (1, 1001, "open", ["speckit", "x"]),
        )

    def test_edit_adds_only_missing_labels_in_one_put(self):
        self.client.add(mark("001:T001"), labels=["Blocked", "In Progress"])
        issue = self.host.issues()["001:T001"]
        self.host.edit(issue, body="New", labels=["Blocked", "In Progress", "speckit"])
        self.assertEqual(
            self.client.writes(),
            [("PUT", "issues/1", {"description": "New", "add_labels": "speckit"})],
        )
        self.assertEqual(issue["labels"], ["Blocked", "In Progress", "speckit"])
        self.assertEqual(issue["body"], "New")
        self.assertEqual(self.client.row(1)["labels"], issue["labels"])
        self.client.calls.clear()
        self.host.edit(issue, labels=["speckit"])
        self.host.edit(issue)
        self.assertEqual(self.client.writes(), [])
        self.host.edit(issue, body="Again")
        self.assertEqual(
            self.client.writes(), [("PUT", "issues/1", {"description": "Again"})]
        )

    def test_close_notes_once_and_closes_only_open_issues(self):
        self.client.add(mark("001:T001"))
        issue = self.host.issues()["001:T001"]
        self.host.close(issue, "Done on main · Spec Kit task 001:T001")
        self.host.close(issue, "Done on main · Spec Kit task 001:T001")
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "POST",
                    "issues/1/notes",
                    {"body": "Done on main · Spec Kit task 001:T001"},
                ),
                ("PUT", "issues/1", {"state_event": "close"}),
            ],
        )
        self.assertEqual(issue["state"], "closed")

    def test_close_after_the_board_closed_only_notes(self):
        self.client.add(mark("001:T001"))
        issue = self.host.issues()["001:T001"]
        issue["state"] = "closed"
        self.host.close(issue, "Done")
        self.assertEqual(
            self.client.writes(), [("POST", "issues/1/notes", {"body": "Done"})]
        )

    def test_unconfirmed_update_raises(self):
        self.client.add(mark("001:T001"))
        issue = self.host.issues()["001:T001"]
        self.client.put = lambda endpoint, data: {"iid": 2}
        with self.assertRaisesRegex(RuntimeError, "confirm"):
            self.host.edit(issue, body="x")
        self.assertEqual(issue["body"], mark("001:T001"))


class Blockers(Base):
    """Dependencies are blocking links, related links where GitLab refuses them."""

    def setUp(self):
        super().setUp()
        self.client.add(mark("001:T001"))
        self.client.add(mark("001:T002"))
        found = self.host.issues()
        self.blocker, self.issue = found["001:T001"], found["001:T002"]
        self.client.calls.clear()

    def test_blocks_and_reads_any_link_type(self):
        self.host.block(self.issue, self.blocker)
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "POST",
                    "issues/2/links",
                    {
                        "target_project_id": 42,
                        "target_issue_iid": 1,
                        "link_type": "is_blocked_by",
                    },
                )
            ],
        )
        self.assertEqual(self.host.blockers(self.issue), {1001})
        self.client.links[2] = [(1, "relates_to")]
        self.assertEqual(self.host.blockers(self.issue), {1001})
        self.assertEqual(self.host.blockers(self.blocker), set())
        self.output.assert_not_called()

    def test_refused_blocking_falls_back_to_related_once(self):
        for status in (400, 403, 422):
            with self.subTest(status=status):
                self.client.calls.clear()
                self.client.links.clear()
                self.output.reset_mock()
                self.client.refuse = status
                self.host.block(self.issue, self.blocker)
                kinds = [c[2]["link_type"] for c in self.client.writes()]
                self.assertEqual(kinds, ["is_blocked_by", "relates_to"])
                self.assertEqual(self.client.links, {2: [(1, "relates_to")]})
                self.output.assert_called_once()
                self.assertIn(f"HTTP {status}", self.output.call_args.args[0])
                self.assertNotIn("http", self.output.call_args.args[0])

    def test_other_errors_propagate_without_a_fallback(self):
        for status in (404, 409, 500):
            with self.subTest(status=status):
                self.client.calls.clear()
                self.client.refuse = status
                with self.assertRaises(ApiError):
                    self.host.block(self.issue, self.blocker)
                self.assertEqual(len(self.client.writes()), 1)
        self.client.post = self.failing(RuntimeError("GitLab API POST timed out"))
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.host.block(self.issue, self.blocker)
        self.assertEqual(self.attempts, 1)
        self.output.assert_not_called()

    def test_a_refused_fallback_propagates_after_one_retry(self):
        self.client.post = self.failing(ApiError("HTTP 403", 403))
        with self.assertRaises(ApiError):
            self.host.block(self.issue, self.blocker)
        self.assertEqual(self.attempts, 2)

    def failing(self, error):
        self.attempts = 0

        def post(endpoint, data):
            self.attempts += 1
            raise error

        return post


class Reviews(Base):
    """Merge requests from the task branch in this project into main."""

    def test_filters_and_maps_merge_requests(self):
        self.client.mrs = [
            mr(1),
            mr(2, "locked", draft=True),
            mr(3, "merged"),
            mr(4, "closed", work_in_progress=True),
            mr(5, project=99),
            mr(6, source="task/001-T0010"),
            mr(7, target="develop"),
        ]
        self.assertEqual(
            self.host.reviews("task/001-T001"),
            [
                {"number": 1, "state": "open", "draft": False},
                {"number": 2, "state": "open", "draft": True},
                {"number": 3, "state": "merged", "draft": False},
                {"number": 4, "state": "closed", "draft": True},
            ],
        )
        self.assertEqual(
            self.client.calls[-1],
            (
                "PAGES",
                "merge_requests",
                {
                    "source_branch": "task/001-T001",
                    "target_branch": "main",
                    "state": "all",
                    "per_page": 100,
                },
            ),
        )
        self.client.mrs = [mr(1, "unknown")]
        with self.assertRaisesRegex(RuntimeError, "merge request"):
            self.host.reviews("task/001-T001")

    def test_refer_notes_once(self):
        review = {"number": 5, "state": "open", "draft": False}
        issue = {"number": 3}
        self.host.refer(review, issue, "001:T001")
        self.host.refer(review, issue, "001:T001")
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "POST",
                    "merge_requests/5/notes",
                    {"body": "Refs #3 · Spec Kit task 001:T001"},
                )
            ],
        )


class EndToEnd(Base):
    """The tracker drives the GitLab adapter and label board like GitHub's."""

    def setUp(self):
        super().setUp()
        self.board = Board(self.client, 7)
        self.tasks = parse(
            "001-search", "- [ ] T001 Find\n- [ ] T002 Show (depends on T001)"
        )
        self.stages = {}

    def sync(self, tasks=None):
        tracker.sync(
            self.host,
            self.board,
            self.tasks if tasks is None else tasks,
            None,
            self.stages,
            known=self.host.issues(),
        )

    def labels(self, iid):
        return self.client.row(iid)["labels"]

    def test_issues_move_with_git_and_close_when_done(self):
        self.sync()
        first, second = self.client.rows
        self.assertEqual(first["labels"], ["speckit", "Backlog"])
        self.assertEqual(second["labels"], ["speckit", "Backlog"])
        self.assertTrue(first["description"].endswith("\n\n" + mark("001:T001")))
        self.assertEqual(self.client.links, {2: [(1, "is_blocked_by")]})

        self.client.calls.clear()
        self.sync()
        self.assertEqual(self.client.writes(), [])

        self.stages["001:T001"] = "progress"
        self.sync()
        self.assertEqual(self.labels(1), ["speckit", "In Progress"])

        self.client.mrs = [mr(8)]
        self.sync()
        self.assertEqual(self.labels(1), ["speckit", "Code Review"])
        refs = "Refs #1 · Spec Kit task 001:T001"
        self.assertEqual(self.client.notes["merge_requests/8/notes"], [refs])
        self.sync()
        self.assertEqual(self.client.notes["merge_requests/8/notes"], [refs])

        self.client.calls.clear()
        done = parse("001-search", "- [x] T001 Find\n- [ ] T002 Show (depends on T001)")
        self.sync(done)
        self.assertEqual(first["state"], "closed")
        self.assertEqual(first["labels"], ["speckit"])
        self.assertEqual(
            self.client.notes["issues/1/notes"],
            ["Done on main · Spec Kit task 001:T001"],
        )
        self.assertEqual(
            [c for c in self.client.writes() if c[1] == "issues/1"],
            [
                ("PUT", "issues/1", {"state_event": "close"}),
                ("PUT", "issues/1", {"remove_labels": "Code Review"}),
            ],
        )

        self.client.calls.clear()
        self.sync(done)
        self.assertEqual(self.client.writes(), [])

    def test_hand_closed_issues_drop_status_labels_and_parked_labels_stay(self):
        self.sync()
        self.client.row(1)["state"] = "closed"
        self.client.row(1)["labels"].append("Blocked")
        self.client.row(2)["labels"].append("Blocked")
        self.stages.update({"001:T001": "progress", "001:T002": "progress"})
        self.client.calls.clear()
        self.sync()
        self.assertEqual(
            self.client.writes(),
            [("PUT", "issues/1", {"remove_labels": "Backlog"})],
        )
        self.assertEqual(self.labels(1), ["speckit", "Blocked"])
        self.assertEqual(self.labels(2), ["speckit", "Backlog", "Blocked"])
        self.assertEqual(self.board.status(self.host.issues()["001:T001"]), "Done")
        self.client.calls.clear()
        self.sync()
        self.assertEqual(self.client.writes(), [])


if __name__ == "__main__":
    unittest.main()
