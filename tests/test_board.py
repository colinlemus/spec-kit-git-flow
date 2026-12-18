import unittest
from unittest.mock import Mock

from spec_kit_github_flow.board import Board


def item(issue, option=None):
    return {
        "id": f"item-{issue}",
        "content": {"id": issue},
        "fieldValueByName": {"optionId": option} if option else None,
    }


def page(*nodes, cursor=None, **changes):
    names = ["Backlog", "In Progress", "Code Review", "Ready for Testing", "Done"]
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

    def test_add_then_update_only_once(self):
        self.api.side_effect = [
            page(),
            {"addProjectV2ItemById": {"item": item("I")}},
            updated("I"),
        ]
        board = Board(self.client, 5)
        board.ensure_item("I", "Backlog")
        board.ensure_item("I", "Backlog")
        board.set_status("I", "Backlog")
        _, add, update = self.api.call_args_list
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
            {"addProjectV2ItemById": {"item": item("B", "2")}},
        ]
        board = Board(self.client, 5)
        board.ensure_item("A", "In Progress")
        self.assertEqual(self.api.call_args.kwargs["option"], "1")
        board.ensure_item("B", "Backlog")
        board.set_status("B", "Code Review")
        self.assertEqual(self.api.call_count, 3)

    def test_replaces_automation_default_outside_the_workflow(self):
        data = page()
        options = data["user"]["projectV2"]["field"]["options"]
        options.append({"id": "other", "name": "Todo"})
        self.api.side_effect = [
            data,
            {"addProjectV2ItemById": {"item": item("I", "other")}},
            updated("I"),
        ]
        Board(self.client, 5).ensure_item("I", "Backlog")
        self.assertEqual(self.api.call_args.kwargs.get("option"), "0")

    def test_retry_after_failed_update_does_not_add_again(self):
        self.api.side_effect = [
            page(),
            {"addProjectV2ItemById": {"item": item("I")}},
            RuntimeError("unavailable"),
            updated("I"),
        ]
        board = Board(self.client, 5)
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            board.set_status("I", "Done")
        board.set_status("I", "Done")
        self.assertEqual(self.api.call_args_list[-2], self.api.call_args)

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
