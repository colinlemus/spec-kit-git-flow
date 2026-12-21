import json
import subprocess
import unittest
from unittest.mock import patch

from spec_kit_git_flow.gitlab import Client, NotFound, RateLimited
from spec_kit_git_flow.gitlab.client import ApiError

HOST = "gitlab.example.com"
PATH = "group/sub/proj"
SECRET = "glpat-secret https://gitlab.example.com/group/sub/proj"
PROJECT = "projects/group%2Fsub%2Fproj"


def ok(value=None, raw=None):
    stdout = raw if raw is not None else json.dumps(value)
    return subprocess.CompletedProcess([], 0, stdout, SECRET)


def http(status):
    body = json.dumps({"message": SECRET})
    return subprocess.CompletedProcess([], 1, body, f"glab: {SECRET} (HTTP {status})")


class Glab:
    """A fake glab that answers by HTTP method and endpoint and records calls."""

    def __init__(self, replies=None, level=40):
        self.replies = {
            ("GET", PROJECT): ok({"id": 7, "path_with_namespace": PATH}),
            ("GET", "user"): ok({"id": 3, "username": "demo"}),
            ("GET", "projects/7/members/all/3"): ok({"access_level": level}),
        }
        self.replies.update(replies or {})
        self.calls = []

    def __call__(self, args, **kwargs):
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        self.calls.append((args, kwargs))
        reply = self.replies[(method, args[-1])]
        if isinstance(reply, list):
            reply = reply.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def endpoints(self):
        return [args[-1] for args, _ in self.calls]


class Base(unittest.TestCase):
    def setUp(self):
        self.glab = Glab()
        self.run = self.enterContext(
            patch(
                "spec_kit_git_flow.gitlab.client.subprocess.run", side_effect=self.glab
            )
        )
        self.sleeps = []
        self.client = Client(HOST, PATH, sleep=self.sleeps.append)

    def reply(self, method, endpoint, *replies):
        self.glab.replies[(method, endpoint)] = list(replies)


class ConstructionTests(Base):
    def test_host_and_path_are_kept(self):
        self.assertEqual((self.client.host, self.client.path), (HOST, PATH))

    def test_invalid_host_or_path_is_refused_before_any_request(self):
        for host, path in (
            ("", PATH),
            ("-gitlab.com", PATH),
            ("gitlab..com", PATH),
            ("gitlab.com:8443", PATH),
            ("user@gitlab.com", PATH),
            ("gitlab.com/x", PATH),
            (None, PATH),
            (HOST, "proj"),
            (HOST, "group/../proj"),
            (HOST, "group/./proj"),
            (HOST, "group//proj"),
            (HOST, "/group/proj"),
            (HOST, "group/proj?x=1"),
            (HOST, "group/pr oj"),
            (HOST, "group/proj\n"),
            (HOST, "group/:id"),
            (HOST, None),
        ):
            with self.subTest(host=host, path=path), self.assertRaises(ValueError):
                Client(host, path)
        self.run.assert_not_called()

    def test_project_url_parts_are_accepted(self):
        from spec_kit_git_flow.gitlab import project

        host, path = project("git@gitlab.com:group/sub/proj.git")
        self.assertEqual(
            (Client(host, path).host, Client(host, path).path), (host, path)
        )


class EndpointTests(Base):
    def test_project_relative_endpoints_use_the_project_id(self):
        self.reply("GET", "projects/7/issues/5", ok({"iid": 5}))
        self.assertEqual(self.client.get("issues/5"), {"iid": 5})
        self.assertEqual(self.glab.endpoints(), [PROJECT, "projects/7/issues/5"])

    def test_argv_is_exact_with_no_shell_and_stdin_closed(self):
        self.reply("GET", "projects/7/boards", ok([]))
        self.client.get("boards")
        args, kwargs = self.glab.calls[-1]
        self.assertEqual(args, ["glab", "api", "--hostname", HOST, "projects/7/boards"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("input", kwargs)
        self.assertFalse(kwargs.get("shell", False))
        self.assertTrue(kwargs["capture_output"])
        self.assertFalse(kwargs["check"])
        self.assertGreater(kwargs["timeout"], 0)

    def test_project_lookup_encodes_the_path(self):
        self.client.project()
        args, _ = self.glab.calls[0]
        self.assertEqual(args, ["glab", "api", "--hostname", HOST, PROJECT])

    def test_injection_attempts_are_refused_before_any_request(self):
        for endpoint in (
            "",
            "/boards",
            "boards/",
            "../../user",
            "boards/../../user",
            "boards/./x",
            "boards?per_page=100",
            "boards#x",
            "boards x",
            "boards\n--paginate",
            "boards\r",
            "boards\x00",
            "-X",
            "--hostname",
            ":id/boards",
            "projects/:fullpath",
            "labels/a%2Fb",
            "labels/%2e%2e",
            "https://evil.example/api",
            "boards;rm",
            "boards$(id)",
            "b\u202eoards",
            "x" * 300,
            None,
            7,
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                self.client.get(endpoint)
        self.run.assert_not_called()

    def test_params_are_url_encoded_into_the_query(self):
        endpoint = (
            "projects/7/labels?search=workflow%3A%3A%20a%26b%3D%2F..%23x"
            "&per_page=100&with_counts=true&iids%5B%5D=1&iids%5B%5D=2"
        )
        self.reply("GET", endpoint, ok([]))
        self.client.get(
            "labels",
            {
                "search": "workflow:: a&b=/..#x",
                "per_page": 100,
                "with_counts": True,
                "iids[]": [1, 2],
            },
        )
        self.assertEqual(self.glab.endpoints()[-1], endpoint)

    def test_invalid_params_are_refused(self):
        for params in (
            {"a b": 1},
            {"": 1},
            {"x&y": 1},
            {"x": None},
            {"x": {"y": 1}},
            {"x": 1.5},
            {1: "x"},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.client.get("labels", params)
        with self.assertRaises(TypeError):
            self.client.get("labels", ["x"])
        self.run.assert_not_called()


class ResponseTests(Base):
    def test_bad_json_is_a_runtime_error_without_output(self):
        for raw in ("", "not json", "{", "[] []"):
            self.reply("GET", "projects/7/boards", ok(raw=raw))
            with self.subTest(raw=raw), self.assertRaises(RuntimeError) as caught:
                self.client.get("boards")
            self.assertIn("invalid JSON", str(caught.exception))

    def test_not_found_is_mapped_and_redacted(self):
        self.reply("GET", "projects/7/issues/9", http(404))
        with self.assertRaises(NotFound) as caught:
            self.client.get("issues/9")
        self.assertIsInstance(caught.exception, RuntimeError)
        self.assertEqual(caught.exception.status, 404)
        self.assert_redacted(caught.exception)

    def test_auth_failures_name_glab_auth_status(self):
        for status in (401, 403):
            self.reply("GET", "projects/7/boards", http(status))
            with self.subTest(status=status), self.assertRaises(RuntimeError) as caught:
                self.client.get("boards")
            self.assertNotIsInstance(caught.exception, (NotFound, RateLimited))
            self.assertIn(
                "check glab auth status and permissions", str(caught.exception)
            )
            self.assertEqual(caught.exception.status, status)
            self.assert_redacted(caught.exception)

    def test_other_client_errors_carry_their_status(self):
        self.reply("POST", "projects/7/issues/1/links", http(422))
        with self.assertRaises(ApiError) as caught:
            self.client.post("issues/1/links", {"link_type": "is_blocked_by"})
        self.assertEqual(caught.exception.status, 422)
        self.assert_redacted(caught.exception)

    def test_status_is_the_one_glab_reports_last(self):
        failure = subprocess.CompletedProcess(
            [], 1, "", "glab: title (HTTP 404) is taken (HTTP 409)"
        )
        self.reply("POST", "projects/7/issues", failure)
        with self.assertRaises(ApiError) as caught:
            self.client.post("issues", {"title": "(HTTP 404)"})
        self.assertNotIsInstance(caught.exception, NotFound)
        self.assertEqual(caught.exception.status, 409)

    def test_failure_without_http_status_is_redacted(self):
        self.reply(
            "GET",
            "projects/7/boards",
            subprocess.CompletedProcess([], 1, SECRET, f"error: {SECRET}"),
        )
        with self.assertRaises(RuntimeError) as caught:
            self.client.get("boards")
        self.assertIsNone(caught.exception.status)
        self.assert_redacted(caught.exception)

    def test_timeout_is_a_runtime_error(self):
        self.reply(
            "GET", "projects/7/boards", subprocess.TimeoutExpired(["glab", SECRET], 1)
        )
        with self.assertRaisesRegex(RuntimeError, "timed out") as caught:
            self.client.get("boards")
        self.assert_redacted(caught.exception)
        self.assertEqual(self.glab.endpoints().count("projects/7/boards"), 1)

    def test_missing_glab_is_a_runtime_error(self):
        self.run.side_effect = FileNotFoundError(2, "No such file", "glab")
        with self.assertRaisesRegex(RuntimeError, "glab"):
            self.client.project()

    def test_empty_delete_response_is_none(self):
        self.reply("DELETE", "projects/7/labels/4", ok(raw=""))
        self.assertIsNone(self.client.delete("labels/4"))

    def assert_redacted(self, error):
        message = str(error)
        for secret in ("glpat", "https://", HOST, PATH, "projects/"):
            self.assertNotIn(secret, message)


class RetryTests(Base):
    def test_reads_retry_rate_limits_with_bounded_backoff(self):
        self.reply("GET", "projects/7/boards", http(429), http(429), ok([{"id": 1}]))
        with patch("builtins.print") as printed:
            self.assertEqual(self.client.get("boards"), [{"id": 1}])
        self.assertEqual(self.sleeps, [60, 120])
        self.assertEqual(printed.call_count, 2)
        self.assertNotIn(HOST, str(printed.call_args_list))

    def test_reads_give_up_after_bounded_rate_limits(self):
        self.reply("GET", "projects/7/boards", http(429), http(429), http(429))
        with patch("builtins.print"), self.assertRaises(RateLimited) as caught:
            self.client.get("boards")
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(self.sleeps, [60, 120])
        self.assertEqual(self.glab.endpoints().count("projects/7/boards"), 3)

    def test_reads_retry_server_errors(self):
        self.reply("GET", "projects/7/boards", http(502), http(503), ok([]))
        self.assertEqual(self.client.get("boards"), [])
        self.assertEqual(self.sleeps, [1, 2])
        self.reply("GET", "projects/7/boards", http(500), http(500), http(500))
        with self.assertRaisesRegex(RuntimeError, "after 3 attempts"):
            self.client.get("boards")

    def test_paginated_reads_retry_too(self):
        self.reply("GET", "projects/7/labels", http(429), ok(raw="[]"))
        with patch("builtins.print"):
            self.assertEqual(list(self.client.pages("labels")), [])
        self.assertEqual(self.sleeps, [60])

    def test_writes_are_never_retried(self):
        for method, call in (
            ("POST", lambda: self.client.post("issues", {"title": "x"})),
            ("PUT", lambda: self.client.put("issues", {"title": "x"})),
            ("DELETE", lambda: self.client.delete("issues")),
        ):
            for failure in (
                http(429),
                http(500),
                http(502),
                subprocess.TimeoutExpired(["glab"], 1),
            ):
                self.glab.calls.clear()
                self.reply(method, "projects/7/issues", failure, ok({}))
                with self.subTest(method=method, failure=failure):
                    with self.assertRaises(RuntimeError) as caught:
                        call()
                    self.assertEqual(
                        self.glab.endpoints().count("projects/7/issues"), 1
                    )
                    self.assertRegex(
                        str(caught.exception), "verify remote state|try again later"
                    )
        self.assertEqual(self.sleeps, [])

    def test_rate_limited_write_is_rate_limited(self):
        self.reply("POST", "projects/7/issues", http(429))
        with self.assertRaises(RateLimited):
            self.client.post("issues", {"title": "x"})


class PaginationTests(Base):
    def test_pages_concatenate_glab_page_arrays(self):
        raw = '[{"id":1},{"id":2}][{"id":3}]\n[]\n[{"id":4}]\n'
        self.reply("GET", "projects/7/labels?per_page=100", ok(raw=raw))
        rows = self.client.pages("labels", {"per_page": 100})
        self.assertEqual([r["id"] for r in rows], [1, 2, 3, 4])
        args, kwargs = self.glab.calls[-1]
        self.assertEqual(
            args,
            [
                "glab",
                "api",
                "--hostname",
                HOST,
                "--paginate",
                "projects/7/labels?per_page=100",
            ],
        )
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_pages_require_lists_of_objects(self):
        for raw in ("", "{}", "[1]", '[{"id":1}]{"id":2}', '[{"id":1}][', "[[]]"):
            self.reply("GET", "projects/7/labels", ok(raw=raw))
            with self.subTest(raw=raw), self.assertRaises(RuntimeError):
                list(self.client.pages("labels"))

    def test_pages_validate_the_endpoint(self):
        with self.assertRaises(ValueError):
            list(self.client.pages("../labels"))
        self.run.assert_not_called()


class WriteTests(Base):
    def test_json_body_goes_through_stdin_never_argv(self):
        data = {"title": "x $(id) `id` ; --paginate", "labels": "speckit,a b"}
        self.reply("POST", "projects/7/issues", ok({"iid": 1}))
        self.assertEqual(self.client.post("issues", data), {"iid": 1})
        args, kwargs = self.glab.calls[-1]
        self.assertEqual(
            args,
            [
                "glab",
                "api",
                "--hostname",
                HOST,
                "-X",
                "POST",
                "-H",
                "Content-Type: application/json",
                "--input",
                "-",
                "projects/7/issues",
            ],
        )
        self.assertEqual(json.loads(kwargs["input"]), data)
        self.assertNotIn("stdin", kwargs)
        self.assertFalse(kwargs.get("shell", False))
        self.assertNotIn("$(id)", str(args))

    def test_put_and_delete(self):
        self.reply("PUT", "projects/7/issues/1", ok({"iid": 1}))
        self.assertEqual(
            self.client.put("issues/1", {"state_event": "close"}), {"iid": 1}
        )
        self.assertEqual(self.glab.calls[-1][0][5], "PUT")
        self.reply("DELETE", "projects/7/labels/4", ok(raw=""))
        self.client.delete("labels/4")
        args, kwargs = self.glab.calls[-1]
        self.assertEqual(
            args,
            ["glab", "api", "--hostname", HOST, "-X", "DELETE", "projects/7/labels/4"],
        )
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_write_bodies_must_be_json_objects(self):
        for data in (None, [], "x", {"x": float("nan")}, {"x": object()}):
            with self.subTest(data=data), self.assertRaises((TypeError, ValueError)):
                self.client.post("issues", data)
        self.assertNotIn(("POST", "projects/7/issues"), self.methods())

    def test_writes_check_maintainer_access_first_and_once(self):
        self.reply("POST", "projects/7/issues", ok({}), ok({}))
        self.client.post("issues", {"title": "a"})
        self.client.post("issues", {"title": "b"})
        self.assertEqual(
            self.glab.endpoints(),
            [
                PROJECT,
                "user",
                "projects/7/members/all/3",
                "projects/7/issues",
                "projects/7/issues",
            ],
        )

    def test_writes_are_refused_below_maintainer(self):
        self.glab.replies[("GET", "projects/7/members/all/3")] = ok(
            {"access_level": 30}
        )
        for call in (
            lambda: self.client.post("issues", {}),
            lambda: self.client.put("issues/1", {}),
            lambda: self.client.delete("issues/1"),
        ):
            with self.assertRaisesRegex(RuntimeError, "demo"):
                call()
        self.assertEqual([m for m, _ in self.methods() if m != "GET"], [])

    def methods(self):
        return [
            (args[args.index("-X") + 1] if "-X" in args else "GET", args[-1])
            for args, _ in self.glab.calls
        ]


class IdentityTests(Base):
    def test_project_is_cached_and_needs_an_int_id(self):
        self.assertEqual(self.client.project()["id"], 7)
        self.assertEqual(self.client.project_id, 7)
        self.client.project()
        self.assertEqual(self.glab.endpoints(), [PROJECT])
        for value in ({}, {"id": "7"}, {"id": True}, [], {"id": None}):
            client = Client(HOST, PATH)
            self.glab.replies[("GET", PROJECT)] = ok(value)
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                client.project()

    def test_missing_project_is_not_found(self):
        self.glab.replies[("GET", PROJECT)] = http(404)
        with self.assertRaises(NotFound):
            self.client.require_maintainer()

    def test_user_is_cached_and_validated(self):
        self.assertEqual(self.client.user(), {"id": 3, "username": "demo"})
        self.client.user()
        self.assertEqual(self.glab.endpoints(), ["user"])
        self.assertEqual(
            self.glab.calls[0][0], ["glab", "api", "--hostname", HOST, "user"]
        )
        for value in (
            {},
            {"id": 3},
            {"id": "3", "username": "demo"},
            {"id": 3, "username": ""},
            {"id": 3, "username": "de mo\n"},
            {"id": False, "username": "demo"},
        ):
            client = Client(HOST, PATH)
            self.glab.replies[("GET", "user")] = ok(value)
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                client.user()

    def test_access_level_reads_inherited_membership(self):
        for level in (10, 30, 40, 50):
            client = Client(HOST, PATH)
            self.glab.replies[("GET", "projects/7/members/all/3")] = ok(
                {"id": 3, "access_level": level}
            )
            with self.subTest(level=level):
                self.assertEqual(client.access_level(), level)

    def test_non_member_has_access_level_zero(self):
        self.glab.replies[("GET", "projects/7/members/all/3")] = http(404)
        self.assertEqual(self.client.access_level(), 0)

    def test_access_level_must_be_an_int(self):
        for value in ({}, {"access_level": "40"}, {"access_level": True}, []):
            client = Client(HOST, PATH)
            self.glab.replies[("GET", "projects/7/members/all/3")] = ok(value)
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                client.access_level()

    def test_require_maintainer(self):
        for level, allowed in ((50, True), (40, True), (30, False), (0, False)):
            client = Client(HOST, PATH)
            self.glab.replies[("GET", "projects/7/members/all/3")] = ok(
                {"access_level": level}
            )
            with self.subTest(level=level):
                if allowed:
                    self.assertIsNone(client.require_maintainer())
                    continue
                with self.assertRaises(RuntimeError) as caught:
                    client.require_maintainer()
                message = str(caught.exception)
                self.assertIn("demo", message)
                self.assertIn("Maintainer", message)
                for secret in ("https://", HOST, PATH, "projects/"):
                    self.assertNotIn(secret, message)

    def test_non_member_is_refused(self):
        self.glab.replies[("GET", "projects/7/members/all/3")] = http(404)
        with self.assertRaisesRegex(RuntimeError, "demo"):
            self.client.require_maintainer()


if __name__ == "__main__":
    unittest.main()
