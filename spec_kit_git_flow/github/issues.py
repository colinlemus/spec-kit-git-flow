import re
from urllib.parse import quote, urljoin

from ..catalog import END, START, branch, validate
from ..stages import BACKLOG, DONE, PROGRESS, RANK, READY, REVIEW, names, rank

REOPENED = (PROGRESS, REVIEW)

KEY = r"([0-9]{3,}):([A-Z][0-9]{2,})"
MARK = re.compile(r"<!-- ([a-z0-9_.-]+)-spec-task:" + KEY + r" -->")
BODY_LINK = re.compile(r"\]\(([^\s)]+)(\))?")
LABEL = "speckit"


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


def render(repo, task, main="main"):
    url = "https://github.com/" + repo
    folder = f"{url}/blob/{quote(main, safe='/')}/specs/{task.folder}/"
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
    if LABEL not in {label.lower() for label in labels}:
        changes["labels"] = [*labels, LABEL]
    if changes:
        client.rest("PATCH", f"/issues/{issue['number']}", changes)


def sync(client, board, tasks, known=None, statuses=None, stages=None, main="main"):
    """Mirror open tasks to issues and set cards from each task's Git stage."""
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
        section = render(client.repo, task, main)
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
    reconcile(client, board, tasks, known, statuses, stages, main)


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


def _reference(client, issue, key, pr):
    path = f"/issues/{pr['number']}/comments"
    note = f"Refs #{issue['number']} · Spec Kit task {key}"
    if not any(c.get("body") == note for c in client.pages(path + "?per_page=100")):
        client.rest("POST", path, {"body": note})


def _evidence(stage, pulls):
    """Return Git's stage, raised to review by an open non-draft PR."""
    if RANK[stage] < RANK[REVIEW] and any(
        pr["state"] == "open" and not pr.get("draft") for pr in pulls
    ):
        return REVIEW
    return stage


def reconcile(client, board, tasks, known, statuses=None, stages=None, main="main"):
    """Set each task's card from its Git stage and add PR references.

    Cards move forward by stage rank. They move back only when the card is on
    Done while its issue is open, or when Git reopens a Ready for Testing task.
    """
    labels = names(statuses)
    stages = stages or {}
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
        pulls = _task_pulls(client, branch(task.key), main)
        for pr in pulls:
            if pr["state"] == "open":
                _reference(client, issue, task.key, pr)
        if board is None or board.held(node):
            continue
        current = board.status(node)
        git_stage = stages.get(task.key, BACKLOG)
        stage = _evidence(git_stage, pulls)
        status = labels[stage]
        held = rank(labels, current)
        back = current == labels[DONE] or (
            held >= RANK[READY] and git_stage in REOPENED
        )
        if status != current and (not current or back or RANK[stage] > held):
            board.set_status(node, status)
            print(f"{task.key} → {status}")
