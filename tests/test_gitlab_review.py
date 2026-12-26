import unittest
from unittest.mock import Mock

from spec_kit_git_flow.gitlab.client import ApiError
from spec_kit_git_flow.gitlab.issues import GitLabHost

REF = "task/001-T001"
TIP = "a" * 40
TITLE = "[001 T001] Find"
BODY = "Refs #3"


class OpenReview(unittest.TestCase):
    def setUp(self):
        self.client = Mock(project_id=42)
        self.host = GitLabHost(self.client, "trunk")
        self.reply = {
            "iid": 7,
            "state": "opened",
            "draft": False,
            "source_project_id": 42,
            "target_project_id": 42,
            "source_branch": REF,
            "target_branch": "trunk",
            "sha": TIP,
        }
        self.client.post.return_value = self.reply

    def test_posts_one_merge_request_to_configured_main(self):
        review = self.host.open_review(REF, TITLE, BODY, TIP)
        self.assertEqual(review, {"number": 7, "state": "open", "draft": False})
        self.client.post.assert_called_once_with(
            "merge_requests",
            {
                "source_branch": REF,
                "target_branch": "trunk",
                "title": TITLE,
                "description": BODY,
            },
        )

    def test_legacy_non_draft_response(self):
        self.reply["work_in_progress"] = self.reply.pop("draft")
        review = self.host.open_review(REF, TITLE, BODY, TIP)
        self.assertFalse(review["draft"])

    def test_refuses_unconfirmed_creation_without_repeating_or_leaking_reply(self):
        for reply in (
            None,
            {"message": "private"},
            {k: v for k, v in self.reply.items() if k != "draft"},
            dict(self.reply, draft=True),
            dict(self.reply, draft=0),
            dict(self.reply, work_in_progress=True),
            dict(self.reply, iid=True),
            dict(self.reply, iid=0),
            dict(self.reply, state="closed"),
            dict(self.reply, state="locked"),
            dict(self.reply, state=[]),
            dict(self.reply, source_project_id=99),
            dict(self.reply, target_project_id=99),
            dict(self.reply, project_id=99),
            dict(self.reply, source_branch="private"),
            dict(self.reply, target_branch="main"),
            dict(self.reply, sha="b" * 40),
        ):
            with self.subTest(reply=reply):
                self.client.post.reset_mock()
                self.client.post.return_value = reply
                with self.assertRaisesRegex(RuntimeError, "merge request") as error:
                    self.host.open_review(REF, TITLE, BODY, TIP)
                self.assertNotIn("private", str(error.exception))
                self.client.post.assert_called_once()

    def test_unknown_outcome_is_not_retried(self):
        self.client.post.side_effect = ApiError("GitLab API POST failed", 500)
        with self.assertRaises(ApiError):
            self.host.open_review(REF, TITLE, BODY, TIP)
        self.client.post.assert_called_once()

    def test_candidates_retain_head_and_body_only_for_open_reviews(self):
        legacy = dict(self.reply, iid=8, work_in_progress=True, description=None)
        del legacy["draft"]
        self.client.pages.return_value = [
            dict(self.reply, description=BODY),
            legacy,
            dict(self.reply, iid=9, state="closed"),
            dict(self.reply, iid=10, state="merged"),
            dict(self.reply, iid=11, source_project_id=99),
            dict(self.reply, iid=12, target_project_id=99),
            dict(self.reply, iid=13, target_branch="main"),
        ]
        self.assertEqual(
            self.host.review_candidates(REF),
            [
                dict(number=7, state="open", draft=False, tip=TIP, body=BODY),
                dict(number=8, state="open", draft=True, tip=TIP, body=None),
                dict(number=9, state="closed", draft=False),
                dict(number=10, state="merged", draft=False),
            ],
        )
        self.client.pages.assert_called_once()
        self.client.post.assert_not_called()

    def test_unclear_candidates_do_not_allow_creating_a_duplicate(self):
        for row in (
            dict(self.reply, state="locked"),
            dict(self.reply, draft=0),
            dict(self.reply, work_in_progress="false"),
            dict(self.reply, source_project_id=None),
            dict(self.reply, target_project_id="42"),
            {k: v for k, v in self.reply.items() if k != "draft"},
            {k: v for k, v in self.reply.items() if k != "target_project_id"},
        ):
            with self.subTest(row=row):
                self.client.pages.return_value = [row]
                with self.assertRaisesRegex(RuntimeError, "merge request"):
                    self.host.review_candidates(REF)
        self.client.post.assert_not_called()

    def test_sync_recognizes_existing_references_without_needing_another_read(self):
        self.client.pages.return_value = [
            dict(self.reply, description=BODY),
            dict(self.reply, iid=8, description=""),
            dict(self.reply, iid=9, description=None),
        ]
        self.assertEqual(
            self.host.reviews(REF),
            [
                dict(number=7, state="open", draft=False, body=BODY),
                dict(number=8, state="open", draft=False),
                dict(number=9, state="open", draft=False),
            ],
        )
        self.client.pages.assert_called_once()

    def test_existing_drafts_are_open_only_for_the_same_project_and_branches(self):
        self.client.pages.return_value = [
            dict(self.reply, draft=True),
            dict(self.reply, iid=8, source_project_id=99),
            dict(self.reply, iid=9, target_project_id=99),
            dict(self.reply, iid=10, target_branch="main"),
            dict(self.reply, iid=11, source_branch="task/001-T002"),
        ]
        self.assertEqual(
            self.host.reviews(REF),
            [{"number": 7, "state": "open", "draft": True}],
        )
        self.client.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
