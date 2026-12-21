"""Read a GitLab project's board workflow once through the operator's glab login."""

import json
import re
import subprocess
from urllib.parse import quote, urlsplit

from ..workflow import working

_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
_SEGMENT = re.compile(r"[\w.-]+", re.ASCII)
_SCP = re.compile(r"(?:[^@/:]+@)?([^@/:]+):(.*)", re.DOTALL)
_SCOPE = "workflow::"
_OPEN = "Open"
_CLOSED = "Closed"
_INVALID = (
    "Expected a GitLab SSH or HTTP(S) remote with a group/project path "
    "and no credentials"
)


class _Unavailable(Exception):
    """glab could not provide the board; the message is safe to print."""


def project(url):
    """Return (glab hostname, project path) for a GitLab remote URL.

    The hostname is always bare: glab keys its logins by host name and keeps
    a non-default API port in that host's api_host setting. Credentials, other
    schemes, local paths and paths with fewer than two segments raise
    ValueError without echoing the URL.
    """
    if "://" in url:
        try:
            parts = urlsplit(url)
            if parts.port == 0:
                raise ValueError(_INVALID)
        except ValueError:
            raise ValueError(_INVALID) from None
        host = parts.hostname or ""
        if parts.scheme in ("http", "https"):
            if "@" in parts.netloc:
                raise ValueError(_INVALID)
        elif parts.scheme != "ssh" or parts.password is not None:
            raise ValueError(_INVALID)
        if parts.query or parts.fragment or "#" in url:
            raise ValueError(_INVALID)
        path = parts.path
    else:
        match = _SCP.fullmatch(url)
        if not match:
            raise ValueError(_INVALID)
        host, path = match[1], match[2]
    path = "/".join(path.strip("/").removesuffix(".git").split("/"))
    if not valid(host, path):
        raise ValueError(_INVALID)
    return host, path


def valid(host, path):
    """Return whether host is a bare host name and path a group/project path."""
    if not isinstance(host, str) or not isinstance(path, str):
        return False
    segments = path.split("/")
    return (
        _HOST.fullmatch(host) is not None
        and ".." not in host
        and len(segments) >= 2
        and all(_SEGMENT.fullmatch(s) and s not in (".", "..") for s in segments)
    )


def _api(host, endpoint):
    try:
        result = subprocess.run(
            ["glab", "api", "--hostname", host, endpoint],
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError:
        raise _Unavailable(
            "glab is not installed; install it and run glab auth login to import"
        ) from None
    except subprocess.TimeoutExpired:
        raise _Unavailable("glab timed out reading the GitLab board") from None
    if result.returncode:
        raise _Unavailable(
            "glab could not read the GitLab project; check glab auth status "
            "and that the project exists"
        )
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise _Unavailable("glab returned an unexpected response") from None


def _rows(value):
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise _Unavailable("glab returned an unexpected response")
    return value


def _board(boards):
    boards = [b for b in _rows(boards) if type(b.get("id")) is int]
    if not boards:
        return []
    board = min(boards, key=lambda b: b["id"])
    lists = _rows(board.get("lists") or [])
    names = []
    for row in sorted(
        lists,
        key=lambda r: r["position"] if type(r.get("position")) is int else 1 << 31,
    ):
        label = row.get("label")
        name = label.get("name") if isinstance(label, dict) else None
        if isinstance(name, str) and name.strip():
            names.append(name)
    if names and board.get("hide_backlog_list") is not True:
        names.append(_OPEN)
    return names


def columns(url):
    """Return (column names, None), or (None, a printable reason).

    The first board (lowest id) is used only when a label list names
    in-progress, review or testing work, so boards of teams or topics are
    skipped. It gives its label lists by position, then
    GitLab's implicit Open column unless the board hides it, then Closed.
    Open comes last among the open columns so a board's own backlog list wins
    and Open is used only when it has none. With no label lists, the
    project's workflow:: scoped labels are used, prioritized labels first by
    priority, then the rest in the order GitLab returns them.
    """
    host, path = project(url)
    encoded = quote(path, safe="")
    try:
        names = _board(_api(host, f"projects/{encoded}/boards?per_page=100"))
        if working(names):
            return [*names, _CLOSED], None
        search = quote(_SCOPE, safe="")
        labels = _rows(
            _api(host, f"projects/{encoded}/labels?per_page=100&search={search}")
        )
    except _Unavailable as e:
        return None, str(e)
    scoped = [
        row
        for row in labels
        if isinstance(row.get("name"), str) and row["name"].startswith(_SCOPE)
    ]
    ranked = sorted(
        (row for row in scoped if type(row.get("priority")) is int),
        key=lambda row: row["priority"],
    )
    names = [row["name"] for row in ranked] + [
        row["name"] for row in scoped if type(row.get("priority")) is not int
    ]
    if names:
        return names, None
    return None, f"the GitLab project has no workflow board lists or {_SCOPE} labels"
