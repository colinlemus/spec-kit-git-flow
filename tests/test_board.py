import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from spec_kit_git_flow.catalog import catalog
from spec_kit_git_flow.github.board import STATUSES, Board, status_options
from spec_kit_git_flow.github.client import Client
from spec_kit_git_flow.github.issues import sync
from spec_kit_git_flow.stages import DEFAULTS


def item(issue, option=None, archived=False):
    return {
        "id": f"item-{issue}",
        "isArchived": archived,
        "content": {"id": issue},
        "fieldValueByName": {"optionId": option} if option else None,
    }


def page(*nodes, cursor=None, names=STATUSES, **changes):
    project = {
        "id": "project",
        "public": False,
        "closed": False,
        "field": {
            "id": "status",
            "options": [{"id": str(i), "name": name} for i, name in enumerate(names)],
        },
        "items": {
            "nodes": nodes,
            "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor},
        },
    }
    project.update(changes)
    return {"user": {"projectV2": project}}


def membership(project, option=None, archived=False):
    return {
        "id": f"card-{project}",
        "isArchived": archived,
        "project": {"id": project},
        "fieldValueByName": {"optionId": option} if option else None,
    }


def memberships(*nodes, issue="I", cursor=None):
    return {
        "node": {
            "id": issue,
            "projectItems": {
                "nodes": list(nodes),
                "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor},
            },
        }
    }


def updated(issue):
    return {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": f"item-{issue}"}}}


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(owner="owner")
        self.api = self.client.graphql

    def test_rejects_inaccessible_unsafe_or_misconfigured_project(self):
        for result in (
            {"user": None},
            {"user": {"projectV2": None}},
            page(public=True),
            page(closed=True),
            page(field=None),
            page(field={"id": "status", "options": [{"id": "0", "name": "Backlog"}]}),
        ):
            with self.subTest(result=result), self.assertRaises(RuntimeError):
                self.api.return_value = result
                Board(self.client, 5)

    def test_preserves_progress_on_later_pages_and_skips_non_issues(self):
        first = [item(str(i), "0") for i in range(100)]
        self.api.side_effect = [
            page(*first, cursor="next"),
            page(None, {"content": None}, {"content": {}}, item("101", "3")),
            updated("101"),
        ]
        board = Board(self.client, 5)
        board.ensure_item("101", "Backlog")
        board.set_status("101", "Ready for Testing")
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(
            self.api.call_args.kwargs, {"login": "owner", "number": 5, "after": "next"}
        )
        board.set_status("101", "Done")
        self.assertEqual(self.api.call_args.kwargs["option"], "4")

    def test_load_remaining_resumes_once_and_looks_up_only_missing_issues(self):
        self.api.side_effect = [
            page(item("A", "1"), cursor="next"),
            page(item("B", "2")),
            memberships(issue="C"),
            {"addProjectV2ItemById": {"item": item("C", "0")}},
        ]
        board = Board(self.client, 5, lifecycle=True)
        board.load_remaining()
        board.load_remaining()
        for issue in ("A", "B", "C"):
            board.ensure_item(issue, "Backlog")
        first, second, lookup, add = self.api.call_args_list
        self.assertIsNone(first.kwargs["after"])
        self.assertEqual(second.kwargs["after"], "next")
        self.assertEqual(lookup.kwargs, {"issue": "C", "after": None})
        self.assertIn("addProjectV2ItemById", add.args[0])

    def test_load_item_reuses_cached_and_archived_cards_without_scanning(self):
        self.api.side_effect = [
            page(item("A", "3"), cursor="more"),
            memberships(membership("other", "0"), cursor="next"),
            memberships(membership("project", "2", archived=True)),
        ]
        board = Board(self.client, 5, lifecycle=True)
        board.load_item("A")
        self.assertEqual(board.status("A"), "Ready for Testing")
        self.api.assert_called_once()
        board.load_item("I")
        board.load_item("I")
        self.assertTrue(board.held("I"))
        self.assertIsNone(board.status("I"))
        _, first, second = self.api.call_args_list
        self.assertEqual(first.kwargs, {"issue": "I", "after": None})
        self.assertEqual(second.kwargs, {"issue": "I", "after": "next"})

    def test_load_item_preserves_a_parked_card(self):
        self.api.side_effect = [
            page(cursor="more", names=(*STATUSES, "Blocked")),
            memberships(membership("project", "5")),
        ]
        board = Board(self.client, 5, lifecycle=True)
        board.load_item("I")
        self.assertTrue(board.held("I"))
        self.assertEqual(board.status("I"), "Blocked")

    def test_load_item_rejects_invalid_ids_and_never_adds_missing_cards(self):
        self.api.side_effect = [page(cursor="more"), memberships(membership("other"))]
        board = Board(self.client, 5, lifecycle=True)
        for issue in (None, " ", {"node": "I"}):
            with self.subTest(issue=issue), self.assertRaisesRegex(
                ValueError, "full sync"
            ):
                board.load_item(issue)
        self.api.assert_called_once()
        with self.assertRaisesRegex(ValueError, "card.*full sync"):
            board.load_item("I")
        self.assertEqual(self.api.call_args.kwargs, {"issue": "I", "after": None})
        self.assertTrue(self.api.call_args.args[0].startswith("query"))

    def test_lifecycle_on_10000_cards_reads_only_first_page_and_missing_issue(self):
        def read(query, **variables):
            if "projectItems" in query:
                return memberships(
                    *(membership(str(i), "0") for i in range(99)),
                    membership("project", "4"),
                    issue="9999",
                )
            start = int(variables["after"] or 0)
            end = start + 100
            return page(
                *(item(str(i), "4") for i in range(start, end)),
                cursor=str(end) if end < 10000 else None,
            )

        self.api.side_effect = read
        board = Board(self.client, 5, lifecycle=True)
        board.set_status("0", "Done")
        self.api.assert_called_once()
        board.set_status("9999", "Done")
        board.set_status("9999", "Done")
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.api.call_args.kwargs, {"issue": "9999", "after": None})
        self.assertIn("includeArchived: true", self.api.call_args.args[0])

    def test_lifecycle_paginates_memberships_and_matches_exact_project(self):
        self.api.side_effect = [
            page(cursor="unrelated"),
            memberships(membership("another", "4"), cursor="next"),
            memberships(membership("project", "1")),
            {
                "updateProjectV2ItemFieldValue": {
                    "projectV2Item": {"id": "card-project"}
                }
            },
        ]
        board = Board(self.client, 5, lifecycle=True)
        board.set_status("I", "Done")
        board.set_status("I", "Done")
        _, first, second, update = self.api.call_args_list
        self.assertEqual(first.kwargs, {"issue": "I", "after": None})
        self.assertEqual(second.kwargs, {"issue": "I", "after": "next"})
        self.assertEqual(update.kwargs["item"], "card-project")
        self.assertEqual(update.kwargs["option"], "4")

    def test_lifecycle_adds_only_after_confirming_absence(self):
        for pages in (
            [page(), memberships()],
            [page(cursor="more"), memberships(cursor="next"), memberships()],
        ):
            with self.subTest(reads=len(pages)):
                self.api.reset_mock()
                self.api.side_effect = [
                    *pages,
                    {"addProjectV2ItemById": {"item": item("I", "4")}},
                ]
                Board(self.client, 5, lifecycle=True).set_status("I", "Done")
                self.assertEqual(self.api.call_count, len(pages) + 1)
                self.assertIn("addProjectV2ItemById", self.api.call_args.args[0])

    def test_lifecycle_unreadable_membership_or_broken_cursor_never_writes(self):
        for responses in (
            [page(cursor=" ")],
            [page(public=True, cursor="more")],
            [page(closed=True, cursor="more")],
            [page(id=None, cursor="more")],
            [page(items={"nodes": [], "pageInfo": {"hasNextPage": True}})],
            [page(cursor="more"), RuntimeError("unavailable")],
            [page(cursor="more"), {"node": None}],
            [page(cursor="more"), {"node": {"id": "I", "projectItems": None}}],
            [page(cursor="more"), memberships(issue="another")],
            [page(cursor="more"), memberships(None)],
            [page(cursor="more"), memberships({"project": None})],
            [page(cursor="more"), memberships({"project": {"id": "project"}})],
            [
                page(cursor="more"),
                memberships({"id": "c", "project": {"id": "project"}}),
            ],
            [page(cursor="more"), memberships(cursor=" ")],
            [page(cursor="more"), *(memberships(cursor=c) for c in ("a", "b", "a"))],
        ):
            with self.subTest(responses=responses):
                self.api.reset_mock()
                self.api.side_effect = responses
                with self.assertRaises(RuntimeError):
                    Board(self.client, 5, lifecycle=True).set_status("I", "Done")
                self.assertEqual(self.api.call_count, len(responses))
                for call in self.api.call_args_list:
                    self.assertTrue(call.args[0].startswith("query"))

    def test_add_then_update_only_once(self):
        self.api.side_effect = [
            page(),
            memberships(),
            {"addProjectV2ItemById": {"item": item("I")}},
            updated("I"),
        ]
        board = Board(self.client, 5)
        board.ensure_item("I", "Backlog")
        board.ensure_item("I", "Backlog")
        board.set_status("I", "Backlog")
        _, _, add, update = self.api.call_args_list
        self.assertIn("addProjectV2ItemById", add.args[0])
        self.assertEqual(add.kwargs, {"project": "project", "content": "I"})
        self.assertIn("updateProjectV2ItemFieldValue", update.args[0])
        self.assertEqual(
            update.kwargs,
            {
                "project": "project",
                "item": "item-I",
                "field": "status",
                "option": "0",
            },
        )

    def test_ensure_assigns_missing_status_and_preserves_concurrent_progress(self):
        self.api.side_effect = [
            page(item("A")),
            updated("A"),
            memberships(issue="B"),
            {"addProjectV2ItemById": {"item": item("B", "2")}},
        ]
        board = Board(self.client, 5)
        board.ensure_item("A", "In Progress")
        self.assertEqual(self.api.call_args.kwargs["option"], "1")
        board.ensure_item("B", "Backlog")
        board.set_status("B", "Code Review")
        self.assertEqual(self.api.call_count, 4)

    def test_replaces_automation_default_outside_the_workflow(self):
        data = page()
        options = data["user"]["projectV2"]["field"]["options"]
        options.append({"id": "other", "name": "Todo"})
        self.api.side_effect = [
            data,
            memberships(),
            {"addProjectV2ItemById": {"item": item("I", "other")}},
            updated("I"),
        ]
        Board(self.client, 5).ensure_item("I", "Backlog")
        self.assertEqual(self.api.call_args.kwargs.get("option"), "0")

    def test_retry_after_failed_update_does_not_add_again(self):
        self.api.side_effect = [
            page(),
            memberships(),
            {"addProjectV2ItemById": {"item": item("I")}},
            RuntimeError("unavailable"),
            updated("I"),
        ]
        board = Board(self.client, 5)
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            board.set_status("I", "Done")
        board.set_status("I", "Done")
        self.assertEqual(self.api.call_args_list[-2], self.api.call_args)

    def test_status_reports_loaded_cards_without_reads(self):
        client = Mock(owner="demo")
        client.graphql.return_value = page(
            item("I1", "3"), item("I2"), item("I3", "unknown"), cursor="next"
        )
        board = Board(client, 1, lifecycle=True)
        client.graphql.reset_mock()
        self.assertEqual(board.status("I1"), "Ready for Testing")
        self.assertEqual(board.status("I2"), "")
        self.assertEqual(board.status("I3"), "")
        self.assertIsNone(board.status("I4"))
        client.graphql.assert_not_called()

    def test_cards_parked_outside_the_mapping_stay_until_moved(self):
        data = page(item("I", "blocked"), item("J", "0"), item("K"))
        options = data["user"]["projectV2"]["field"]["options"]
        options.append({"id": "blocked", "name": "Blocked"})
        self.api.side_effect = [data, updated("I")]
        board = Board(self.client, 5)
        board.ensure_item("I", "Backlog")
        self.api.assert_called_once()
        self.assertEqual(board.status("I"), "Blocked")
        self.assertEqual(
            [board.held(i) for i in ("I", "J", "K", "missing")],
            [True, False, False, False],
        )
        board.set_status("I", "Done")
        self.assertEqual(self.api.call_args.kwargs["option"], "4")
        self.assertEqual(board.status("I"), "Done")
        self.assertFalse(board.held("I"))

    def test_archived_cards_are_never_added_again_or_moved(self):
        for lifecycle, responses in (
            (True, [page(item("I", "1", archived=True), cursor="more")]),
            (
                True,
                [
                    page(cursor="more"),
                    memberships(membership("project", "2", archived=True)),
                ],
            ),
            (False, [page(), memberships(membership("project", archived=True))]),
            (
                False,
                [
                    page(),
                    memberships(),
                    {"addProjectV2ItemById": {"item": item("I", archived=True)}},
                ],
            ),
        ):
            with self.subTest(lifecycle=lifecycle, responses=responses):
                self.api.reset_mock()
                self.api.side_effect = responses
                board = Board(self.client, 5, lifecycle=lifecycle)
                board.ensure_item("I", "Backlog")
                board.set_status("I", "Done")
                self.assertIsNone(board.status("I"))
                self.assertTrue(board.held("I"))
                self.assertEqual(self.api.call_count, len(responses))
                for call in self.api.call_args_list:
                    self.assertNotIn("updateProjectV2ItemFieldValue", call.args[0])
                    if "projectItems" in call.args[0]:
                        self.assertIn("includeArchived: true", call.args[0])

    def test_unreadable_archive_flag_stops_before_writes(self):
        for responses in (
            [page({**item("I", "0"), "isArchived": None})],
            [
                page(cursor="more"),
                memberships({**membership("project", "0"), "isArchived": "no"}),
            ],
            [page(), memberships(), {"addProjectV2ItemById": {"item": {"id": "x"}}}],
        ):
            with self.subTest(responses=responses):
                self.api.reset_mock()
                self.api.side_effect = responses
                with self.assertRaisesRegex(RuntimeError, "archived"):
                    Board(self.client, 5, lifecycle=True).set_status("I", "Done")
                for call in self.api.call_args_list:
                    self.assertNotIn("updateProjectV2ItemFieldValue", call.args[0])

    def test_duplicate_option_names_are_refused_before_any_write(self):
        for extra in ("Done", "done", "DONE"):
            for lifecycle in (False, True):
                with self.subTest(extra=extra, lifecycle=lifecycle):
                    self.api.reset_mock()
                    self.api.side_effect = None
                    self.api.return_value = page(
                        item("I"), names=(*STATUSES, extra), cursor="more"
                    )
                    with self.assertRaisesRegex(
                        RuntimeError, "duplicate options: Done;"
                    ):
                        Board(self.client, 5, lifecycle=lifecycle).ensure_item(
                            "I", "Backlog"
                        )
                    self.api.assert_called_once()
        self.api.return_value = {
            "user": {
                "projectV2": {
                    "public": False,
                    "closed": False,
                    "field": {"options": [{"name": "Todo"}, {"name": "todo"}]},
                }
            }
        }
        with self.assertRaisesRegex(RuntimeError, "duplicate options: Todo;"):
            status_options(self.client, 5)

    def test_invalid_arguments_do_not_mutate(self):
        with self.assertRaises(ValueError):
            Board(self.client, 0)
        self.api.return_value = page()
        board = Board(self.client, 5)
        with self.assertRaises(ValueError):
            board.set_status(" ", "Backlog")
        with self.assertRaises(ValueError):
            board.ensure_item("I", "Unknown")
        self.api.assert_called_once()


class NamedBoardTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(owner="owner")
        self.api = self.client.graphql

    def test_defaults_keep_the_released_option_names(self):
        self.assertEqual(
            STATUSES,
            ("Backlog", "In Progress", "Code Review", "Ready for Testing", "Done"),
        )

    def test_resolves_configured_and_shared_names(self):
        statuses = dict(DEFAULTS, progress="Doing", review="Doing", ready="QA")
        names = ("Backlog", "Doing", "QA", "Done", "Code Review")
        self.api.side_effect = [page(item("I", "1"), names=names), updated("I")]
        board = Board(self.client, 5, statuses=statuses)
        self.assertEqual(board.status("I"), "Doing")
        board.set_status("I", "Doing")
        board.set_status("I", "QA")
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.api.call_args.kwargs["option"], "2")
        with self.assertRaisesRegex(ValueError, "Unknown project status"):
            board.set_status("I", "Code Review")
        self.assertEqual(self.api.call_count, 2)

    def test_missing_configured_options_fail_before_any_write(self):
        statuses = dict(DEFAULTS, review="In Review", ready="QA")
        for lifecycle in (False, True):
            with self.subTest(lifecycle=lifecycle):
                self.api.reset_mock()
                self.api.side_effect = [page(cursor="next"), page()]
                with self.assertRaisesRegex(
                    RuntimeError, "Missing project Status options: In Review, QA$"
                ):
                    Board(self.client, 5, lifecycle=lifecycle, statuses=statuses)
                self.api.assert_called_once()
                self.assertTrue(self.api.call_args.args[0].startswith("query"))


class BoardSyncTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        folder = root / "specs/001-demo"
        folder.mkdir(parents=True)
        (folder / "spec.md").write_text("# Demo")
        self.tasks = folder / "tasks.md"
        self.tasks.write_text("- [ ] T001 First")
        self.specs = root / "specs"
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("builtins.print"))
        self.issue = {
            "number": 1,
            "node_id": "9999",
            "user": {"login": "demo"},
            "body": "<!-- tools-spec-task:001:T001 -->",
            "state": "open",
        }
        self.history = [[self.issue]]
        self.pages = []
        self.invalid_pages = {}
        self.reads = []
        self.writes = []
        self.enterContext(
            patch(
                "spec_kit_git_flow.github.client.Client._api",
                autospec=True,
                side_effect=self.api,
            )
        )

    def main(self):
        client = Client("demo/tools")
        sync(client, Board(client, 5, lifecycle=True), catalog(self.specs))

    def api(self, client, method, endpoint, data=None, *, write=False, **kwargs):
        self.assertIsNone(client._token)
        if write:
            self.writes.append((method, endpoint, len(self.pages)))
            if endpoint == "graphql":
                card = {"id": "item-9999"}
                return {
                    "data": {"updateProjectV2ItemFieldValue": {"projectV2Item": card}}
                }
            return
        if endpoint == "graphql":
            self.assertIn("projectV2(number:", data["query"])
            start = len(self.pages) * 100
            self.assertLess(start, 10000)
            after = str(start) if start else None
            self.assertEqual(
                data["variables"], {"login": "demo", "number": 5, "after": after}
            )
            self.pages.append(after)
            if after in self.invalid_pages:
                return {"data": self.invalid_pages[after]}
            end = start + 100
            return {
                "data": page(
                    *(item(str(i), "2") for i in range(start, end)),
                    cursor=str(end) if end < 10000 else None,
                )
            }
        self.reads.append(endpoint.partition("?")[0])
        if self.reads[-1] == "repos/demo/tools/issues":
            return self.history
        if self.reads[-1] == "repos/demo/tools/issues/1/comments":
            return [[]]
        if self.reads[-1] == "repos/demo/tools/pulls":
            return [[]]
        self.assertTrue(self.reads[-1].startswith("repos/demo/tools/compare/main..."))
        return {"ahead_by": 0}

    def test_inactive_sync_reads_only_first_page_and_history(self):
        for checked in ("x", " "):
            with self.subTest(checked=checked):
                self.pages.clear()
                self.reads.clear()
                self.tasks.write_text(f"- [{checked}] T001 First")
                self.issue["state"] = "closed"
                self.main()
                self.assertEqual(self.pages, [None])
                self.assertEqual(self.reads, ["repos/demo/tools/issues"])
                self.assertFalse(self.writes)

    def test_checked_open_issue_finishes_reads_then_closes_and_moves_card(self):
        self.tasks.write_text("- [x] T001 First")
        self.main()
        self.assertEqual(len(self.pages), 100)
        self.assertEqual(
            self.writes,
            [
                ("POST", "repos/demo/tools/issues/1/comments", 100),
                ("PATCH", "repos/demo/tools/issues/1", 100),
                ("POST", "graphql", 100),
            ],
        )

    def test_checked_catalog_still_validates_late_issue_history(self):
        self.tasks.write_text("- [x] T001 First")
        self.history.append([dict(self.issue, number=2, state="closed")])
        with self.assertRaisesRegex(ValueError, "Duplicate issues"):
            self.main()
        self.assertEqual(self.pages, [None])
        self.assertFalse(self.writes)

    def test_active_sync_preserves_last_card_and_finishes_reads_before_writes(self):
        self.main()
        self.assertEqual(len(self.pages), 100)
        self.assertEqual(
            self.writes,
            [("PATCH", "repos/demo/tools/issues/1", 100)],
        )

    def test_inactive_sync_still_validates_first_page(self):
        self.tasks.write_text("- [x] T001 First")
        for invalid in (page(field=None), page(cursor=" "), page(public=True)):
            with self.subTest(invalid=invalid):
                self.pages.clear()
                self.invalid_pages[None] = invalid
                with self.assertRaises(RuntimeError):
                    self.main()
                self.assertEqual(self.pages, [None])
                self.assertFalse(self.writes)

    def test_invalid_later_pages_stop_active_sync_before_writes(self):
        changed = page()
        changed["user"]["projectV2"]["field"]["id"] = "replacement"
        for invalid in (
            {"user": None},
            page(public=True),
            page(closed=True),
            page(id="changed"),
            changed,
            page(item(" ", "0")),
            page(item("I", " ")),
            page(field=None),
            page(items=None),
            page(cursor="100"),
        ):
            with self.subTest(invalid=invalid):
                self.pages.clear()
                self.writes.clear()
                self.invalid_pages["200"] = invalid
                with self.assertRaises(RuntimeError):
                    self.main()
                self.assertEqual(self.pages, [None, "100", "200"])
                self.assertFalse(self.writes)
