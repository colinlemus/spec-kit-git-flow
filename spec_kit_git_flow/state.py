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


def _merged(git, task, stage, main, branches, named):
    """Return whether deleting the task's branch loses no work and keeps its stage.

    Every commit on the branch must be on main, and the task must be Done, or
    Ready through a merge subject on main or a landed batch record that names
    the branch.
    """
    name = branch(task.key)
    tip = branches.get(name)
    if tip is None or not (stage == DONE or (stage == READY and name in named)):
        return False
    return not git.ahead(main, tip)


def derive(git, tasks, main, statuses=None):
    """Return one Row per task, in catalog order, from the fetched remote state."""
    return derive_merged(git, tasks, main, statuses)[0]


def derive_merged(git, tasks, main, statuses=None, *, key=None):
    """Return derive's rows and the merged task branches sync may delete.

    The branches are (key, branch, fetched tip) tuples, in catalog order.
    """
    done = {task.key for task in tasks if task.done}
    if key is not None:
        tasks = [task for task in tasks if task.key == key]
    chain, subjects = git.history(main)
    named = {name for subject in subjects for name in _NAMED.findall(subject)}
    named.update(name for record in git.records(main).values() for name in record.tips)
    branches = git.task_branches()
    notes = git.notes()
    labels = names(statuses)
    stage = {
        task.key: _stage(git, task, main, branches, chain, named, notes)
        for task in tasks
    }
    merged = [
        (task.key, branch(task.key), branches[branch(task.key)])
        for task in tasks
        if _merged(git, task, stage[task.key], main, branches, named)
    ]
    cache = {}
    rows = [
        Row(
            task.key,
            task.title,
            labels[stage[task.key]],
            stage[task.key],
            branch(task.key),
            tuple(dep for dep in task.dependencies if dep not in done),
            stage[task.key] in (PROGRESS, REVIEW)
            and _checked(git, task, branches[branch(task.key)], cache),
        )
        for task in tasks
    ]
    return rows, merged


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
