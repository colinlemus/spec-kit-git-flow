import unittest
from unittest.mock import Mock, patch

from spec_kit_git_flow.github.board import STATUSES
from spec_kit_git_flow.github.client import Client
from spec_kit_git_flow.github.setup_board import main, setup_board
from spec_kit_git_flow.stages import names


def projects(*nodes, cursor=None):
    return {
        "repository": {"id": "repo", "owner": {"id": "owner"}},
        "user": {
            "id": "owner",
            "projectsV2": {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor},
            },
        },
    }


def board(**changes):
    return {
        "id": "project",
        "number": 7,
        "title": "DEMO · Spec Kit Git Flow",
        "closed": False,
        "public": False,
        "field": {"options": [{"name": name} for name in STATUSES]},
        "views": {"nodes": [{"layout": "BOARD_LAYOUT"}]},
        "repositories": {"nodes": [{"id": "repo"}]},
        **changes,
    }


def created(**changes):
    field = {
        "id": "field",
        "options": [
            {"id": "a", "name": "Todo"},
            {"id": "b", "name": "In progress"},
            {"id": "c", "name": "Done"},
        ],
    }
    return {"createProjectV2": {"projectV2": board(field=field, **changes)}}


class SetupBoardTests(unittest.TestCase):
    def setUp(self):
        self.client = Client("alice/demo")
        self.api = self.client.graphql = Mock()

    def test_creates_and_verifies_private_board_with_preserved_options(self):
        self.api.side_effect = [
            projects({"title": "Other", "id": "other"}),
            created(),
            {"updateProjectV2Field": {"__typename": "UpdateProjectV2FieldPayload"}},
            {"createProjectV2View": {"__typename": "CreateProjectV2ViewPayload"}},
            {"node": board()},
        ]
        self.assertEqual(setup_board(self.client), 7)
        _, create, configure, view, check = self.api.call_args_list
        self.assertIn("createProjectV2(", create.args[0])
        self.assertEqual(
            create.kwargs,
            {"owner": "owner", "repo": "repo", "title": "DEMO · Spec Kit Git Flow"},
        )
        self.assertIn("updateProjectV2Field(", configure.args[0])
        self.assertEqual(configure.kwargs["field"], "field")
        options = configure.kwargs["options"]
        self.assertEqual([o["name"] for o in options], list(STATUSES))
        self.assertTrue(all(o["color"] and o["description"] for o in options))
        self.assertEqual([options[1]["id"], options[-1]["id"]], ["b", "c"])
        self.assertIn("createProjectV2View(", view.args[0])
        self.assertIn("BOARD_LAYOUT", view.args[0])
        self.assertEqual(view.kwargs, {"project": "project"})
        self.assertEqual(check.kwargs, {"project": "project"})

    def test_legacy_title_reuses_existing_board(self):
        for title in (
            "DEMO Spec Tasks",
            "demo spec tasks",
            "DEMO · Spec Kit GitHub Flow",
            "demo · spec kit github flow",
        ):
            with self.subTest(title=title):
                self.api.reset_mock()
                previous = board(title=title)
                self.api.side_effect = [projects(previous), {"node": previous}]
                self.assertEqual(setup_board(self.client), 7)
                self.assertTrue(
                    all(c.args[0].startswith("query") for c in self.api.call_args_list)
                )

    def test_legacy_and_new_titles_together_refuse_to_choose(self):
        for legacy in ("DEMO · Spec Kit GitHub Flow", "DEMO Spec Tasks"):
            with self.subTest(legacy=legacy):
                self.api.reset_mock()
                self.api.side_effect = None
                self.api.return_value = projects(
                    board(), board(id="legacy", title=legacy)
                )
                with self.assertRaisesRegex(RuntimeError, "refusing to choose"):
                    setup_board(self.client)
                self.api.assert_called_once()

    def test_existing_matching_board_is_read_only_across_pages(self):
        self.api.side_effect = [
            projects(cursor="second"),
            projects(board()),
            {"node": board()},
        ]
        with (
            patch(
                "spec_kit_git_flow.github.setup_board.Client", return_value=self.client
            ),
            patch("builtins.print") as output,
        ):
            main(["alice/demo"])
        self.assertIn(
            "https://github.com/users/alice/projects/7", str(output.call_args)
        )
        self.assertEqual(self.api.call_args_list[1].kwargs["after"], "second")
        self.assertTrue(
            all(call.args[0].startswith("query") for call in self.api.call_args_list)
        )

    def test_never_reconfigures_an_existing_or_incomplete_board(self):
        for change in (
            {"public": True},
            {"closed": True},
            {"field": None},
            {"repositories": {"nodes": []}},
            {"views": {"nodes": [{"layout": "TABLE_LAYOUT"}]}},
            {"field": {"options": [{"name": "Todo"}]}},
        ):
            with self.subTest(change=change):
                self.api.reset_mock()
                self.api.side_effect = [projects(board()), {"node": board(**change)}]
                with self.assertRaises(RuntimeError):
                    setup_board(self.client)
                self.assertTrue(
                    all(
                        call.args[0].startswith("query")
                        for call in self.api.call_args_list
                    )
                )

    def test_ambiguous_or_inaccessible_destination_does_not_write(self):
        for result in (
            projects(board(), board(id="duplicate")),
            {**projects(), "user": None},
            {**projects(), "repository": None},
            {**projects(), "repository": {"id": "repo", "owner": {"id": "other"}}},
        ):
            with self.subTest(result=result):
                self.api.reset_mock()
                self.api.return_value = result
                with self.assertRaises(RuntimeError):
                    setup_board(self.client)
                self.api.assert_called_once()

    def test_unexpected_public_project_stops_before_configuration(self):
        self.api.side_effect = [projects(), created(public=True)]
        with self.assertRaises(RuntimeError):
            setup_board(self.client)
        self.assertEqual(self.api.call_count, 2)


CONFIGURED = {"progress": "Doing", "review": "Doing", "ready": "QA"}


class ConfiguredNamesTests(unittest.TestCase):
    def setUp(self):
        self.client = Client("alice/demo")
        self.api = self.client.graphql = Mock()

    def test_existing_board_with_every_configured_name_is_accepted(self):
        options = [{"name": n} for n in ("Backlog", "Doing", "QA", "Done", "Extra")]
        found = board(field={"options": options})
        self.api.side_effect = [projects(found), {"node": found}]
        self.assertEqual(setup_board(self.client, CONFIGURED), 7)
        self.assertTrue(
            all(c.args[0].startswith("query") for c in self.api.call_args_list)
        )

    def test_existing_board_missing_a_configured_name_is_refused(self):
        self.api.side_effect = [projects(board()), {"node": board()}]
        with self.assertRaisesRegex(RuntimeError, "statuses"):
            setup_board(self.client, CONFIGURED)
        self.assertTrue(
            all(c.args[0].startswith("query") for c in self.api.call_args_list)
        )

    def test_a_new_board_gets_the_configured_names_once(self):
        wanted = list(dict.fromkeys(names(CONFIGURED).values()))
        made = board(field={"options": [{"name": n} for n in wanted]})
        self.api.side_effect = [
            projects(),
            created(),
            {"updateProjectV2Field": {"__typename": "UpdateProjectV2FieldPayload"}},
            {"createProjectV2View": {"__typename": "CreateProjectV2ViewPayload"}},
            {"node": made},
        ]
        self.assertEqual(setup_board(self.client, CONFIGURED), 7)
        options = self.api.call_args_list[2].kwargs["options"]
        self.assertEqual([o["name"] for o in options], wanted)
        self.assertEqual([o.get("id") for o in options], [None, None, None, "c"])
        self.assertEqual(options[1]["color"], "YELLOW")
