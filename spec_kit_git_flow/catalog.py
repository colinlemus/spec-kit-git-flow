import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from .tasks import parse

START, END = "<!-- speckit:start -->", "<!-- speckit:end -->"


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


def branch(key):
    return "task/" + key.replace(":", "-")
