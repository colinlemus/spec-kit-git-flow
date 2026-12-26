"""GitLab adapter for the host-neutral tracker."""

import re
from urllib.parse import quote, urlsplit

from ..tracker import MARK
from .client import ApiError

_MAINTAINER = 40
_PAGE = {"per_page": 100}
_TASK_TITLE = re.compile(r"^\[[0-9]{3,} [A-Z][0-9]{2,}\]")
_FALLBACK = {400, 403, 422}
_STATES = {"opened": "open", "closed": "closed"}
_REVIEWS = {"opened": "open", "locked": "open", "merged": "merged", "closed": "closed"}
_UNEXPECTED = "GitLab returned an unexpected issue"


def marker(project_id, key):
    return f"<!-- gitlab-{project_id}-spec-task:{key} -->"


def issue_key(project_id, trusted, issue):
    """Return the task key of a trusted author's issue marked for this project."""
    author = issue.get("author") if isinstance(issue, dict) else None
    id = author.get("id") if isinstance(author, dict) else None
    if type(id) is not int or id not in trusted:
        return None
    body = issue.get("description")
    markers = MARK.findall(body) if isinstance(body, str) else []
    if len(markers) > 1:
        raise ValueError(f"Multiple task markers in issue #{issue.get('iid')}")
    if markers:
        name, spec, code = markers[0]
        if name == f"gitlab-{project_id}":
            return f"{spec}:{code}"
    title = issue.get("title")
    if isinstance(title, str) and _TASK_TITLE.match(title):
        raise ValueError(f"Missing project task marker on #{issue.get('iid')}")
    return None


def normalize(issue):
    """Return the tracker's view of a GitLab issue: number is the iid."""
    if not isinstance(issue, dict):
        issue = {}
    iid, id, state = issue.get("iid"), issue.get("id"), issue.get("state")
    labels = issue.get("labels")
    body = issue.get("description") or ""
    if (
        type(iid) is not int
        or iid <= 0
        or type(id) is not int
        or state not in _STATES
        or not isinstance(labels, list)
        or not all(isinstance(name, str) for name in labels)
        or not isinstance(body, str)
    ):
        raise RuntimeError(_UNEXPECTED)
    return {
        "number": iid,
        "id": id,
        "node": iid,
        "state": _STATES[state],
        "title": issue.get("title") or "",
        "body": body,
        "labels": list(labels),
    }


def _web_url(client):
    project = client.project()
    url = project.get("web_url")
    parts = urlsplit(url) if isinstance(url, str) else None
    if (
        parts is None
        or parts.scheme != "https"
        or "@" in parts.netloc
        or (parts.hostname or "").lower() != client.host.lower()
        or not parts.path.strip("/")
        or parts.query
        or parts.fragment
    ):
        raise RuntimeError("GitLab returned an unexpected project web address")
    return url.rstrip("/")


def _link(url, main, path, ref=None):
    ref = quote(ref or main, safe="/")
    if not path:
        return f"{url}/-/tree/{ref}"
    kind = "tree" if path.endswith("/") else "blob"
    return f"{url}/-/{kind}/{ref}/{path}"


def _matches(mr, project_id, ref, main, *, strict=False):
    if (
        not isinstance(mr, dict)
        or type(mr.get("source_project_id")) is not int
        or type(mr.get("target_project_id")) is not int
        or mr.get("project_id", mr["target_project_id"]) != mr["target_project_id"]
        or not isinstance(mr.get("source_branch"), str)
        or not isinstance(mr.get("target_branch"), str)
        or not mr["source_branch"]
        or not mr["target_branch"]
    ):
        if strict:
            raise RuntimeError("GitLab did not identify the merge request")
        return False
    return (
        mr["source_project_id"] == mr["target_project_id"] == project_id
        and mr["source_branch"] == ref
        and mr["target_branch"] == main
    )


def _review(mr):
    state = mr.get("state")
    if (
        type(mr.get("iid")) is not int
        or mr["iid"] <= 0
        or not isinstance(state, str)
        or state not in _REVIEWS
    ):
        raise RuntimeError("GitLab returned an unexpected merge request")
    draft = bool(mr.get("draft") or mr.get("work_in_progress"))
    return {"number": mr["iid"], "state": _REVIEWS[state], "draft": draft}


def _confirmed(reply, number):
    if not isinstance(reply, dict) or reply.get("iid") != number:
        raise RuntimeError("GitLab did not confirm the issue update")
    return reply


class GitLabHost:
    """Task issues and merge requests of one GitLab project."""

    def __init__(self, client, main="main"):
        self.client = client
        self.main = main
        self._url = None

    def _noted(self, endpoint, note):
        return any(
            row.get("body") == note for row in self.client.pages(endpoint, _PAGE)
        )

    def _note(self, endpoint, note):
        if not self._noted(endpoint, note):
            self.client.post(endpoint, {"body": note})

    def trusted(self):
        """Return the user ids of the project's current Maintainers and Owners."""
        return {
            row["id"]
            for row in self.client.pages("members/all", _PAGE)
            if type(row.get("id")) is int
            and type(row.get("access_level")) is int
            and row["access_level"] >= _MAINTAINER
        }

    def issues(self):
        """Return trusted authors' task issues of this project by key, refusing duplicates."""
        trusted = self.trusted()
        project_id = self.client.project_id
        found = {}
        for row in self.client.pages("issues", {"state": "all", **_PAGE}):
            key = issue_key(project_id, trusted, row)
            if not key:
                continue
            if key in found:
                raise ValueError(f"Duplicate issues for {key}")
            found[key] = normalize(row)
        return found

    def marker(self, key):
        return marker(self.client.project_id, key)

    def link(self, path, ref=None):
        """Return the web link to path on ref (main), or ref's tree for no path."""
        if self._url is None:
            self._url = _web_url(self.client)
        return _link(self._url, self.main, path, ref)

    def create(self, title, body, labels):
        data = {"title": title, "description": body, "labels": ",".join(labels)}
        return normalize(self.client.post("issues", data))

    def edit(self, issue, body=None, labels=None):
        """Set the description and add missing labels, never removing any."""
        number = issue["number"]
        data = {}
        if body is not None:
            data["description"] = body
        present = set(issue["labels"])
        missing = [name for name in dict.fromkeys(labels or []) if name not in present]
        if missing:
            data["add_labels"] = ",".join(missing)
        if not data:
            return
        _confirmed(self.client.put(f"issues/{number}", data), number)
        if body is not None:
            issue["body"] = body
        issue["labels"] = [*issue["labels"], *missing]

    def close(self, issue, comment):
        """Note once, then close the issue unless the board already closed it."""
        number = issue["number"]
        self._note(f"issues/{number}/notes", comment)
        if issue["state"] != "closed":
            reply = self.client.put(f"issues/{number}", {"state_event": "close"})
            _confirmed(reply, number)
        issue["state"] = "closed"

    def blockers(self, issue):
        """Return the global ids of every issue linked to this one."""
        rows = self.client.pages(f"issues/{issue['number']}/links")
        return {row["id"] for row in rows if type(row.get("id")) is int}

    def block(self, issue, blocker):
        """Link blocker as blocking, or as related where GitLab refuses blocking links."""
        endpoint = f"issues/{issue['number']}/links"
        data = {
            "target_project_id": self.client.project_id,
            "target_issue_iid": blocker["number"],
            "link_type": "is_blocked_by",
        }
        try:
            self.client.post(endpoint, data)
        except ApiError as e:
            if e.status not in _FALLBACK:
                raise
            print(
                f"#{issue['number']} relates to #{blocker['number']}: GitLab refused "
                f"a blocking link (HTTP {e.status})"
            )
            self.client.post(endpoint, {**data, "link_type": "relates_to"})

    def _merge_requests(self, ref, *, strict=False):
        params = {
            "source_branch": ref,
            "target_branch": self.main,
            "state": "all",
            **_PAGE,
        }
        project_id = self.client.project_id
        for mr in self.client.pages("merge_requests", params):
            if _matches(mr, project_id, ref, self.main, strict=strict):
                yield mr

    def reviews(self, ref):
        """Return merge requests from ref in this project into main."""
        reviews = []
        for mr in self._merge_requests(ref):
            review = _review(mr)
            body = mr.get("description")
            if isinstance(body, str) and body:
                review["body"] = body
            reviews.append(review)
        return reviews

    def review_candidates(self, ref):
        """Require an unambiguous history before opening or reusing a review."""
        candidates = []
        for mr in self._merge_requests(ref, strict=True):
            review = _review(mr)
            if review["state"] == "open":
                if (
                    mr["state"] != "opened"
                    or type(mr.get("draft", mr.get("work_in_progress"))) is not bool
                    or type(mr.get("work_in_progress", False)) is not bool
                ):
                    raise RuntimeError("GitLab returned unclear merge request status")
                review.update(tip=mr.get("sha"), body=mr.get("description"))
            candidates.append(review)
        return candidates

    def open_review(self, ref, title, body, tip):
        """Create one non-draft merge request and confirm the pushed head."""
        data = {
            "source_branch": ref,
            "target_branch": self.main,
            "title": title,
            "description": body,
        }
        mr = self.client.post("merge_requests", data)
        if (
            not _matches(mr, self.client.project_id, ref, self.main)
            or mr.get("sha") != tip
            or mr.get("state") != "opened"
            or mr.get("draft", mr.get("work_in_progress")) is not False
            or mr.get("work_in_progress", False) is not False
        ):
            raise RuntimeError(
                "GitLab did not confirm the merge request; verify remote state "
                "before retrying"
            )
        return _review(mr)

    def refer(self, review, issue, key):
        note = f"Refs #{issue['number']} · Spec Kit task {key}"
        self._note(f"merge_requests/{review['number']}/notes", note)
