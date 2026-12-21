"""Task status derived from Git alone: main's tasks, task branches, merges and notes."""

import re
from dataclasses import dataclass

from .catalog import branch
from .git import reviewed
from .stages import BACKLOG, DONE, PROGRESS, READY, REVIEW, names
from .tasks import parse

_NAMED = re.compile(r"(?<![\w-])task/[0-9]{3,}-[A-Z][0-9]{2,}(?![\w-])")


@dataclass(frozen=True)
class Row:
    key: str
    title: str
    status: str
    stage: str
    branch: str
    blocked_by: tuple[str, ...]
    checked_on_branch: bool = False


def _stage(git, task, main, branches, chain, named, notes):
    if task.done:
        return DONE
    name = branch(task.key)
    tip = branches.get(name)
    note = notes.get(tip)
    if tip is not None and git.ahead(main, tip):
        return REVIEW if note and reviewed(git.note(note)) else PROGRESS
    if note and name in git.created(note):
        return BACKLOG
    if (tip is not None and tip not in chain) or name in named:
        return READY
    return BACKLOG


def _checked(git, task, tip, cache):
    """Return whether tasks.md at an unmerged task branch tip checks the task."""
    if (tip, task.folder) not in cache:
        try:
            data = git.show(tip, f"specs/{task.folder}/tasks.md")
            found = parse(task.folder, data.decode("utf-8")) if data else []
        except ValueError:
            found = []
        cache[tip, task.folder] = {t.code for t in found if t.done}
    return task.code in cache[tip, task.folder]


def derive(git, tasks, main, statuses=None):
    """Return one Row per task, in catalog order, from the fetched remote state."""
    chain, subjects = git.history(main)
    named = {name for subject in subjects for name in _NAMED.findall(subject)}
    branches = git.task_branches()
    notes = git.notes()
    labels = names(statuses)
    stage = {
        task.key: _stage(git, task, main, branches, chain, named, notes)
        for task in tasks
    }
    cache = {}
    return [
        Row(
            task.key,
            task.title,
            labels[stage[task.key]],
            stage[task.key],
            branch(task.key),
            tuple(key for key in task.dependencies if stage[key] != DONE),
            stage[task.key] in (PROGRESS, REVIEW)
            and _checked(git, task, branches[branch(task.key)], cache),
        )
        for task in tasks
    ]


def line(row, statuses=None):
    width = max(map(len, names(statuses).values()))
    text = f"{row.key}  {row.status:<{width}}  {row.branch}"
    if row.blocked_by:
        text += "  blocked by " + ", ".join(row.blocked_by)
    return text


def warning(row):
    """Return the warning for a task checked on its own unmerged branch, or None."""
    if row.checked_on_branch:
        return (
            f"warning: {row.key} is checked on {row.branch}; "
            "uncheck it there before merging"
        )
    return None


def summary(rows, statuses=None):
    """Count rows per configured name, merging stages that share a name."""
    labels = names(statuses)
    counts = dict.fromkeys(labels.values(), 0)
    for row in rows:
        counts[labels[row.stage]] += 1
    return ", ".join(f"{n} {status}" for status, n in counts.items())
