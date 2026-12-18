"""Repository-scoped GitHub API access through the GitHub CLI."""

import json
import os
import re
import subprocess
import time
from collections.abc import Iterator


class Client:
    def __init__(self, repo: str, token: str | None = None):
        if not isinstance(repo, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}", repo
        ):
            raise ValueError("Expected GitHub repository in owner/name format")
        if token is not None and (
            not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token)
        ):
            raise ValueError("Invalid GitHub token")
        self.repo = repo
        self.owner, self.name = repo.split("/")
        self._token = token
        self._next_write = 0.0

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

    def pages(self, path: str) -> Iterator[dict]:
        pages = self._api("GET", self._endpoint(path), paginate=True)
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

    def _api(self, method, endpoint, data=None, *, paginate=False, write=False):
        args = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
        if paginate:
            args.extend(["--paginate", "--slurp"])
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
        try:
            result = subprocess.run(
                args,
                check=False,
                env=env,
                input=json.dumps(data) if data is not None else None,
                capture_output=True,
                encoding="utf-8",
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                "GitHub API timed out; verify remote state before retrying"
            ) from None
        except OSError:
            raise RuntimeError(
                "Cannot execute gh; check GitHub CLI installation"
            ) from None
        if result.returncode:
            status = re.search(r"\bHTTP [0-9]{3}\b", result.stderr)
            reason = status[0] if status else f"gh exit {result.returncode}"
            raise RuntimeError(
                f"GitHub API {method} failed ({reason}); check authentication and permissions"
            )
        if not result.stdout and (
            method == "DELETE"
            or (method == "POST" and endpoint.endswith("/dispatches"))
        ):
            return None
        try:
            return json.loads(result.stdout)
        except ValueError:
            raise RuntimeError("GitHub API returned invalid JSON") from None
