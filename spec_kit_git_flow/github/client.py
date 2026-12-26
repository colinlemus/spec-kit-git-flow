"""Repository-scoped GitHub API access through the GitHub CLI."""

import json
import os
import re
import subprocess
import time
from collections.abc import Iterator

_ISSUE_PAGE = """
if type != "array" or any(.[]; type != "object") then error("invalid page")
else map(select(has("pull_request") | not)
    | {id, number, node_id, state, title, body, labels, user: {login: .user.login, type: .user.type}})
end | @json
"""
_NAME = r"(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}"
_SERVER_WAITS = (1, 2)
_RATE_WAITS = (60, 120)


class NotFound(RuntimeError):
    """GitHub answered 404 for the requested resource."""


def _failure(method, result):
    """Return a redacted failure and its retry kind, or raise when it is final."""
    status = re.search(r"\bHTTP ([0-9]{3})\b", result.stderr)
    code = status[1] if status else None
    reason = f"HTTP {code}" if code else f"gh exit {result.returncode}"
    failure = f"GitHub API {method} failed ({reason})"
    if code == "404":
        raise NotFound(f"{failure}: not found or not visible to the signed-in account")
    limited = re.search(r"rate limit", result.stderr, re.IGNORECASE)
    if code == "429" or (code in (None, "403") and limited):
        return f"{failure}: rate limited", "rate"
    if code in {"500", "502", "503", "504"}:
        return failure, "server"
    raise RuntimeError(f"{failure}; check authentication and permissions")


class Client:
    def __init__(self, repo: str, token: str | None = None):
        if not isinstance(repo, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}/" + _NAME, repo
        ):
            raise ValueError("Expected GitHub repository in owner/name format")
        if token is not None and (
            not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token)
        ):
            raise ValueError("Invalid GitHub token")
        self.repo = repo
        self.legacy_actions_issues = {}
        self.owner, self.name = repo.split("/")
        self._token = token
        self._next_write = 0.0
        self._id = None
        self._aliases = {}

    def _endpoint(self, path: str) -> str:
        if (
            not isinstance(path, str)
            or not re.fullmatch(
                r"(?:/[A-Za-z0-9_.-]+)*(?:\?[A-Za-z0-9_.,:=&+%~-]+)?", path
            )
            or any(part in {".", ".."} for part in path.partition("?")[0].split("/"))
        ):
            raise ValueError("Expected a repository-relative GitHub API path")
        return f"repos/{self.repo}{path}"

    def rest(self, method: str, path: str, data=None):
        if method not in ("GET", "POST", "PATCH", "PUT", "DELETE"):
            raise ValueError("Unsupported GitHub API method")
        return self._api(method, self._endpoint(path), data, write=method != "GET")

    def login(self) -> str:
        """Return the account the GitHub CLI is signed in as."""
        user = self._api("GET", "user")
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or not login:
            raise RuntimeError("GitHub did not return the signed-in user")
        return login

    def same_repository(self, name: str) -> bool:
        """Return whether this owner's repository name resolves to this repository."""
        if not isinstance(name, str) or not re.fullmatch(_NAME, name):
            return False
        key = name.lower()
        if key == self.name.lower():
            return True
        if key not in self._aliases:
            try:
                other = self._repository_id(key)
            except NotFound:
                other = None
            if other is not None and self._id is None:
                self._id = self._repository_id(self.name)
            self._aliases[key] = other is not None and other == self._id
        return self._aliases[key]

    def _repository_id(self, name: str) -> int:
        data = self._api("GET", f"repos/{self.owner}/{name}")
        found = data.get("id") if isinstance(data, dict) else None
        if type(found) is not int:
            raise RuntimeError("GitHub did not return a repository id")
        return found

    def pages(self, path: str) -> Iterator[dict]:
        return self._pages(path)

    def issue_history(self) -> Iterator[dict]:
        path = "/issues?state=all&sort=created&direction=asc&per_page=100"
        return self._pages(path, _ISSUE_PAGE)

    def _pages(self, path: str, jq: str | None = None) -> Iterator[dict]:
        pages = self._api("GET", self._endpoint(path), paginate=True, jq=jq)
        if not isinstance(pages, list) or not all(
            isinstance(page, list) and all(isinstance(row, dict) for row in page)
            for page in pages
        ):
            raise RuntimeError("Expected paginated GitHub lists of objects")
        for page in pages:
            yield from page

    def graphql(self, query: str, **variables) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Missing GitHub GraphQL query")
        body = {"query": query, "variables": variables}
        write = not re.match(r"\s*(?:query\b|\{)", query)
        result = self._api("POST", "graphql", body, write=write)
        if (
            not isinstance(result, dict)
            or result.get("errors")
            or not isinstance(result.get("data"), dict)
        ):
            raise RuntimeError(
                "GitHub GraphQL request failed; check query and token permissions"
            )
        return result["data"]

    def _api(
        self, method, endpoint, data=None, *, paginate=False, jq=None, write=False
    ):
        args = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
        if paginate:
            args.append("--paginate")
            args.extend(["--jq", jq] if jq else ["--slurp"])
        if data is not None:
            args.extend(["--input", "-"])
        env = {**os.environ, "GH_PROMPT_DISABLED": "1"}
        if self._token is not None:
            env["GH_TOKEN"] = self._token
        if write:
            delay = self._next_write - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._next_write = time.monotonic() + 1
        payload = json.dumps(data) if data is not None else None
        waits = {"server": iter(_SERVER_WAITS), "rate": iter(_RATE_WAITS)}
        while True:
            try:
                result = subprocess.run(
                    args,
                    check=False,
                    env=env,
                    input=payload,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=180,
                )
            except subprocess.TimeoutExpired:
                failure, kind = "GitHub API timed out", "server"
            except OSError:
                raise RuntimeError(
                    "Cannot execute gh; check GitHub CLI installation"
                ) from None
            else:
                if not result.returncode:
                    break
                failure, kind = _failure(method, result)
            if kind == "rate" and write:
                raise RuntimeError(f"{failure}; try again later")
            if write:
                raise RuntimeError(f"{failure}; verify remote state before retrying")
            delay = next(waits[kind], None)
            if delay is None and kind == "rate":
                raise RuntimeError(f"{failure}; try again later")
            if delay is None:
                raise RuntimeError(f"{failure} after 3 attempts")
            if kind == "rate":
                print(f"GitHub rate limited a read; retrying in {delay}s", flush=True)
            time.sleep(delay)
        if not result.stdout and method == "DELETE":
            return None
        try:
            if jq:
                # gh emits one @json array per LF. Unicode separators are issue text.
                lines = result.stdout.removesuffix("\n").split("\n")
                return [json.loads(line) for line in lines]
            return json.loads(result.stdout)
        except ValueError:
            raise RuntimeError("GitHub API returned invalid JSON") from None
