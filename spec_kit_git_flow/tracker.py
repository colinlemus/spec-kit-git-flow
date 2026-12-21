"""Host-neutral task issues: bodies, sync order and card decisions.

A host adapter provides issues(), marker(key), link(path, ref=None),
create(title, body, labels), edit(issue, body=None, labels=None),
close(issue, comment), blockers(issue), block(issue, blocker),
reviews(branch) and refer(review, issue, key). A board adapter provides
load(), status(issue), held(issue), ensure(issue, default) and
move(issue, name).
"""

import re
from urllib.parse import urljoin

from .catalog import END, START, branch, validate
from .stages import BACKLOG, DONE, PROGRESS, RANK, READY, REVIEW, names, rank

LABEL = "speckit"
KEY = r"([0-9]{3,}):([A-Z][0-9]{2,})"
MARK = re.compile(r"<!-- ([a-z0-9_.-]+)-spec-task:" + KEY + r" -->")
BODY_LINK = re.compile(r"\]\(([^\s)]+)(\))?")
REOPENED = (PROGRESS, REVIEW)
IMPORT = "<details><summary>Original import</summary>"


def render(link, task):
    """Return the managed section: source links, branch and task text."""
    folder = link(f"specs/{task.folder}/")
    ref = branch(task.key)
    spec = f"[{task.folder}]({folder}spec.md)"
    source = f"{spec} · [{task.code}]({folder}tasks.md#L{task.line})"

    def resolve(match):
        destination, closing = match.groups()
        if not closing:
            return match[0]
        return "](" + urljoin(folder, destination) + ")"

    details = BODY_LINK.sub(resolve, task.text)
    return f"{START}\n{source} · [Branch: {ref}]({link('', ref)})\n\n{details}\n{END}"


def managed(body, section, key):
    """Return body with its managed block replaced, or an import wrapped below it."""
    if START not in body and END not in body:
        return f"{section}\n\n{IMPORT}\n\n{body.rstrip()}\n\n</details>"
    if (
        body.count(START) != 1
        or body.count(END) != 1
        or body.index(START) > body.index(END)
    ):
        raise ValueError(f"Damaged managed block for {key}")
    return body.partition(START)[0] + section + body.partition(END)[2]


def remark(host, body):
    """Return body with a former marker of this task's issue made current."""
    marker = MARK.search(body)
    if not marker:
        return body
    current = host.marker(f"{marker[2]}:{marker[3]}")
    return body[: marker.start()] + current + body[marker.end() :]


def label_names(issue):
    """Return the issue's label names, whether labels are names or objects."""
    return [x if isinstance(x, str) else x["name"] for x in issue.get("labels", [])]


def update(host, issue, task, section):
    """Refresh the managed block, marker and label of an existing issue."""
    body = issue["body"]
    new = remark(host, managed(body, section, task.key))
    changes = {}
    if body != new:
        changes["body"] = new
    labels = label_names(issue)
    if LABEL not in {label.lower() for label in labels}:
        changes["labels"] = [*labels, LABEL]
    if changes:
        host.edit(issue, **changes)


def publish(host, task, known):
    """Create the task's issue or update it, and return it."""
    section = render(host.link, task)
    issue = known.get(task.key)
    if issue is not None:
        update(host, issue, task, section)
        return issue
    body = section + "\n\n" + host.marker(task.key)
    issue = host.create(task.title, body, [LABEL])
    known[task.key] = issue
    return issue


def closed(issue):
    """Return whether the host closed the issue."""
    return issue["state"] == "closed"


def active(tasks, known):
    """Return open tasks whose issue is missing or open."""
    return [
        task
        for task in tasks
        if not task.done and (task.key not in known or not closed(known[task.key]))
    ]


def finished(tasks, known):
    """Return checked tasks whose issue is still open."""
    return [
        task
        for task in tasks
        if task.done and task.key in known and not closed(known[task.key])
    ]


def link_blockers(host, task, known):
    """Link the task's issue to each open blocker issue not yet linked."""
    blockers = [
        known[k] for k in task.dependencies if k in known and not closed(known[k])
    ]
    if not blockers:
        return
    issue = known[task.key]
    linked = host.blockers(issue)
    for blocker in blockers:
        if blocker["id"] not in linked:
            host.block(issue, blocker)


def sync(host, board, tasks, statuses=None, stages=None, *, known=None):
    """Mirror open tasks to issues, close checked ones and place their cards."""
    validate(tasks)
    known = host.issues() if known is None else known
    work = active(tasks, known)
    if board is not None and (work or finished(tasks, known)):
        board.load()
    backlog = names(statuses)[BACKLOG]
    for task in work:
        issue = publish(host, task, known)
        if board is not None:
            board.ensure(issue, backlog)
        print(f"{task.key} → #{issue['number']} · {branch(task.key)}", flush=True)
    for task in work:
        link_blockers(host, task, known)
    print(f"{len(work)} open tasks synced")
    reconcile(host, board, tasks, known, statuses, stages)


def lifted(stage, reviews):
    """Return Git's stage, raised to review by an open non-draft review."""
    if RANK[stage] < RANK[REVIEW] and any(
        review["state"] == "open" and not review.get("draft") for review in reviews
    ):
        return REVIEW
    return stage


def moves(labels, current, git_stage, stage):
    """Return whether a card on current moves to stage's name.

    Cards move forward by stage rank, onto an empty or missing status, back
    from Done while the issue is open, or back when Git reopens a merged task.
    """
    target = labels[stage]
    if target == current:
        return False
    shown = rank(labels, current)
    back = current == labels[DONE] or (shown >= RANK[READY] and git_stage in REOPENED)
    return not current or back or RANK[stage] > shown


def settle(board, issue, key, labels):
    """Move a loaded card of a closed or finished task to the done name."""
    if board is not None and board.status(issue) not in (None, labels[DONE]):
        board.move(issue, labels[DONE])
        print(f"{key} → {labels[DONE]}")


def finish(host, board, issue, key, labels):
    """Move the card of a task checked on main to Done, then close its issue."""
    settle(board, issue, key, labels)
    host.close(issue, f"Done on main · Spec Kit task {key}")
    issue["state"] = "closed"
    print(f"{key} → #{issue['number']} closed")


def refer(host, issue, key, reviews):
    """Reference the task issue from each open review."""
    for review in reviews:
        if review["state"] == "open":
            host.refer(review, issue, key)


def place(board, issue, key, git_stage, reviews, labels):
    """Move an open task's card to Git's stage, lifted by reviews."""
    if board is None or board.held(issue):
        return
    current = board.status(issue)
    stage = lifted(git_stage, reviews)
    if moves(labels, current, git_stage, stage):
        board.move(issue, labels[stage])
        print(f"{key} → {labels[stage]}")


def reconcile(host, board, tasks, known, statuses=None, stages=None):
    """Close checked tasks, settle closed issues and place open cards."""
    labels = names(statuses)
    stages = stages or {}
    for task in tasks:
        issue = known.get(task.key)
        if issue is None:
            continue
        if task.done and not closed(issue):
            finish(host, board, issue, task.key, labels)
            continue
        if closed(issue):
            settle(board, issue, task.key, labels)
            continue
        reviews = host.reviews(branch(task.key))
        refer(host, issue, task.key, reviews)
        place(board, issue, task.key, stages.get(task.key, BACKLOG), reviews, labels)
