"""GitHub adapter for the host-neutral tracker."""

import re
from urllib.parse import quote

from .. import tracker
from ..tracker import BODY_LINK, KEY, LABEL, MARK, REOPENED

__all__ = [
    "BODY_LINK",
    "KEY",
    "LABEL",
    "MARK",
    "REOPENED",
    "GitHubBoard",
    "GitHubHost",
    "issue_key",
    "issues",
    "reconcile",
    "render",
    "sync",
    "update",
]


def _marker(client, key):
    return f"<!-- {client.name.lower()}-spec-task:{key} -->"


def issue_key(client, issue):
    login = (issue.get("user") or {}).get("login") or ""
    if "pull_request" in issue or login.lower() != client.owner.lower():
        return None
    markers = MARK.findall(issue.get("body") or "")
    if len(markers) > 1:
        raise ValueError("Multiple task markers in one issue")
    if markers:
        name, spec, code = markers[0]
        if name == client.name.lower() or client.same_repository(name):
            return f"{spec}:{code}"
    if re.match(r"^\[[0-9]{3,} [A-Z][0-9]{2,}\]", issue.get("title") or ""):
        raise ValueError(f"Missing repository task marker on #{issue['number']}")
    return None


def _link(repo, main, path, ref=None):
    url = "https://github.com/" + repo
    ref = quote(ref or main, safe="/")
    if not path:
        return f"{url}/tree/{ref}"
    return f"{url}/blob/{ref}/{path}"


def _task_pulls(client, ref, main):
    base = quote(main, safe="")
    path = f"/pulls?state=all&base={base}&head={client.owner}:{quote(ref, safe='')}"
    return [
        pr
        for pr in client.pages(path + "&per_page=100")
        if (pr.get("head") or {}).get("ref") == ref
        and ((pr["head"].get("repo") or {}).get("full_name")) == client.repo
        and (pr.get("base") or {}).get("ref") == main
    ]


def _review(pr):
    state = "merged" if pr.get("merged_at") else pr["state"]
    return {"number": pr["number"], "state": state, "draft": bool(pr.get("draft"))}


def _noted(client, number, note):
    path = f"/issues/{number}/comments"
    return any(c.get("body") == note for c in client.pages(path + "?per_page=100"))


class GitHubHost:
    """Task issues and pull requests of one GitHub repository."""

    def __init__(self, client, main="main"):
        self.client = client
        self.main = main

    def issues(self):
        """Return the owner's task issues by key, refusing duplicates."""
        found = {}
        for issue in self.client.issue_history():
            key = issue_key(self.client, issue)
            if not key:
                continue
            if key in found:
                raise ValueError(f"Duplicate issues for {key}")
            issue["node"] = issue["node_id"]
            found[key] = issue
        return found

    def marker(self, key):
        return _marker(self.client, key)

    def link(self, path, ref=None):
        """Return the web link to path on ref (main), or ref's tree for no path."""
        return _link(self.client.repo, self.main, path, ref)

    def create(self, title, body, labels):
        data = {"title": title, "body": body, "labels": labels}
        issue = self.client.rest("POST", "/issues", data)
        issue["node"] = issue["node_id"]
        return issue

    def edit(self, issue, body=None, labels=None):
        changes = {"body": body, "labels": labels}
        changes = {k: v for k, v in changes.items() if v is not None}
        self.client.rest("PATCH", f"/issues/{issue['number']}", changes)

    def close(self, issue, comment):
        """Comment once, then close the issue as completed."""
        number = issue["number"]
        if not _noted(self.client, number, comment):
            self.client.rest("POST", f"/issues/{number}/comments", {"body": comment})
        data = {"state": "closed", "state_reason": "completed"}
        self.client.rest("PATCH", f"/issues/{number}", data)

    def blockers(self, issue):
        path = f"/issues/{issue['number']}/dependencies/blocked_by"
        return {i["id"] for i in self.client.pages(path + "?per_page=100")}

    def block(self, issue, blocker):
        path = f"/issues/{issue['number']}/dependencies/blocked_by"
        self.client.rest("POST", path, {"issue_id": blocker["id"]})

    def reviews(self, ref):
        """Return pull requests from ref in this repository into main."""
        return [_review(pr) for pr in _task_pulls(self.client, ref, self.main)]

    def refer(self, review, issue, key):
        note = f"Refs #{issue['number']} · Spec Kit task {key}"
        if not _noted(self.client, review["number"], note):
            path = f"/issues/{review['number']}/comments"
            self.client.rest("POST", path, {"body": note})


class GitHubBoard:
    """The tracker's board contract over a project Board, keyed by issue node."""

    def __init__(self, board):
        self.board = board

    def load(self):
        self.board.load_remaining()

    def status(self, issue):
        return self.board.status(issue["node"])

    def held(self, issue):
        return self.board.held(issue["node"])

    def ensure(self, issue, default):
        self.board.ensure_item(issue["node"], default)

    def move(self, issue, name):
        self.board.set_status(issue["node"], name)


def _adapters(client, board, main):
    return GitHubHost(client, main), None if board is None else GitHubBoard(board)


def issues(client):
    return GitHubHost(client).issues()


def render(repo, task, main="main"):
    return tracker.render(lambda path, ref=None: _link(repo, main, path, ref), task)


def update(client, issue, task, section):
    tracker.update(GitHubHost(client), issue, task, section)


def sync(client, board, tasks, known=None, statuses=None, stages=None, main="main"):
    """Mirror open tasks to issues and set cards from each task's Git stage."""
    host, cards = _adapters(client, board, main)
    tracker.sync(host, cards, tasks, statuses, stages, known=known)


def reconcile(client, board, tasks, known, statuses=None, stages=None, main="main"):
    """Set each task's card from its Git stage and add PR references."""
    host, cards = _adapters(client, board, main)
    tracker.reconcile(host, cards, tasks, known, statuses, stages)
