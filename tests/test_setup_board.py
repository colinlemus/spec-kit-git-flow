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


def field(*names, **extra):
    options = [
        {"id": f"o-{name}", "name": name, "color": "RED", "description": name}
        for name in names
    ]
    return {"id": "field", "options": options, **extra}


TABLE = {"nodes": [{"layout": "TABLE_LAYOUT"}]}
DEFAULTS = ("Todo", "In progress", "Done")
UPDATED = {"updateProjectV2Field": {"__typename": "UpdateProjectV2FieldPayload"}}
VIEWED = {"createProjectV2View": {"__typename": "CreateProjectV2ViewPayload"}}


def board(**changes):
    return {
        "id": "project",
        "number": 7,
        "title": "DEMO · Spec Kit Git Flow",
        "closed": False,
        "public": False,
        "field": field(*STATUSES),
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

    def test_never_reconfigures_an_unsafe_or_conflicting_board(self):
        for change in (
            {"public": True},
            {"closed": True},
            {"field": None},
            {"field": {"options": []}},
            {"field": field("Todo", "todo")},
            {"repositories": {"nodes": []}},
        ):
            with self.subTest(change=change):
                self.api.reset_mock()
                found = board(views=TABLE, **change)
                self.api.side_effect = [projects(found), {"node": found}]
                with self.assertRaises(RuntimeError):
                    setup_board(self.client)
                self.assertEqual(self.api.call_count, 2)
                self.assertTrue(
                    all(
                        call.args[0].startswith("query")
                        for call in self.api.call_args_list
                    )
                )

    def test_rerun_completes_a_board_left_without_statuses_or_view(self):
        partial = board(field=field(*DEFAULTS), views=TABLE)
        self.api.side_effect = [
            projects(partial),
            {"node": partial},
            UPDATED,
            VIEWED,
            {"node": board(field=field(*STATUSES, "Todo"))},
        ]
        with patch("builtins.print") as output:
            self.assertEqual(setup_board(self.client), 7)
        _, _, configure, view, _ = self.api.call_args_list
        self.assertEqual(configure.kwargs["field"], "field")
        options = configure.kwargs["options"]
        self.assertEqual([o["name"] for o in options], [*STATUSES, "Todo"])
        self.assertEqual(
            [o.get("id") for o in options],
            [None, "o-In progress", None, None, "o-Done", "o-Todo"],
        )
        self.assertEqual(options[-1], {**field("Todo")["options"][0]})
        self.assertEqual(options[1]["color"], "RED")
        self.assertEqual(options[0]["color"], "GRAY")
        self.assertEqual(view.kwargs, {"project": "project"})
        message = output.call_args.args[0]
        self.assertIn("added Status options Backlog, Code Review", message)
        self.assertIn("renamed In progress to In Progress", message)
        self.assertIn("added the Tasks board view", message)

    def test_rerun_adds_only_what_is_missing(self):
        for found, writes in (
            (board(views=TABLE), ["createProjectV2View("]),
            (
                board(field=field("Blocked", *STATUSES[:-1])),
                ["updateProjectV2Field("],
            ),
        ):
            with self.subTest(writes=writes):
                self.api.reset_mock()
                self.api.side_effect = [
                    projects(found),
                    {"node": found},
                    VIEWED if "View" in writes[0] else UPDATED,
                    {"node": board()},
                ]
                with patch("builtins.print"):
                    self.assertEqual(setup_board(self.client), 7)
                mutations = [
                    c for c in self.api.call_args_list if c.args[0].startswith("mut")
                ]
                self.assertEqual(len(mutations), 1)
                self.assertIn(writes[0], mutations[0].args[0])
        options = mutations[0].kwargs["options"]
        self.assertEqual([o["name"] for o in options], [*STATUSES, "Blocked"])
        self.assertEqual(
            [o.get("id") for o in options],
            [*(f"o-{n}" for n in STATUSES[:-1]), None, "o-Blocked"],
        )

    def test_completion_github_did_not_apply_is_refused(self):
        partial = board(views=TABLE)
        self.api.side_effect = [
            projects(partial),
            {"node": partial},
            VIEWED,
            {"node": partial},
        ]
        with patch("builtins.print"), self.assertRaisesRegex(RuntimeError, "refusing"):
            setup_board(self.client)

    def test_configured_names_differing_only_in_case_are_refused(self):
        with self.assertRaisesRegex(RuntimeError, "differ only in case: Doing"):
            setup_board(self.client, {"progress": "Doing", "review": "doing"})
        self.api.assert_not_called()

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
        found = board(field=field("Backlog", "Doing", "QA", "Done", "Extra"))
        self.api.side_effect = [projects(found), {"node": found}]
        self.assertEqual(setup_board(self.client, CONFIGURED), 7)
        self.assertTrue(
            all(c.args[0].startswith("query") for c in self.api.call_args_list)
        )

    def test_existing_board_missing_a_configured_name_gets_it_added(self):
        found = board(field=field("Backlog", "Doing", "Done"))
        done = board(field=field("Backlog", "Doing", "QA", "Done"))
        self.api.side_effect = [
            projects(found),
            {"node": found},
            UPDATED,
            {"node": done},
        ]
        with patch("builtins.print"):
            self.assertEqual(setup_board(self.client, CONFIGURED), 7)
        options = self.api.call_args_list[2].kwargs["options"]
        self.assertEqual(
            [o["name"] for o in options], ["Backlog", "Doing", "QA", "Done"]
        )
        self.assertEqual(options[2]["color"], "BLUE")

    def test_a_new_board_gets_the_configured_names_once(self):
        wanted = list(dict.fromkeys(names(CONFIGURED).values()))
        made = board(field=field(*wanted))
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
