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
        names = ["Icebox", "🚧 WIP", "Peer Review", "Staging", "Shipped"]
        self.assertEqual(map_statuses(names), board(*names))

    def test_unknown_words_use_order_and_fill(self):
        self.assertEqual(
            map_statuses(["Alpha", "Beta", "Gamma"]),
            board("Alpha", "Beta", "Beta", "Beta", "Gamma"),
        )

    def test_unused_middle_columns_take_unmatched_stages_in_order(self):
        self.assertEqual(
            map_statuses(["Todo", "Review", "Mystery", "Done"]),
            board("Todo", "Todo", "Review", "Mystery", "Done"),
        )
        self.assertEqual(
            map_statuses(["Alpha", "Beta", "Gamma", "Delta", "Omega"]),
            board("Alpha", "Beta", "Gamma", "Delta", "Omega"),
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
            map_statuses(["Todo", "Done"]),
            board("Todo", "Todo", "Todo", "Todo", "Done"),
        )
        self.assertEqual(
            map_statuses(["First", "Second"]),
            board("First", "First", "First", "First", "Second"),
        )

    def test_backlog_and_done_fall_back_to_ends_when_all_used(self):
        self.assertEqual(
            map_statuses(["In Progress", "Review"]),
            board("In Progress", "In Progress", "Review", "Review", "Review"),
        )

    def test_done_takes_last_unused_column(self):
        self.assertEqual(
            map_statuses(["Todo", "Doing", "Archive", "Review"]),
            board("Todo", "Doing", "Review", "Review", "Archive"),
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
            map_statuses([None, "  Todo  ", "", "Todo", 7, "Done", "Done"]),
            board("Todo", "Todo", "Todo", "Todo", "Done"),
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
        self.assertEqual(
            map_statuses(["Openness", "Doings", "Reviewed?", "Contested", "Undone"]),
            board("Openness", "Doings", "Reviewed?", "Contested", "Undone"),
        )

    def test_exact_match_wins_over_containment(self):
        self.assertEqual(
            map_statuses(["Review backlog", "Backlog", "Doing", "Done"]),
            board("Backlog", "Doing", "Review backlog", "Review backlog", "Done"),
        )

    def test_no_column_serves_two_stages_in_meaning_pass(self):
        mapping = map_statuses(["Todo", "Review done", "Doing", "QA"])
        self.assertEqual(mapping["done"], "Review done")
        self.assertEqual(mapping["review"], "Doing")
        mapping = map_statuses(["Todo", "Done", "Doing", "Review", "QA review"])
        self.assertEqual(mapping["review"], "Review")
        self.assertEqual(mapping["ready"], "QA review")

    def test_first_matching_column_wins(self):
        self.assertEqual(
            map_statuses(["Open", "Todo", "Done", "Closed"]),
            board("Open", "Open", "Open", "Open", "Done"),
        )

    def test_returns_all_five_stages(self):
        self.assertEqual(tuple(map_statuses(["x", "y"])), STAGES)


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


class WorkingTests(unittest.TestCase):
    def test_needs_a_progress_review_or_testing_column(self):
        from spec_kit_git_flow.workflow import working

        self.assertTrue(working(["To Do", "Doing", "Closed"]))
        self.assertTrue(working(["Backlog", "Code review ✅"]))
        self.assertTrue(working(["workflow::QA"]))
        self.assertFalse(working(["UX", "Plan [DEPRECATED]", "frontend", "Open"]))
        self.assertFalse(working(["Todo", "Done"]))
        self.assertFalse(working([]))


if __name__ == "__main__":
    unittest.main()
