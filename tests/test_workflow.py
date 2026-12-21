import unittest

from spec_kit_git_flow.workflow import STAGES, describe, map_statuses


def board(backlog, progress, review, ready, done):
    return dict(zip(STAGES, (backlog, progress, review, ready, done), strict=True))


class MapStatusesTests(unittest.TestCase):
    def test_stage_ids_in_git_order(self):
        self.assertEqual(STAGES, ("backlog", "progress", "review", "ready", "done"))

    def test_github_projects_default(self):
        self.assertEqual(
            map_statuses(["Todo", "In Progress", "Done"]),
            board("Todo", "In Progress", "In Progress", "In Progress", "Done"),
        )

    def test_github_template_leaves_bare_ready_unused(self):
        self.assertEqual(
            map_statuses(["Backlog", "Ready", "In progress", "In review", "Done"]),
            board("Backlog", "In progress", "In review", "In review", "Done"),
        )

    def test_bare_ready_is_backlog_only_when_backlog_is_unmatched(self):
        self.assertEqual(
            map_statuses(["Ready", "In progress", "Done"]),
            board("Ready", "In progress", "In progress", "In progress", "Done"),
        )
        self.assertEqual(
            map_statuses(["Planned", "In progress", "Ready", "Done"]),
            board("Planned", "In progress", "In progress", "In progress", "Done"),
        )

    def test_project_defaults_are_identity(self):
        names = ["Backlog", "In Progress", "Code Review", "Ready for Testing", "Done"]
        self.assertEqual(map_statuses(names), board(*names))

    def test_gitlab_default_board(self):
        self.assertEqual(
            map_statuses(["Open", "To Do", "Doing", "Closed"]),
            board("Open", "Doing", "Doing", "Doing", "Closed"),
        )

    def test_gitlab_scoped_workflow_labels_keep_original_names(self):
        names = [
            "workflow::To Do",
            "workflow::In Progress",
            "workflow::Code Review",
            "workflow::QA",
            "workflow::Done",
        ]
        self.assertEqual(map_statuses(names), board(*names))

    def test_jira_like_board(self):
        names = ["To Do", "In Progress", "In Review", "QA", "Done"]
        self.assertEqual(map_statuses(names), board(*names))

    def test_odd_names(self):
        names = ["📥 New", "🚧 WIP", "Peer Review", "Staging", "Shipped"]
        self.assertEqual(map_statuses(names), board(*names))

    def test_unknown_ends_take_backlog_and_done_by_order(self):
        self.assertEqual(
            map_statuses(["Alpha", "Doing", "Gamma"]),
            board("Alpha", "Doing", "Doing", "Doing", "Gamma"),
        )

    def test_unused_middle_columns_take_unmatched_stages_in_order(self):
        self.assertEqual(
            map_statuses(["Todo", "Review", "Mystery", "Done"]),
            board("Todo", "Todo", "Review", "Mystery", "Done"),
        )
        self.assertEqual(
            map_statuses(["Todo", "Doing", "Gamma", "Delta", "Done"]),
            board("Todo", "Doing", "Gamma", "Delta", "Done"),
        )

    def test_review_fills_from_progress_and_ready_from_filled_review(self):
        self.assertEqual(
            map_statuses(["Todo", "Doing", "QA", "Done"]),
            board("Todo", "Doing", "Doing", "QA", "Done"),
        )
        self.assertEqual(
            map_statuses(["Todo", "Doing", "Review", "Done"]),
            board("Todo", "Doing", "Review", "Review", "Done"),
        )

    def test_progress_unmatched_takes_backlog_name(self):
        self.assertEqual(
            map_statuses(["Todo", "Review", "Done"]),
            board("Todo", "Todo", "Review", "Review", "Done"),
        )

    def test_two_columns(self):
        self.assertEqual(
            map_statuses(["Doing", "Done"]),
            board("Doing", "Doing", "Doing", "Doing", "Done"),
        )

    def test_done_takes_last_unknown_column(self):
        self.assertEqual(
            map_statuses(["Todo", "Doing", "Review", "Mystery"]),
            board("Todo", "Doing", "Review", "Review", "Mystery"),
        )

    def test_unusable_input_returns_none(self):
        for columns in (
            [],
            (),
            ["Done"],
            ["Done", "Done"],
            ["Todo", "", "   "],
            [None, 3, "Todo"],
            [" Todo ", "Todo"],
        ):
            with self.subTest(columns=columns):
                self.assertIsNone(map_statuses(columns))

    def test_skips_non_strings_blanks_and_duplicates(self):
        self.assertEqual(
            map_statuses([None, "  Todo  ", "", "Todo", 7, "Doing", "Done", "Done"]),
            board("Todo", "Doing", "Doing", "Doing", "Done"),
        )

    def test_punctuation_case_and_separator_variants(self):
        for progress in (
            "In-Progress",
            "in_progress",
            "IN PROGRESS",
            "In  progress!",
            "inprogress",
        ):
            with self.subTest(progress=progress):
                self.assertEqual(
                    map_statuses(
                        ["TO-DO", progress, "Code_Review", "ready-for-qa", "DONE."]
                    ),
                    board("TO-DO", progress, "Code_Review", "ready-for-qa", "DONE."),
                )

    def test_whole_word_containment(self):
        self.assertEqual(
            map_statuses(
                [
                    "New ideas",
                    "Started work",
                    "Code review ✅",
                    "Ready for QA",
                    "Done 🎉",
                ]
            ),
            board(
                "New ideas", "Started work", "Code review ✅", "Ready for QA", "Done 🎉"
            ),
        )
        self.assertIsNone(
            map_statuses(["Openness", "Doings", "Reviewed?", "Contested", "Undone"])
        )

    def test_exact_match_wins_over_containment(self):
        self.assertEqual(
            map_statuses(["Review backlog", "Backlog", "Doing", "Done"]),
            board("Backlog", "Doing", "Review backlog", "Review backlog", "Done"),
        )

    def test_no_column_serves_two_stages_in_meaning_pass(self):
        mapping = map_statuses(["Todo", "Doing", "QA", "Review done"])
        self.assertEqual(mapping["done"], "Review done")
        self.assertEqual(mapping["review"], "Doing")
        mapping = map_statuses(["Todo", "Done", "Doing", "Review", "QA review"])
        self.assertEqual(mapping["review"], "Review")
        self.assertEqual(mapping["ready"], "QA review")

    def test_first_matching_column_wins(self):
        self.assertEqual(
            map_statuses(["Open", "Todo", "Doing", "Done", "Closed"]),
            board("Open", "Doing", "Doing", "Doing", "Done"),
        )

    def test_returns_all_five_stages(self):
        self.assertEqual(tuple(map_statuses(["x", "Doing", "y"])), STAGES)


class ReviewedBoardsTests(unittest.TestCase):
    def assertBoards(self, cases):
        for columns, expected in cases:
            with self.subTest(columns=columns):
                self.assertEqual(map_statuses(columns), expected)

    def test_non_workflow_columns_are_never_stages(self):
        self.assertBoards(
            [
                (["Todo", "Doing", name, "Done"], board("Todo", *["Doing"] * 3, "Done"))
                for name in (
                    "Blocked",
                    "On Hold",
                    "Waiting",
                    "Cancelled",
                    "Won't Fix",
                    "wontfix",
                    "Archived",
                    "Duplicate",
                    "Icebox",
                    "High priority",
                    "P1",
                    "Next",
                )
            ]
            + [
                (
                    ["Doing", "Review", "Done", "Archive"],
                    board("Doing", "Doing", "Review", "Review", "Done"),
                ),
                (
                    ["In Progress", "Done", "Won't Fix"],
                    board(*["In Progress"] * 4, "Done"),
                ),
                (
                    ["Icebox", "Backlog", "Doing", "Done"],
                    board("Backlog", "Doing", "Doing", "Doing", "Done"),
                ),
            ]
        )

    def test_waiting_for_a_stage_is_that_stage(self):
        self.assertBoards(
            [
                (
                    ["Todo", "Doing", "Waiting for review", "Done"],
                    board(
                        "Todo",
                        "Doing",
                        "Waiting for review",
                        "Waiting for review",
                        "Done",
                    ),
                ),
                (
                    ["Todo", "Doing", "Awaiting security release", "Done"],
                    board("Todo", "Doing", "Doing", "Doing", "Done"),
                ),
            ]
        )

    def test_done_by_containment_only_when_last(self):
        self.assertBoards(
            [
                (
                    ["To Do", "In Progress", "Dev Complete", "QA", "Deployed"],
                    board("To Do", "In Progress", "In Progress", "QA", "Deployed"),
                ),
                (
                    ["Todo", "Doing", "Code complete", "Testing", "Live"],
                    board("Todo", "Doing", "Doing", "Testing", "Live"),
                ),
                (
                    ["Backlog", "Dev done", "QA", "Prod"],
                    board("Backlog", "Dev done", "Dev done", "QA", "Prod"),
                ),
                (
                    ["Todo", "Doing", "Dev Complete", "Mystery"],
                    board("Todo", "Doing", "Doing", "Doing", "Dev Complete"),
                ),
            ]
        )

    def test_backlog_falls_back_only_before_the_first_working_column(self):
        self.assertBoards(
            [
                (
                    ["Ideas", "Doing", "Done"],
                    board("Ideas", "Doing", "Doing", "Doing", "Done"),
                ),
                (
                    ["Doing", "Mystery", "Done"],
                    board("Doing", "Doing", "Mystery", "Mystery", "Done"),
                ),
                (
                    ["In progress", "Ready", "Done"],
                    board(*["In progress"] * 4, "Done"),
                ),
            ]
        )

    def test_negated_names_mean_backlog(self):
        self.assertBoards(
            [
                (
                    ["Not started", "Working", "Done"],
                    board("Not started", "Working", "Working", "Working", "Done"),
                ),
                (
                    ["Not done", "Doing", "Done"],
                    board("Not done", "Doing", "Doing", "Doing", "Done"),
                ),
                (
                    ["Backlog", "Not started", "Doing", "Done"],
                    board("Backlog", "Doing", "Doing", "Doing", "Done"),
                ),
            ]
        )

    def test_no_distinct_done_column_imports_nothing(self):
        for columns in (
            ["Todo", "In Progress", "In Review"],
            ["Todo", "Doing"],
            ["In Progress", "Review"],
            ["Todo", "Doing", "Archive", "Review"],
            ["Todo", "Doing", "Blocked"],
        ):
            with self.subTest(columns=columns):
                self.assertIsNone(map_statuses(columns))

    def test_no_working_column_imports_nothing(self):
        for columns in (
            ["Needs triage", "High priority", "Low priority", "Closed"],
            ["P0", "P1", "P2", "Done"],
            ["Now", "Next", "Later", "Done"],
            ["Todo", "Done"],
            ["First", "Second"],
            ["Alpha", "Beta", "Gamma"],
            ["Not started", "Done"],
            ["Todo", "Review done"],
        ):
            with self.subTest(columns=columns):
                self.assertIsNone(map_statuses(columns))


class DescribeTests(unittest.TestCase):
    def test_lines_in_stage_order(self):
        self.assertEqual(
            describe(board("Todo", "Doing", "Doing", "QA", "Done")),
            [
                "backlog → Todo",
                "progress → Doing",
                "review → Doing",
                "ready → QA",
                "done → Done",
            ],
        )

    def test_empty_mapping(self):
        self.assertEqual(describe(None), [])
        self.assertEqual(describe({}), [])


class GitLabLabelsTests(unittest.TestCase):
    def test_gitlab_org_workflow_labels_in_priority_order(self):
        names = [
            "workflow::next",
            "workflow::in dev",
            "workflow::blocked",
            "workflow::complete",
            "workflow::in review",
            "workflow::refinement",
            "workflow::staging",
            "workflow::ready for review",
            "workflow::backlog",
            "workflow::ready for development",
            "workflow::verification",
        ]
        self.assertEqual(
            map_statuses(names),
            {
                "backlog": "workflow::backlog",
                "progress": "workflow::in dev",
                "review": "workflow::in review",
                "ready": "workflow::staging",
                "done": "workflow::complete",
            },
        )

    def test_gitlab_handbook_labels_in_alphabetical_order(self):
        names = [
            f"workflow::{name}"
            for name in (
                "awaiting security release",
                "blocked",
                "complete",
                "design",
                "in dev",
                "in review",
                "planning breakdown",
                "problem validation",
                "production",
                "ready for development",
                "refinement",
                "scheduling",
                "solution validation",
                "staging",
                "start",
                "validation backlog",
                "verification",
            )
        ]
        self.assertEqual(
            map_statuses(names),
            board(
                "workflow::ready for development",
                "workflow::in dev",
                "workflow::in review",
                "workflow::staging",
                "workflow::complete",
            ),
        )


class WorkingTests(unittest.TestCase):
    def test_needs_a_progress_review_or_testing_column(self):
        from spec_kit_git_flow.workflow import working

        self.assertTrue(working(["To Do", "Doing", "Closed"]))
        self.assertTrue(working(["Backlog", "Code review ✅"]))
        self.assertTrue(working(["workflow::QA"]))
        self.assertFalse(working(["UX", "Plan [DEPRECATED]", "frontend", "Open"]))
        self.assertFalse(working(["Todo", "Done"]))
        self.assertFalse(working([]))

    def test_negated_and_non_workflow_names_are_not_work(self):
        from spec_kit_git_flow.workflow import working

        self.assertFalse(working(["Not started", "Done"]))
        self.assertFalse(working(["Blocked", "On hold", "Ready for dev"]))
        self.assertTrue(working(["Working"]))
        self.assertTrue(working(["Waiting for review"]))


if __name__ == "__main__":
    unittest.main()
