import unittest
from unittest.mock import Mock

from spec_kit_git_flow.github.issues import GitHubHost

REPO = "demo/tools"
MAIN = "release/current"
REF = "task/015-T001"
TIP = "a" * 40


def pull(**changes):
    return {
        "number": 31,
        "state": "open",
        "draft": False,
        "head": {"ref": REF, "sha": TIP, "repo": {"full_name": REPO}},
        "base": {"ref": MAIN, "repo": {"full_name": REPO}},
        **changes,
    }


class GitHubReview(unittest.TestCase):
    def setUp(self):
        self.client = Mock(owner="demo", repo=REPO)
        self.host = GitHubHost(self.client, MAIN)

    def test_open_confirms_a_non_draft_at_the_pushed_tip(self):
        self.client.rest.return_value = pull(body="Refs #5")
        result = self.host.open_review(REF, "Find", "Refs #5", TIP)
        self.client.rest.assert_called_once_with(
            "POST",
            "/pulls",
            {
                "head": REF,
                "base": MAIN,
                "title": "Find",
                "body": "Refs #5",
                "draft": False,
            },
        )
        self.assertEqual(result, {"number": 31, "state": "open", "draft": False})

    def test_unconfirmed_creation_is_redacted_and_never_retried(self):
        head, base = pull()["head"], pull()["base"]
        foreign = {"full_name": "foreign/private"}
        for reply in (
            None,
            {},
            pull(number=True),
            pull(number=0),
            pull(number="31"),
            pull(state="closed"),
            pull(merged_at="2026-12-26"),
            pull(merged=True),
            pull(draft=True),
            pull(draft=None),
            pull(head="private"),
            pull(head=dict(head, sha="b" * 40)),
            pull(head=dict(head, ref=REF + "0")),
            pull(head=dict(head, repo=foreign)),
            pull(base=dict(base, ref="main")),
            pull(base=dict(base, repo=foreign)),
            pull(base={"ref": MAIN}),
        ):
            with self.subTest(reply=reply):
                self.client.reset_mock()
                self.client.rest.return_value = reply
                with self.assertRaises(RuntimeError) as error:
                    self.host.open_review(REF, "Find", "Refs #5", TIP)
                self.assertNotIn("private", str(error.exception))
                self.client.rest.assert_called_once()

    def test_transport_error_is_not_retried(self):
        self.client.rest.side_effect = RuntimeError("GitHub API timed out")
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.host.open_review(REF, "Find", "Refs #5", TIP)
        self.client.rest.assert_called_once()

    def test_existing_draft_is_open_only_for_the_exact_repository_and_refs(self):
        foreign = {"full_name": "fork/tools"}
        self.client.pages.return_value = [
            pull(draft=True),
            pull(head={"ref": REF, "repo": foreign}),
            pull(base={"ref": MAIN, "repo": foreign}),
            pull(head=dict(pull()["head"], ref=REF + "0")),
            pull(base=dict(pull()["base"], ref="main")),
        ]
        self.assertEqual(
            self.host.reviews(REF), [{"number": 31, "state": "open", "draft": True}]
        )
        self.client.pages.assert_called_once_with(
            "/pulls?state=all&base=release%2Fcurrent&head=demo:task%2F015-T001&per_page=100"
        )
        self.client.rest.assert_not_called()

    def test_repository_names_ignore_case_but_refs_are_exact(self):
        canonical = {"full_name": "Demo/Tools"}
        head = dict(pull()["head"], repo=canonical)
        base = dict(pull()["base"], repo=canonical)
        pr = pull(head=head, base=base)
        self.client.pages.return_value = [
            pr,
            pull(head=dict(head, ref=REF.upper())),
            pull(base=dict(base, ref=MAIN.upper())),
            pull(head=dict(head, repo={"full_name": 123})),
        ]
        expected = {"number": 31, "state": "open", "draft": False}
        self.assertEqual(self.host.reviews(REF), [expected])
        self.client.rest.return_value = pr
        self.assertEqual(self.host.open_review(REF, "Find", "Refs #5", TIP), expected)

    def test_only_open_candidates_retain_the_tip_and_body(self):
        self.client.pages.return_value = [
            pull(body="Refs #5"),
            pull(number=32, draft=True, body=None),
            pull(number=33, state="closed", body="Old review"),
        ]
        active = {"number": 31, "state": "open", "draft": False}
        draft = {"number": 32, "state": "open", "draft": True}
        closed = {"number": 33, "state": "closed", "draft": False}
        self.assertEqual(
            self.host.review_candidates(REF),
            [
                dict(active, tip=TIP, body="Refs #5"),
                dict(draft, tip=TIP, body=None),
                closed,
            ],
        )
        self.client.pages.assert_called_once()
        self.assertEqual(
            self.host.reviews(REF), [dict(active, body="Refs #5"), draft, closed]
        )
        self.client.rest.assert_not_called()

    def test_sync_skips_empty_or_non_text_bodies(self):
        for body in ("", None, 42):
            with self.subTest(body=body):
                self.client.pages.return_value = [pull(body=body)]
                self.assertNotIn("body", self.host.reviews(REF)[0])

    def test_unrecognized_listing_state_does_not_mean_no_open_pull(self):
        for item in (pull(state="unknown"), pull(merged=True), pull(draft=None)):
            with self.subTest(item=item), self.assertRaises(RuntimeError):
                self.client.pages.return_value = [item]
                self.host.reviews(REF)
