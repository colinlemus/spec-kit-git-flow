import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from urllib.parse import quote, urljoin

from .board import STATUSES
from .tasks import parse

KEY = r"([0-9]{3,}):([A-Z][0-9]{2,})"
MARK = re.compile(r"<!-- ([a-z0-9_.-]+)-spec-task:" + KEY + r" -->")
BRANCH = re.compile(r"task/" + KEY.replace(":", "-"))
BODY_LINK = re.compile(r"\]\(([^\s)]+)(\))?")
START, END = "<!-- speckit:start -->", "<!-- speckit:end -->"
LABEL = "speckit"
RANK = {status: rank for rank, status in enumerate(STATUSES)}
PR_EVENTS = {"pull_request", "pull_request_target"}


def catalog(root: Path):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Missing or unsafe specs directory")
    tasks = []
    prefixes = set()
    for folder in sorted(root.iterdir()):
        if not re.match(r"^[0-9]+-", folder.name):
            continue
        if folder.is_symlink():
            raise ValueError("Linked spec directory")
        source = folder / "tasks.md"
        if not source.exists():
            continue
        prefix = folder.name.partition("-")[0]
        if prefix in prefixes:
            raise ValueError(f"Duplicate spec number {prefix}")
        prefixes.add(prefix)
        spec = folder / "spec.md"
        if (
            source.is_symlink()
            or spec.is_symlink()
            or not spec.is_file()
            or not source.is_file()
        ):
            raise ValueError(f"Expected regular spec.md and tasks.md in {folder.name}")
        tasks.extend(parse(folder.name, source.read_text(encoding="utf-8")))
    if not tasks:
        raise ValueError("No Spec Kit tasks")
    return tasks


def validate(tasks):
    keys = {task.key for task in tasks}
    if len(keys) != len(tasks):
        raise ValueError("Duplicate task key")
    for task in tasks:
        if set(task.dependencies) - keys or task.key in task.dependencies:
            raise ValueError(f"Invalid dependencies for {task.key}")
        if any(token in task.text for token in (START, END, "-spec-task:")):
            raise ValueError("Task contains a reserved marker")
    graph = {task.key: task.dependencies for task in tasks}
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("Dependency cycle: " + " -> ".join(exc.args[1])) from exc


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
    if markers and markers[0][0] == client.name.lower():
        _, spec, code = markers[0]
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


def branch(key):
    return "task/" + key.replace(":", "-")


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
    changes = {}
    if body != new:
        changes["body"] = new
    labels = [x if isinstance(x, str) else x["name"] for x in issue.get("labels", [])]
    if LABEL not in labels:
        changes["labels"] = [*labels, LABEL]
    if changes:
        client.rest("PATCH", f"/issues/{issue['number']}", changes)


def _branch_sha(row):
    commit = row.get("commit") if isinstance(row, dict) else None
    sha = commit.get("sha") if isinstance(commit, dict) else None
    return sha if isinstance(sha, str) and sha.strip() else None


def _missing_branches(client, active):
    missing = {branch(task.key) for task in active}
    if not missing:
        return missing, None
    sha = None
    for row in client.pages("/branches?per_page=100"):
        missing.discard(row["name"])
        if row["name"] == "main":
            sha = _branch_sha(row)
    if missing and not sha:
        sha = _branch_sha(client.rest("GET", "/branches/main"))
        if not sha:
            raise RuntimeError("Missing main branch commit SHA")
    return missing, sha


def sync(client, board, tasks):
    validate(tasks)
    known = issues(client)
    active = [
        task
        for task in tasks
        if not task.done
        and (task.key not in known or known[task.key]["state"] != "closed")
    ]
    missing, sha = _missing_branches(client, active)
    if active and board is not None:
        board.load_remaining()
    for task in active:
        issue = known.get(task.key)
        section = render(client.repo, task)
        if issue is None:
            marker = f"<!-- {client.name.lower()}-spec-task:{task.key} -->"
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
        ref = branch(task.key)
        if ref in missing:
            client.rest("POST", "/git/refs", {"ref": "refs/heads/" + ref, "sha": sha})
        if board:
            board.ensure_item(issue["node_id"], "Backlog")
        print(f"{task.key} → #{issue['number']} · {ref}", flush=True)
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
    reconcile(client, board, tasks, known)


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


def _evidence(client, issue, ref, pulls, current):
    """Return the status GitHub's state supports and whether it may move back."""
    reopened = current == "Done"
    merged = max((pr["merged_at"] for pr in pulls if pr.get("merged_at")), default=None)
    if merged and _reopened_after(client, issue["number"], merged):
        merged, reopened = None, True
    if merged:
        status = "Ready for Testing"
    elif any(pr["state"] == "open" and not pr.get("draft") for pr in pulls):
        status = "Code Review"
    elif reopened or pulls or _ahead(client, ref):
        status = "In Progress"
    else:
        status = "Backlog"
    return status, reopened


def reconcile(client, board, tasks, known):
    """Set each task's card and PR reference from GitHub's current state."""
    for task in tasks:
        issue = known.get(task.key)
        if issue is None:
            continue
        node = issue["node_id"]
        if issue["state"] == "closed":
            if board is not None and board.status(node) not in (None, "Done"):
                board.set_status(node, "Done")
                print(f"{task.key} → Done")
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
        status, reopened = _evidence(client, issue, ref, pulls, current)
        if status != current and (
            not current or reopened or RANK[status] > RANK[current]
        ):
            board.set_status(node, status)
            print(f"{task.key} → {status}")


def react(client, board, event, data):
    action = data.get("action")
    if board is None and (event not in PR_EVENTS or action == "closed"):
        return
    if event == "issues":
        if action not in ("closed", "reopened"):
            return
        item = data["issue"]
        key = issue_key(client, item)
        if not key:
            return
        current = issues(client).get(key)
        if current and current["node_id"] == item["node_id"]:
            status = "Done" if current["state"] == "closed" else "In Progress"
            board.set_status(current["node_id"], status)
        return
    if event == "push":
        if data.get("created") or data.get("deleted"):
            return
        ref = data["ref"].removeprefix("refs/heads/")
    elif event in PR_EVENTS:
        pr = data["pull_request"]
        if (pr["head"].get("repo") or {}).get("full_name") != client.repo or pr["base"][
            "ref"
        ] != "main":
            return
        ref = pr["head"]["ref"]
    else:
        return
    match = BRANCH.fullmatch(ref)
    if not match:
        return
    key = ":".join(match.groups())
    item = issues(client).get(key)
    if not item:
        raise ValueError(f"No task for {ref}")
    if item["state"] == "closed":
        return
    status = "In Progress"
    if event == "push":
        path = f"/pulls?state=open&base=main&head={client.owner}:{quote(ref, safe='')}"
        if any(not p["draft"] for p in client.pages(path)):
            status = "Code Review"
    elif action == "closed":
        if pr["merged"]:
            status = "Ready for Testing"
    else:
        path = f"/issues/{pr['number']}/comments"
        note = f"Refs #{item['number']} · Spec Kit task {key}"
        if not any(c.get("body") == note for c in client.pages(path + "?per_page=100")):
            client.rest("POST", path, {"body": note})
        if not pr["draft"]:
            status = "Code Review"
    if board is not None:
        board.set_status(item["node_id"], status)
        print(f"{key} → {status}")
