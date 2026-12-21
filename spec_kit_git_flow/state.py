"""Task status derived from Git alone: main's tasks, task branches, merges and notes."""

import re
from dataclasses import dataclass

from .catalog import branch
from .git import reviewed

DONE = "Done"
REVIEW = "Code Review"
PROGRESS = "In Progress"
READY = "Ready for Testing"
BACKLOG = "Backlog"
STATUSES = (BACKLOG, PROGRESS, REVIEW, READY, DONE)
_NAMED = re.compile(r"(?<![\w-])task/[0-9]{3,}-[A-Z][0-9]{2,}(?![\w-])")


@dataclass(frozen=True)
class Row:
    key: str
    title: str
    status: str
    branch: str
    blocked_by: tuple[str, ...]


def _status(git, task, main, branches, chain, named, notes):
    if task.done:
        return DONE
    name = branch(task.key)
    tip = branches.get(name)
    if tip is not None and git.ahead(main, tip):
        note = notes.get(tip)
        return REVIEW if note and reviewed(git.note(note)) else PROGRESS
    if (tip is not None and tip not in chain) or name in named:
        return READY
    return BACKLOG


def derive(git, tasks, main):
    """Return one Row per task, in catalog order, from the fetched remote state."""
    chain, subjects = git.history(main)
    named = {name for subject in subjects for name in _NAMED.findall(subject)}
    branches = git.task_branches()
    notes = git.notes()
    status = {
        task.key: _status(git, task, main, branches, chain, named, notes)
        for task in tasks
    }
    return [
        Row(
            task.key,
            task.title,
            status[task.key],
            branch(task.key),
            tuple(key for key in task.dependencies if status[key] != DONE),
        )
        for task in tasks
    ]


def line(row):
    text = f"{row.key}  {row.status:<{len(READY)}}  {row.branch}"
    if row.blocked_by:
        text += "  blocked by " + ", ".join(row.blocked_by)
    return text


def summary(rows):
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[row.status] += 1
    return ", ".join(f"{n} {status}" for status, n in counts.items())
