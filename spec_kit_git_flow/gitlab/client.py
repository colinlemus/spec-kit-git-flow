"""Project-scoped GitLab API access through the operator's glab login."""

import json
import re
import subprocess
import time
from collections.abc import Iterator
from urllib.parse import quote, urlencode

from .remote import valid

_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_ENDPOINT = re.compile(rf"{_SEGMENT}(?:/{_SEGMENT})*")
_PARAM = re.compile(r"[A-Za-z0-9_]+(?:\[\])?")
_USERNAME = re.compile(r"[A-Za-z0-9_.-]+")
_LENGTH = 200
_TIMEOUT = 180
_SERVER_WAITS = (1, 2)
_RATE_WAITS = (60, 120)
_SERVER = {500, 502, 503, 504}
_MAINTAINER = 40


class ApiError(RuntimeError):
    """GitLab refused a request; status is the HTTP code when glab reported one."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NotFound(ApiError):
    """GitLab answered 404 for the requested resource."""


class RateLimited(ApiError):
    """GitLab answered 429 and the request was not retried further."""


def _failure(method, result):
    """Return a redacted error for a failed glab call; the message is printable."""
    found = re.findall(r"\(HTTP ([0-9]{3})\)", result.stderr or "")
    status = int(found[-1]) if found else None
    reason = f"HTTP {status}" if status else f"glab exit {result.returncode}"
    failure = f"GitLab API {method} failed ({reason})"
    if status == 404:
        return NotFound(
            f"{failure}: not found or not visible to the signed-in account", 404
        )
    if status == 429:
        return RateLimited(f"{failure}: rate limited", 429)
    if status in (401, 403):
        return ApiError(f"{failure}; check glab auth status and permissions", status)
    return ApiError(failure, status)


def _query(params):
    if params is None:
        return ""
    if not isinstance(params, dict):
        raise TypeError("Expected GitLab API parameters as a dict")
    pairs = []
    for key, value in params.items():
        if not isinstance(key, str) or not _PARAM.fullmatch(key):
            raise ValueError("Expected GitLab API parameter names")
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, bool):
                item = "true" if item else "false"
            elif type(item) is int:
                item = str(item)
            elif not isinstance(item, str):
                raise ValueError("Expected text, integer or boolean parameter values")
            pairs.append((key, item))
    return "?" + urlencode(pairs, quote_via=quote) if pairs else ""


def _body(data):
    if not isinstance(data, dict):
        raise TypeError("Expected a JSON object body for a GitLab API write")
    try:
        return json.dumps(data, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("Expected a JSON object body for a GitLab API write") from None


def _pages(text):
    """Return the rows of glab's concatenated page arrays, or None if malformed."""
    decoder = json.JSONDecoder()
    rows, index = [], 0
    text = text.strip()
    if not text:
        return None
    while index < len(text):
        try:
            page, index = decoder.raw_decode(text, index)
        except ValueError:
            return None
        if not isinstance(page, list) or not all(isinstance(r, dict) for r in page):
            return None
        rows.extend(page)
        while index < len(text) and text[index].isspace():
            index += 1
    return rows


class Client:
    """Read and write one GitLab project as the signed-in glab user."""

    def __init__(self, host: str, path: str, *, sleep=time.sleep):
        if not valid(host, path):
            raise ValueError("Expected a GitLab host name and group/project path")
        self.host = host
        self.path = path
        self._sleep = sleep
        self._project = None
        self._user = None
        self._maintainer = False

    def project(self) -> dict:
        """Return the project, read once; it always has an integer id."""
        if self._project is None:
            data = self._api("GET", f"projects/{quote(self.path, safe='')}")
            if not isinstance(data, dict) or type(data.get("id")) is not int:
                raise RuntimeError("GitLab did not return a project id")
            self._project = data
        return self._project

    @property
    def project_id(self) -> int:
        return self.project()["id"]

    def get(self, endpoint: str, params: dict | None = None):
        """GET a project-relative endpoint such as boards or issues/5."""
        return self._api("GET", self._endpoint(endpoint, params))

    def pages(self, endpoint: str, params: dict | None = None) -> Iterator[dict]:
        """Return every object of a paginated project-relative list."""
        target = self._endpoint(endpoint, params)
        return iter(self._api("GET", target, paginate=True))

    def post(self, endpoint: str, data: dict):
        return self._write("POST", endpoint, data)

    def put(self, endpoint: str, data: dict):
        return self._write("PUT", endpoint, data)

    def delete(self, endpoint: str):
        return self._write("DELETE", endpoint)

    def user(self) -> dict:
        """Return the signed-in user, read once, with an integer id and username."""
        if self._user is None:
            data = self._api("GET", "user")
            if (
                not isinstance(data, dict)
                or type(data.get("id")) is not int
                or not isinstance(data.get("username"), str)
                or not _USERNAME.fullmatch(data["username"])
            ):
                raise RuntimeError("GitLab did not return the signed-in user")
            self._user = data
        return self._user

    def access_level(self) -> int:
        """Return the signed-in user's project access level, 0 for non-members."""
        endpoint = f"projects/{self.project_id}/members/all/{self.user()['id']}"
        try:
            data = self._api("GET", endpoint)
        except NotFound:
            return 0
        level = data.get("access_level") if isinstance(data, dict) else None
        if type(level) is not int:
            raise RuntimeError("GitLab did not return an access level")
        return level

    def require_maintainer(self) -> None:
        """Raise unless the signed-in user is a Maintainer or Owner."""
        level = self.access_level()
        if level < _MAINTAINER:
            raise RuntimeError(
                f"GitLab user {self.user()['username']} needs Maintainer or Owner "
                f"access to this project (access level {level}, needs "
                f"{_MAINTAINER})"
            )
        self._maintainer = True

    def _endpoint(self, endpoint, params=None):
        if (
            not isinstance(endpoint, str)
            or len(endpoint) > _LENGTH
            or not _ENDPOINT.fullmatch(endpoint)
        ):
            raise ValueError("Expected a project-relative GitLab API endpoint")
        query = _query(params)
        return f"projects/{self.project_id}/{endpoint}{query}"

    def _write(self, method, endpoint, data=None):
        body = _body(data) if method != "DELETE" else None
        target = self._endpoint(endpoint)
        if not self._maintainer:
            self.require_maintainer()
        return self._api(method, target, body)

    def _api(self, method, endpoint, body=None, *, paginate=False):
        args = ["glab", "api", "--hostname", self.host]
        write = method != "GET"
        if write:
            args.extend(["-X", method])
        if body is not None:
            args.extend(["-H", "Content-Type: application/json", "--input", "-"])
        if paginate:
            args.append("--paginate")
        args.append(endpoint)
        stdin = {"input": body} if body is not None else {"stdin": subprocess.DEVNULL}
        waits = {"server": iter(_SERVER_WAITS), "rate": iter(_RATE_WAITS)}
        while True:
            try:
                result = subprocess.run(
                    args,
                    check=False,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_TIMEOUT,
                    **stdin,
                )
            except subprocess.TimeoutExpired:
                message = f"GitLab API {method} timed out"
                if write:
                    message += "; verify remote state before retrying"
                raise RuntimeError(message) from None
            except OSError:
                raise RuntimeError(
                    "Cannot execute glab; install it and run glab auth login"
                ) from None
            if not result.returncode:
                break
            error = _failure(method, result)
            if write:
                hint = (
                    "try again later"
                    if isinstance(error, RateLimited)
                    else "verify remote state before retrying"
                )
                raise type(error)(f"{error}; {hint}", error.status)
            if isinstance(error, RateLimited):
                delay = next(waits["rate"], None)
                if delay is None:
                    raise RateLimited(f"{error}; try again later", 429)
                print(f"GitLab rate limited a read; retrying in {delay}s", flush=True)
            elif error.status in _SERVER:
                delay = next(waits["server"], None)
                if delay is None:
                    raise ApiError(f"{error} after 3 attempts", error.status)
            else:
                raise error
            self._sleep(delay)
        if paginate:
            rows = _pages(result.stdout)
            if rows is None:
                raise RuntimeError("GitLab API returned invalid JSON pages")
            return rows
        if not result.stdout.strip() and method == "DELETE":
            return None
        try:
            return json.loads(result.stdout)
        except ValueError:
            raise RuntimeError("GitLab API returned invalid JSON") from None
