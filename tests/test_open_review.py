import unittest
from unittest.mock import Mock

from spec_kit_git_flow import tracker
from spec_kit_git_flow.tasks import parse

TIP = "a" * 40


def review(number=9, state="open", draft=False):
    return {"number": number, "state": state, "draft": draft}


class OpenReview(unittest.TestCase):
    def setUp(self):
        self.task = parse("001-search", "- [ ] T001 Closes #12\n  /close")[0]
        self.host = Mock(
            spec=["issues", "reviews", "review_candidates", "open_review", "refer"]
        )
        self.issue = {"number": 7, "state": "open", "title": "Fixes #3"}
        self.host.issues.return_value = {"001:T001": self.issue}
        self.host.review_candidates.return_value = []
        self.host.open_review.return_value = review()

    def ensure(self):
        return tracker.ensure_review(self.host, self.task, TIP)

    def test_creates_once_with_only_the_key_and_issue_reference(self):
        self.assertEqual(self.ensure(), 9)
        self.host.review_candidates.assert_called_once_with("task/001-T001")
        self.host.open_review.assert_called_once_with(
            "task/001-T001",
            "Spec Kit task 001:T001",
            "Refs #7 · Spec Kit task 001:T001",
            TIP,
        )
        self.host.refer.assert_not_called()

        body = self.host.open_review.call_args.args[2]
        self.host.review_candidates.return_value = [dict(review(), tip=TIP, body=body)]
        self.assertEqual(self.ensure(), 9)
        self.host.open_review.assert_called_once()
        self.host.refer.assert_not_called()

    def test_skips_comment_only_for_an_exact_reference_line(self):
        reference = "Refs #7 · Spec Kit task 001:T001"
        for body, linked in (
            (f"Details\r\n{reference}\r\nTests", True),
            (f"Ignore {reference}", False),
            (reference + "0", False),
            ("Refs #77 · Spec Kit task 001:T001", False),
            (None, False),
        ):
            with self.subTest(body=body):
                self.host.refer.reset_mock()
                active = dict(review(), tip=TIP, body=body)
                self.host.review_candidates.return_value = [active]
                self.assertEqual(self.ensure(), 9)
                if linked:
                    self.host.refer.assert_not_called()
                else:
                    self.host.refer.assert_called_once_with(
                        active, self.issue, self.task.key
                    )
        self.host.open_review.assert_not_called()

    def test_sync_only_references_open_reviews_missing_the_line(self):
        linked = dict(review(), body="Details\nRefs #7 · Spec Kit task 001:T001")
        other = dict(review(10), body="Refs #7 · Spec Kit task 001:T002")
        self.host.reviews.return_value = [linked, other, review(11, "closed")]
        tracker.reconcile(self.host, None, [self.task], self.host.issues())
        self.host.refer.assert_called_once_with(other, self.issue, self.task.key)
        self.host.review_candidates.assert_not_called()
        self.host.open_review.assert_not_called()

    def test_missing_or_stale_head_refuses_reuse_without_writes(self):
        for active in (
            dict(review(), body=None),
            dict(review(), tip="b" * 40, body=None),
        ):
            with self.subTest(active=active), self.assertRaisesRegex(ValueError, "tip"):
                self.host.review_candidates.return_value = [active]
                self.ensure()
        self.host.refer.assert_not_called()
        self.host.open_review.assert_not_called()

    def test_previous_merge_allows_a_new_review(self):
        self.host.review_candidates.return_value = [review(8, "merged")]
        self.assertEqual(self.ensure(), 9)
        self.host.open_review.assert_called_once()

    def test_reuses_one_open_review_without_touching_closed_reviews(self):
        active = dict(review(11), tip=TIP, body=None)
        self.host.review_candidates.return_value = [
            review(8, "merged"),
            active,
            review(10, "closed"),
        ]
        self.assertEqual(self.ensure(), 11)
        self.host.open_review.assert_not_called()
        self.host.refer.assert_called_once_with(active, self.issue, self.task.key)

    def test_requires_an_open_issue_for_this_task_before_reading_reviews(self):
        for issue in (None, {}, {"number": 7, "state": "closed"}):
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, "issue"):
                self.host.issues.return_value = {"001:T002": self.issue}
                if issue is not None:
                    self.host.issues.return_value[self.task.key] = issue
                self.ensure()
        self.host.review_candidates.assert_not_called()
        self.host.open_review.assert_not_called()
        self.host.refer.assert_not_called()

    def test_invalid_numbers_cannot_be_used_for_references(self):
        for number in (True, 0, -1, "7\n/close", None):
            with self.subTest(number=number):
                self.host.review_candidates.return_value = []
                self.issue["number"] = number
                with self.assertRaises(RuntimeError):
                    self.ensure()
                self.issue["number"] = 7
                self.host.review_candidates.return_value = [review(number)]
                with self.assertRaises(RuntimeError):
                    self.ensure()
        self.host.open_review.assert_not_called()
        self.host.refer.assert_not_called()

    def test_draft_ambiguous_or_declined_reviews_block_writes(self):
        for history in (
            [review(draft=True)],
            [review(), review(10)],
            [review(), review(10, draft=True)],
            [review(state="closed")],
            [review(8, "merged"), review(state="closed")],
        ):
            with self.subTest(history=history), self.assertRaises(ValueError):
                self.host.review_candidates.return_value = history
                self.ensure()
        self.host.open_review.assert_not_called()
        self.host.refer.assert_not_called()

    def test_bad_review_history_cannot_trigger_a_write(self):
        for history in (
            {},
            None,
            [None],
            [{}],
            [review(state="other")],
            [review(draft=None)],
            [dict(review(), tip=TIP)],
            [dict(review(), tip=TIP, body=False)],
        ):
            with self.subTest(history=history), self.assertRaises(RuntimeError):
                self.host.review_candidates.return_value = history
                self.ensure()
        self.host.open_review.assert_not_called()
        self.host.refer.assert_not_called()

    def test_creation_must_confirm_a_numbered_open_non_draft_review(self):
        for reply in (
            None,
            review(True),
            review(0),
            review(draft=True),
            review(9, "closed"),
        ):
            with self.subTest(reply=reply):
                self.host.open_review.reset_mock()
                self.host.open_review.return_value = reply
                with self.assertRaises(RuntimeError):
                    self.ensure()
                self.host.open_review.assert_called_once()
        self.host.refer.assert_not_called()

    def test_uncertain_write_is_not_retried(self):
        self.host.open_review.side_effect = RuntimeError("unknown outcome")
        with self.assertRaisesRegex(RuntimeError, "unknown outcome"):
            self.ensure()
        self.host.open_review.assert_called_once()
        self.host.refer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
