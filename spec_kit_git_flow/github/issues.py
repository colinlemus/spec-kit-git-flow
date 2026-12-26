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


def _check_legacy_issue(client, issue, key):
    user = issue.get("user")
    body = issue.get("body")
    if (
        "pull_request" in issue
        or not isinstance(user, dict)
        or user.get("login") != "github-actions[bot]"
        or user.get("type") != "Bot"
        or not isinstance(body, str)
        or MARK.findall(body) != [(client.name.lower(), *key.split(":"))]
    ):
        raise ValueError(
            f"Legacy Actions issue #{issue['number']} does not match {key}"
        )


def _link(repo, main, path, ref=None):
    url = "https://github.com/" + repo
    ref = quote(ref or main, safe="/")
    if not path:
        return f"{url}/tree/{ref}"
    return f"{url}/blob/{ref}/{path}"


def _branch_matches(branch, ref, repo, *, scoped=False):
    if not isinstance(branch, dict) or branch.get("ref") != ref:
        return False
    # The repository-scoped list endpoint already fixes the base repository.
    if scoped and "repo" not in branch:
        return True
    project = branch.get("repo")
    name = project.get("full_name") if isinstance(project, dict) else None
    return isinstance(name, str) and name.isascii() and name.lower() == repo.lower()


def _task_pulls(client, ref, main):
    base = quote(main, safe="")
    path = f"/pulls?state=all&base={base}&head={client.owner}:{quote(ref, safe='')}"
    return [
        pr
        for pr in client.pages(path + "&per_page=100")
        if _branch_matches(pr.get("head"), ref, client.repo)
        and _branch_matches(pr.get("base"), main, client.repo, scoped=True)
    ]


def _review(pr):
    if (
        not isinstance(pr, dict)
        or type(pr.get("number")) is not int
        or pr["number"] < 1
        or pr.get("state") not in ("open", "closed")
        or not isinstance(pr.get("draft"), bool)
    ):
        raise RuntimeError("GitHub returned an unexpected pull request")
    merged = pr.get("merged_at") or pr.get("merged")
    if merged and pr["state"] != "closed":
        raise RuntimeError("GitHub returned an inconsistent pull request state")
    state = "merged" if merged else pr["state"]
    return {"number": pr["number"], "state": state, "draft": pr["draft"]}


def _noted(client, number, note):
    path = f"/issues/{number}/comments"
    return any(c.get("body") == note for c in client.pages(path + "?per_page=100"))


class GitHubHost:
    """Task issues and pull requests of one GitHub repository."""

    def __init__(self, client, main="main"):
        self.client = client
        self.main = main

    def issues(self):
        """Return owner issues and explicitly mapped legacy Actions issues by key."""
        legacy = getattr(self.client, "legacy_actions_issues", {})
        targets = {}
        for key, number in legacy.items():
            if type(number) is not int or number < 1 or number in targets:
                raise ValueError(
                    "Expected unique positive numbers in legacy_actions_issues"
                )
            targets[number] = key
        missing = set(targets)
        found = {}
        for issue in self.client.issue_history():
            number = issue.get("number")
            if type(number) is int and number in targets:
                key = targets[number]
                _check_legacy_issue(self.client, issue, key)
                missing.discard(number)
            else:
                key = issue_key(self.client, issue)
            if not key:
                continue
            if key in found:
                raise ValueError(f"Duplicate issues for {key}")
            issue["node"] = issue["node_id"]
            found[key] = issue
        if missing:
            number = min(missing)
            raise ValueError(
                f"Missing legacy Actions issue #{number} for {targets[number]}"
            )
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

    def _reviews(self, ref, *, candidates=False):
        reviews = []
        for pr in _task_pulls(self.client, ref, self.main):
            review = _review(pr)
            if review["state"] == "open":
                body = pr.get("body")
                if candidates:
                    review.update(tip=pr["head"].get("sha"), body=body)
                elif isinstance(body, str) and body:
                    review["body"] = body
            reviews.append(review)
        return reviews

    def reviews(self, ref):
        """Return pull requests from ref in this repository into main."""
        return self._reviews(ref)

    def review_candidates(self, ref):
        """Include the pushed tip and body when considering an open PR for reuse."""
        return self._reviews(ref, candidates=True)

    def open_review(self, ref, title, body, tip):
        """Open a non-draft pull request and confirm its source, tip and target."""
        data = {
            "head": ref,
            "base": self.main,
            "title": title,
            "body": body,
            "draft": False,
        }
        pr = self.client.rest("POST", "/pulls", data)
        review = _review(pr)
        if (
            not _branch_matches(pr.get("head"), ref, self.client.repo)
            or not _branch_matches(pr.get("base"), self.main, self.client.repo)
            or pr["head"].get("sha") != tip
            or review["state"] != "open"
            or review["draft"]
        ):
            raise RuntimeError(
                "GitHub did not confirm the pull request; verify remote state "
                "before retrying"
            )
        return review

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
