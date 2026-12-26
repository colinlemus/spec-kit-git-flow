import json
import os
import subprocess
import unittest
from unittest.mock import call, patch

from spec_kit_git_flow.github.client import Client, NotFound


def http_failure(status, stdout="secret-token", message="secret-token"):
    return subprocess.CompletedProcess([], 1, stdout, f"gh: {message} (HTTP {status})")


SECONDARY = "You have exceeded a secondary rate limit https://x/secret-token"


class ClientTests(unittest.TestCase):
    def setUp(self):
        run = patch("spec_kit_git_flow.github.client.subprocess.run")
        self.run = run.start()
        self.addCleanup(run.stop)
        self.run.return_value = subprocess.CompletedProcess([], 0, '{"number":1}', "")
        self.client = Client("my-org/.github", "secret-token")

    def test_repository_and_path_validation_before_any_request(self):
        for repo in ("", "-org/repo", "owner/..", "a/b/c", "a/b?x=1", "a/b\n"):
            with self.subTest(repo=repo), self.assertRaises(ValueError):
                Client(repo)
        with self.assertRaises(ValueError):
            Client("org/project", "")
        for path in (
            "https://api.github.com",
            "//host",
            "/../a",
            "/%2e%2e/a",
            "/{owner}",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.client.rest("GET", path)
        self.run.assert_not_called()

    def test_repository_root_can_use_local_auth(self):
        with patch.dict(os.environ, {}, clear=True):
            Client("a/b").rest("GET", "")
        self.assertIn("repos/a/b", self.run.call_args.args[0])
        self.assertNotIn("GH_TOKEN", self.run.call_args.kwargs["env"])

    def test_scoped_post_uses_environment_and_stdin(self):
        self.assertEqual((self.client.owner, self.client.name), ("my-org", ".github"))
        data = {"body": "untrusted content\n$(echo unsafe)"}
        self.assertEqual(self.client.rest("POST", "/issues", data), {"number": 1})
        args = self.run.call_args.args[0]
        kwargs = self.run.call_args.kwargs
        self.assertEqual(args[:2], ["gh", "api"])
        self.assertIn("repos/my-org/.github/issues", args)
        self.assertEqual(args[args.index("--hostname") + 1], "github.com")
        self.assertEqual(args[args.index("--method") + 1], "POST")
        self.assertEqual(args[args.index("--input") + 1], "-")
        self.assertFalse(kwargs.get("shell"))
        self.assertNotIn("secret-token", str(args))
        self.assertNotIn("untrusted content", str(args))
        self.assertEqual(kwargs["env"]["GH_TOKEN"], "secret-token")
        self.assertEqual(json.loads(kwargs["input"]), data)
        self.assertGreater(kwargs["timeout"], 0)

    def test_empty_delete_response_but_not_empty_posts(self):
        self.run.return_value.stdout = ""
        self.assertIsNone(self.client.rest("DELETE", "/labels/old"))
        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            self.client.rest(
                "POST", "/actions/workflows/speckit.yml/dispatches", {"ref": "main"}
            )

    def test_login_reads_the_signed_in_user(self):
        self.run.return_value.stdout = '{"login": "demo"}'
        self.assertEqual(self.client.login(), "demo")
        args = self.run.call_args.args[0]
        self.assertEqual(args[args.index("--method") + 1 :], ["GET", "user"])
        for stdout in ("{}", '{"login": ""}', "[]"):
            self.run.return_value.stdout = stdout
            with self.subTest(stdout=stdout), self.assertRaises(RuntimeError):
                self.client.login()

    def test_same_repository_follows_renames_once_per_name(self):
        found = {
            "repos/my-org/.github": '{"id": 7, "name": ".github"}',
            "repos/my-org/old": '{"id": 7, "name": ".github"}',
            "repos/my-org/other": '{"id": 8, "name": "other"}',
        }

        def respond(args, **kwargs):
            if args[-1] in found:
                return subprocess.CompletedProcess([], 0, found[args[-1]], "")
            return http_failure(404)

        self.run.side_effect = respond
        for _ in range(2):
            self.assertTrue(self.client.same_repository("old"))
            self.assertTrue(self.client.same_repository("OLD"))
            self.assertFalse(self.client.same_repository("other"))
            self.assertFalse(self.client.same_repository("gone"))
            self.assertTrue(self.client.same_repository(".GitHub"))
        self.assertEqual(
            [c.args[0][-1] for c in self.run.call_args_list],
            [
                "repos/my-org/old",
                "repos/my-org/.github",
                "repos/my-org/other",
                "repos/my-org/gone",
            ],
        )
        for args in (c.args[0] for c in self.run.call_args_list):
            self.assertEqual(args[args.index("--method") + 1], "GET")
            self.assertNotIn("--input", args)

    def test_same_repository_never_queries_invalid_names(self):
        for name in (None, "", ".", "..", "a/b", "a?b", "a\n", "x" * 101, "../x"):
            with self.subTest(name=name):
                self.assertFalse(self.client.same_repository(name))
        self.run.assert_not_called()

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_same_repository_only_treats_missing_names_as_foreign(self, sleep):
        for failure in (http_failure(403), http_failure(401)):
            self.run.reset_mock(side_effect=True)
            self.run.return_value = failure
            with self.assertRaisesRegex(RuntimeError, "HTTP 40") as error:
                Client("a/b", "secret-token").same_repository("old")
            self.assertNotIn("secret-token", str(error.exception))
            self.run.assert_called_once()
        self.run.return_value = http_failure(503)
        with self.assertRaisesRegex(RuntimeError, "503"):
            Client("a/b").same_repository("old")
        self.run.reset_mock(return_value=True)
        self.run.side_effect = [
            subprocess.CompletedProcess([], 0, '{"id": 7}', ""),
            http_failure(404),
        ]
        with self.assertRaisesRegex(RuntimeError, "404"):
            Client("a/b").same_repository("old")
        for stdout in ('{"id": "7"}', '{"id": true}', "[]"):
            self.run.side_effect = None
            self.run.return_value = subprocess.CompletedProcess([], 0, stdout, "")
            with self.subTest(stdout=stdout), self.assertRaises(RuntimeError):
                Client("a/b").same_repository("old")

    def test_pages_preserve_query_and_flatten_objects(self):
        self.run.return_value.stdout = '[[{"id":1}],[],[{"id":2}]]'
        path = "/pulls?state=all&head=owner:task%2F001-T001"
        self.assertEqual(list(self.client.pages(path)), [{"id": 1}, {"id": 2}])
        args = self.run.call_args.args[0]
        self.assertIn("repos/my-org/.github" + path, args)
        self.assertIn("--paginate", args)
        self.assertIn("--slurp", args)

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_issue_history_projects_all_pages_after_retry(self, sleep):
        issue = {
            "id": 9007199254740993,
            "number": 42,
            "node_id": "I42",
            "state": "closed",
            "title": "[001 T001] naïve",
            "body": "notes\r\n猫\u2028more\u0085text",
            "labels": [{"name": "priority"}],
            "user": {"login": "my-org"},
        }
        other = dict(issue, number=43, state="open", labels=[])
        pages = ([issue], [], [other])
        output = "".join(json.dumps(page, ensure_ascii=False) + "\n" for page in pages)
        self.run.side_effect = [
            http_failure(503, '[{"id":1}]\n'),
            subprocess.CompletedProcess([], 0, output, ""),
        ]
        self.assertEqual(list(self.client.issue_history()), [issue, other])
        sleep.assert_called_once_with(1)
        args = self.run.call_args.args[0]
        self.assertIn(
            "repos/my-org/.github/issues?state=all&sort=created&direction=asc&per_page=100",
            args,
        )
        self.assertIn("--paginate", args)
        self.assertNotIn("--slurp", args)
        query = args[args.index("--jq") + 1]
        self.assertIn('has("pull_request") | not', query)
        for field in issue:
            self.assertRegex(query, rf"\b{field}\b")
        self.assertIn(".user.login", query)
        self.assertIn(".user.type", query)
        self.assertIn("@json", query)
        self.assertNotIn("my-org", query)

    def test_issue_history_distinguishes_empty_page_from_invalid_output(self):
        self.run.return_value.stdout = "[]\n"
        self.assertEqual(list(self.client.issue_history()), [])
        for output in ("", "\n", "[]\n\n", "[]\n{}", "[]\n[null]", "[]\n[secret-token"):
            self.run.return_value.stdout = output
            with self.subTest(output=output), self.assertRaises(RuntimeError) as error:
                list(self.client.issue_history())
            self.assertNotIn("secret-token", str(error.exception))

    def test_incomplete_or_invalid_pages_fail_closed(self):
        for response in ("", "not-json", "{}", "[{}]", "[[{}],[1]]"):
            self.run.return_value.stdout = response
            with self.subTest(response=response), self.assertRaises(RuntimeError):
                list(self.client.pages("/issues"))

    @patch("spec_kit_git_flow.github.client.time.sleep")
    @patch("spec_kit_git_flow.github.client.time.monotonic", return_value=30)
    def test_mutation_pacing_shared_with_rest_but_not_reads(self, monotonic, sleep):
        self.client.rest("PATCH", "/issues/1", {"state": "closed"})
        self.run.return_value.stdout = '{"data":{"viewer":{"id":"A"}}}'
        query = "query($id:ID!) { viewer { id } }"
        self.assertEqual(self.client.graphql(query, id="A"), {"viewer": {"id": "A"}})
        self.assertEqual(
            json.loads(self.run.call_args.kwargs["input"]),
            {"query": query, "variables": {"id": "A"}},
        )
        self.assertIn("graphql", self.run.call_args.args[0])
        sleep.assert_not_called()
        monotonic.return_value = 30.25
        self.client.graphql("  mutation Add { addProjectV2ItemById { item { id } } }")
        sleep.assert_called_once_with(0.75)

    def test_graphql_rejects_partial_data_and_missing_results(self):
        for response in (
            '{"data":{},"errors":[{"message":"secret-token"}]}',
            '{"data":null}',
            "{}",
        ):
            self.run.return_value.stdout = response
            with (
                self.subTest(response=response),
                self.assertRaises(RuntimeError) as error,
            ):
                self.client.graphql("{ viewer { id } }")
            self.assertNotIn("secret-token", str(error.exception))

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_read_recovers_on_third_attempt(self, sleep):
        self.run.side_effect = [
            subprocess.TimeoutExpired("secret-token", 10),
            http_failure(502),
            self.run.return_value,
        ]
        self.assertEqual(self.client.rest("GET", "/issues/1"), {"number": 1})
        self.assertEqual(self.run.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_transient_reads_stop_after_three_attempts_and_redact(self, sleep):
        for failure, expected in [
            (subprocess.TimeoutExpired("secret-token", 10), "timed out"),
            *((http_failure(code), str(code)) for code in (500, 502, 503, 504)),
        ]:
            with self.subTest(expected=expected):
                self.run.reset_mock()
                sleep.reset_mock()
                self.run.side_effect = [failure] * 3
                with self.assertRaisesRegex(RuntimeError, expected) as error:
                    self.client.rest("GET", "/issues/1")
                self.assertNotIn("secret-token", str(error.exception))
                self.assertEqual(self.run.call_count, 3)
                self.assertEqual(sleep.call_args_list, [call(1), call(2)])

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_retry_discards_partial_pages(self, sleep):
        self.run.side_effect = [
            http_failure(503, '[[{"id":1}]]'),
            subprocess.CompletedProcess([], 0, '[[{"id":2}],[{"id":3}]]', ""),
        ]
        self.assertEqual(list(self.client.pages("/issues")), [{"id": 2}, {"id": 3}])
        sleep.assert_called_once_with(1)

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_graphql_query_retries_despite_post_method(self, sleep):
        self.run.side_effect = [
            http_failure(504),
            subprocess.CompletedProcess([], 0, '{"data":{"viewer":{"id":"A"}}}', ""),
        ]
        self.assertEqual(
            self.client.graphql("query { viewer { id } }"), {"viewer": {"id": "A"}}
        )
        sleep.assert_called_once_with(1)

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_permanent_read_failures_do_not_retry(self, sleep):
        self.run.side_effect = [
            http_failure(403),
            FileNotFoundError("secret-token"),
            subprocess.CompletedProcess([], 0, "secret-token", ""),
        ]
        for expected in ("403", "gh", "invalid JSON"):
            with self.assertRaisesRegex(RuntimeError, expected) as error:
                self.client.rest("GET", "/issues/1")
            self.assertNotIn("secret-token", str(error.exception))
        self.assertEqual(self.run.call_count, 3)
        sleep.assert_not_called()

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_unavailable_service_does_not_retry_writes(self, sleep):
        self.run.return_value = http_failure(503)
        for write in (
            lambda client: client.rest("POST", "/issues", {}),
            lambda client: client.graphql(
                "mutation Add { addProjectV2ItemById { id } }"
            ),
        ):
            self.run.reset_mock()
            with self.assertRaisesRegex(RuntimeError, "503") as error:
                write(Client("a/b", "secret-token"))
            self.assertNotIn("secret-token", str(error.exception))
            self.run.assert_called_once()
            sleep.assert_not_called()

    def test_failures_do_not_retry_or_disclose_secrets(self):
        self.run.side_effect = [
            FileNotFoundError("secret-token"),
            subprocess.TimeoutExpired("secret-token", 10),
            subprocess.CompletedProcess(
                [], 1, "secret-token", "gh: secret-token (HTTP 403)"
            ),
        ]
        for expected in ("gh", "timed out", "403"):
            with self.assertRaisesRegex(RuntimeError, expected) as error:
                Client("a/b", "secret-token").rest("POST", "/issues", {})
            self.assertNotIn("secret-token", str(error.exception))
        self.assertEqual(self.run.call_count, 3)

    @patch("builtins.print")
    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_rate_limited_reads_back_off_then_succeed(self, sleep, output):
        self.run.side_effect = [
            http_failure(403, message=SECONDARY),
            http_failure(429),
            self.run.return_value,
        ]
        self.assertEqual(self.client.rest("GET", "/issues/1"), {"number": 1})
        self.assertEqual(self.run.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(60), call(120)])
        printed = str(output.call_args_list)
        self.assertIn("rate limited", printed)
        self.assertNotIn("secret-token", printed)

    @patch("builtins.print")
    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_rate_limited_reads_give_up_and_say_so(self, sleep, output):
        for failure in (
            http_failure(429),
            http_failure(403, message=SECONDARY),
            subprocess.CompletedProcess([], 1, "", "GraphQL: API rate limit exceeded"),
        ):
            with self.subTest(stderr=failure.stderr):
                self.run.reset_mock()
                sleep.reset_mock()
                self.run.side_effect = [failure] * 3
                with self.assertRaisesRegex(
                    RuntimeError, "rate limited; try again later"
                ) as error:
                    self.client.graphql("query { viewer { id } }")
                self.assertNotIn("secret-token", str(error.exception))
                self.assertNotIn("authentication", str(error.exception))
                self.assertEqual(self.run.call_count, 3)
                self.assertEqual(sleep.call_args_list, [call(60), call(120)])

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_rate_limited_writes_are_not_retried(self, sleep):
        for failure in (http_failure(429), http_failure(403, message=SECONDARY)):
            self.run.reset_mock()
            self.run.return_value = failure
            with self.assertRaisesRegex(
                RuntimeError, "rate limited; try again later"
            ) as error:
                Client("a/b", "secret-token").rest("POST", "/issues", {})
            self.assertNotIn("secret-token", str(error.exception))
            self.run.assert_called_once()
        sleep.assert_not_called()

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_not_found_says_so_without_retrying(self, sleep):
        self.run.return_value = http_failure(404)
        with self.assertRaisesRegex(NotFound, "HTTP 404.*not found") as error:
            self.client.rest("GET", "/issues/999")
        self.assertNotIn("authentication", str(error.exception))
        self.assertNotIn("secret-token", str(error.exception))
        self.assertNotIn("999", str(error.exception))
        self.run.assert_called_once()
        sleep.assert_not_called()

    @patch("spec_kit_git_flow.github.client.time.sleep")
    def test_forbidden_without_rate_limit_is_a_permission_error(self, sleep):
        self.run.return_value = http_failure(403, message="Resource not accessible")
        with self.assertRaisesRegex(RuntimeError, "authentication and permissions"):
            self.client.rest("GET", "/issues/1")
        self.run.assert_called_once()
        sleep.assert_not_called()
