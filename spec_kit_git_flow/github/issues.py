import re
from urllib.parse import quote, urljoin

from ..catalog import END, START, branch, validate
from ..stages import BACKLOG, DONE, PROGRESS, RANK, READY, REVIEW, names, rank

KEY = r"([0-9]{3,}):([A-Z][0-9]{2,})"
MARK = re.compile(r"<!-- ([a-z0-9_.-]+)-spec-task:" + KEY + r" -->")
BODY_LINK = re.compile(r"\]\(([^\s)]+)(\))?")
LABEL = "speckit"


def _marker(client, key):
    return f"<!-- {client.name.lower()}-spec-task:{key} -->"


def issue_key(client, issue):
    login = (issue.get("user") or {}).get("login") or ""
    if "pull_request" in issue or login.lower() not in (
        client.owner.lower(),
        "github-actions[bot]",
    ):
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


def issues(client):
    found = {}
    for issue in client.issue_history():
        key = issue_key(client, issue)
        if not key:
            continue
        if key in found:
            raise ValueError(f"Duplicate issues for {key}")
        found[key] = issue
    return found


def render(repo, task):
    url = "https://github.com/" + repo
    folder = f"{url}/blob/main/specs/{task.folder}/"
    ref = branch(task.key)
    source = f"[{task.folder}]({folder}spec.md) · [{task.code}]({folder}tasks.md#L{task.line})"

    def resolve(match):
        destination, closing = match.groups()
        if not closing:
            return match[0]
        return "](" + urljoin(folder, destination) + ")"

    details = BODY_LINK.sub(resolve, task.text)
    return f"{START}\n{source} · [Branch: {ref}]({url}/tree/{ref})\n\n{details}\n{END}"


def update(client, issue, task, section):
    body = issue["body"]
    if START in body or END in body:
        if (
            body.count(START) != 1
            or body.count(END) != 1
            or body.index(START) > body.index(END)
        ):
            raise ValueError(f"Damaged managed block for {task.key}")
        new = body.partition(START)[0] + section + body.partition(END)[2]
    else:
        new = (
            section
            + "\n\n<details><summary>Original import</summary>\n\n"
            + body.rstrip()
            + "\n\n</details>"
        )
    marker = MARK.search(new)
    name = marker[1] if marker else client.name.lower()
    if name != client.name.lower() and client.same_repository(name):
        current = _marker(client, f"{marker[2]}:{marker[3]}")
        new = new[: marker.start()] + current + new[marker.end() :]
    changes = {}
    if body != new:
        changes["body"] = new
    labels = [x if isinstance(x, str) else x["name"] for x in issue.get("labels", [])]
    if LABEL not in labels:
        changes["labels"] = [*labels, LABEL]
    if changes:
        client.rest("PATCH", f"/issues/{issue['number']}", changes)


def sync(client, board, tasks, known=None, statuses=None):
    validate(tasks)
    known = issues(client) if known is None else known
    active = [
        task
        for task in tasks
        if not task.done
        and (task.key not in known or known[task.key]["state"] != "closed")
    ]
    if active and board is not None:
        board.load_remaining()
    for task in active:
        issue = known.get(task.key)
        section = render(client.repo, task)
        if issue is None:
            marker = _marker(client, task.key)
            issue = client.rest(
                "POST",
                "/issues",
                {
                    "title": task.title,
                    "body": section + "\n\n" + marker,
                    "labels": [LABEL],
                },
            )
            known[task.key] = issue
        else:
            update(client, issue, task, section)
        if board:
            board.ensure_item(issue["node_id"], names(statuses)[BACKLOG])
        print(f"{task.key} → #{issue['number']} · {branch(task.key)}", flush=True)
    for task in active:
        blockers = [
            known[k]["id"]
            for k in task.dependencies
            if k in known and known[k]["state"] == "open"
        ]
        if not blockers:
            continue
        path = f"/issues/{known[task.key]['number']}/dependencies/blocked_by"
        linked = {i["id"] for i in client.pages(path + "?per_page=100")}
        for blocker in blockers:
            if blocker not in linked:
                client.rest("POST", path, {"issue_id": blocker})
    print(f"{len(active)} open tasks synced")
    reconcile(client, board, tasks, known, statuses)


def _task_pulls(client, ref):
    path = f"/pulls?state=all&base=main&head={client.owner}:{quote(ref, safe='')}"
    return [
        pr
        for pr in client.pages(path + "&per_page=100")
        if (pr.get("head") or {}).get("ref") == ref
        and ((pr["head"].get("repo") or {}).get("full_name")) == client.repo
        and (pr.get("base") or {}).get("ref") == "main"
    ]


def _reference(client, issue, key, pr):
    path = f"/issues/{pr['number']}/comments"
    note = f"Refs #{issue['number']} · Spec Kit task {key}"
    if not any(c.get("body") == note for c in client.pages(path + "?per_page=100")):
        client.rest("POST", path, {"body": note})


def _reopened_after(client, number, moment):
    return any(
        event.get("event") == "reopened" and (event.get("created_at") or "") > moment
        for event in client.pages(f"/issues/{number}/events?per_page=100")
    )


def _ahead(client, ref):
    data = client.rest("GET", f"/compare/main...{quote(ref)}?per_page=1")
    ahead = data.get("ahead_by") if isinstance(data, dict) else None
    if type(ahead) is not int:
        raise RuntimeError(f"GitHub did not compare {ref} with main")
    return ahead > 0


def _evidence(client, issue, ref, pulls, on_done):
    """Return the stage GitHub's state supports and whether it may move back."""
    reopened = on_done
    merged = max((pr["merged_at"] for pr in pulls if pr.get("merged_at")), default=None)
    if merged and _reopened_after(client, issue["number"], merged):
        merged, reopened = None, True
    if merged:
        stage = READY
    elif any(pr["state"] == "open" and not pr.get("draft") for pr in pulls):
        stage = REVIEW
    elif reopened or pulls or _ahead(client, ref):
        stage = PROGRESS
    else:
        stage = BACKLOG
    return stage, reopened


def reconcile(client, board, tasks, known, statuses=None):
    """Set each task's card and PR reference; cards move forward by stage rank."""
    labels = names(statuses)
    for task in tasks:
        issue = known.get(task.key)
        if issue is None:
            continue
        node = issue["node_id"]
        if issue["state"] == "closed":
            if board is not None and board.status(node) not in (None, labels[DONE]):
                board.set_status(node, labels[DONE])
                print(f"{task.key} → {labels[DONE]}")
            continue
        if task.done:
            continue
        ref = branch(task.key)
        pulls = _task_pulls(client, ref)
        for pr in pulls:
            if pr["state"] == "open":
                _reference(client, issue, task.key, pr)
        if board is None:
            continue
        current = board.status(node)
        stage, reopened = _evidence(client, issue, ref, pulls, current == labels[DONE])
        status = labels[stage]
        if status != current and (
            not current or reopened or RANK[stage] > rank(labels, current)
        ):
            board.set_status(node, status)
            print(f"{task.key} → {status}")
