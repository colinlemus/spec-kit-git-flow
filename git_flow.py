"""Spec Kit Git Flow commands, run from a consuming project root."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from spec_kit_git_flow import gitlab, tracker
from spec_kit_git_flow.batch import (
    built,
    check_commit,
    digest,
    first_breaking,
    ordered,
)
from spec_kit_git_flow.catalog import branch, catalog, validate
from spec_kit_git_flow.config import PATH, Config, load, parse
from spec_kit_git_flow.git import BATCH, Git, Record, batch_branch
from spec_kit_git_flow.github.board import Board, status_options
from spec_kit_git_flow.github.client import Client
from spec_kit_git_flow.github.issues import GitHubBoard, GitHubHost, issues
from spec_kit_git_flow.github.issues import sync as flow_sync
from spec_kit_git_flow.github.setup_board import setup_board
from spec_kit_git_flow.gitlab import board as gitlab_board
from spec_kit_git_flow.gitlab.board import Board as GitLabBoard
from spec_kit_git_flow.gitlab.issues import GitLabHost
from spec_kit_git_flow.stages import DEFAULTS, DONE, READY, REVIEW
from spec_kit_git_flow.state import derive, derive_merged, line, summary, warning
from spec_kit_git_flow.tasks import parse as parse_tasks
from spec_kit_git_flow.workflow import describe, map_statuses

# Digests of every workflow earlier releases installed. Setup removes only these.
RELEASED_WORKFLOWS = {
    "0.1.0": "55e3a75ce0c0d26ab431b3e24caaa3f2e179884f78a6f0e71620174df516b8fe",
    "0.2.0": "e7188ad9900d3ec99b7e77ce660d3350c590774332c1a07eef6adec3ff27c989",
    "0.3.0": "ee6a7b8a4011ce6e88d99c24a830fcc7bc942ed141da0ffc6fe06be0840425f8",
    "002-efficient-sync": "da121e4cd69fc5f41ff8971710c10b436cdb7bf5a2a8777e63d454c14593af2b",
    "003-lean-github-reads": "5e0e4ee980d6412b19274a97561926f3daf3e2c9c690200f24ac15407cb6d0ce",
    "004-bounded-markdown": "d3585fa2ba9d12950c49b30ddcbf010afea54bae24672492110ec707478d6359",
    "006-inactive-board-reads": "7063382788e368d93d7fdb449a23a318e517f881d89c38987c4b78ca1341aa29",
}
WORKFLOW = ".github/workflows/speckit.yml"
LEGACY = ".specify/github-flow.json"
VARIABLE = "SPECKIT_PROJECT_NUMBER"
GUIDANCE_14 = """## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR, MR or merge to main.
Keep task IDs stable within a spec. Name explicit blockers as "depends on T001"
or "depends on 002:T001". Sync on reviewed main owns task branch creation; do
not run a second task importer. Use one task branch per open task
(task/001-T001). Push work for In Progress. Do not check task boxes on task
branches; uncheck any [X] that /speckit-implement adds before merging. For Code
Review, run `/speckit.git-flow.review KEY` or
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY`, or open a
non-draft GitHub PR or GitLab MR with Refs #number when that host is
configured. Merge with a merge commit for Ready for Testing; sync then deletes
the merged task branch, and pushing new commits to it again reopens the task.
Check the task's box on main after verification for Done; sync then closes the
task's issue on a configured host. Done is final: to reopen a Done task,
uncheck its box on main through review and reopen its issue on a host. Run
sync after a spec merges and after task work; run status any time.
"""
GUIDANCE_15 = GUIDANCE_14 + (
    'With "auto_review": true on reviewed main and a configured host, review '
    "opens or reuses the task PR or MR before marking review. The after_implement "
    "hook requests it only for one verified, authorized, clean and pushed task.\n"
)
GUIDANCE_16 = GUIDANCE_15 + (
    "After merging one task or its verified checkbox, use `sync KEY` for that "
    "task only. Use full `sync` for new specs, bulk changes or repair.\n"
)
GUIDANCE = GUIDANCE_16 + (
    'With a "batch" test command on reviewed main, run `batch KEY KEY` to test '
    "several finished tasks once and publish one batch branch. Batch only tasks "
    "the owner names. Merge the batch branch with a merge commit, then "
    "`sync KEY KEY`. After verification, check their boxes on main together and "
    "sync the same keys again.\n"
)
KEY = re.compile(r"[0-9]{3,}:[A-Z][0-9]{2,}")
GITHUB = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?"
)
RELEASED_GUIDANCE = (
    """## Spec Kit GitHub Flow

Publish the reviewed spec.md and tasks.md together by PR to main. Keep task IDs
stable within a spec. Name explicit blockers as "depends on T001" or "depends on
002:T001". The main workflow owns issue and branch creation; do not run a
second task importer. Use one task branch per open issue (task/001-T001).
Push work for In Progress. Reference the issue with Refs #number in a non-draft
PR for Code Review. Merge means Ready for Testing. Close the issue for Done
only after verification; reopen it if verification fails.
""",
    """## Spec Kit GitHub Flow

Publish the reviewed spec.md and tasks.md together by PR to main. Keep task IDs
stable within a spec. Name explicit blockers as "depends on T001" or "depends on
002:T001". The owner's sync command on reviewed main owns issue and branch
creation; do not run a second task importer. Use one task branch per open issue
(task/001-T001). Push work for In Progress. Reference the issue with Refs
#number in a non-draft PR for Code Review. Merge means Ready for Testing. Close
the issue for Done only after verification; reopen it if verification fails.
Run sync after a spec PR merges and after pushing, opening, readying, merging or
closing task work; it sets every status from GitHub's current state.
""",
    """## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR or merge to main. Keep
task IDs stable within a spec. Name explicit blockers as "depends on T001" or
"depends on 002:T001". Sync on reviewed main owns task branch creation; do not
run a second task importer. Use one task branch per open task (task/001-T001).
Push work for In Progress. Run `git_flow.py review KEY`, or open a non-draft PR
with Refs #number when the GitHub host is configured, for Code Review. Merge
with a merge commit for Ready for Testing. Check the task's box on main after
verification for Done. To reopen, push new commits to the task branch. Run sync
after a spec merges and after task work; run status any time.
""",
    """## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR or merge to main. Keep
task IDs stable within a spec. Name explicit blockers as "depends on T001" or
"depends on 002:T001". Sync on reviewed main owns task branch creation; do not
run a second task importer. Use one task branch per open task (task/001-T001).
Push work for In Progress. Do not check task boxes on task branches; uncheck
any [X] that /speckit-implement adds before merging. For Code Review, run
`/speckit.git-flow.review KEY` or
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY`, or open a
non-draft PR with Refs #number when the GitHub host is configured. Merge with a
merge commit for Ready for Testing; new commits on the task branch reopen a
merged task. Check the task's box on main after verification for Done. Done is
final: to reopen a Done task, uncheck its box on main through review. Run sync
after a spec merges and after task work; run status any time.
""",
    """## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR, MR or merge to main.
Keep task IDs stable within a spec. Name explicit blockers as "depends on T001"
or "depends on 002:T001". Sync on reviewed main owns task branch creation; do
not run a second task importer. Use one task branch per open task
(task/001-T001). Push work for In Progress. Do not check task boxes on task
branches; uncheck any [X] that /speckit-implement adds before merging. For Code
Review, run `/speckit.git-flow.review KEY` or
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY`, or open a
non-draft GitHub PR or GitLab MR with Refs #number when that host is
configured. Merge with a merge commit for Ready for Testing; new commits on the
task branch reopen a merged task. Check the task's box on main after
verification for Done; sync then closes the task's issue on a configured host.
Done is final: to reopen a Done task, uncheck its box on main through review
and reopen its issue on a host. Run sync after a spec merges and after task
work; run status any time.
""",
    GUIDANCE_16,
    GUIDANCE_15,
    GUIDANCE_14,
)
HEADINGS = ("## Spec Kit GitHub Flow", "## Spec Kit Git Flow")
SHOWN = 40


def workflow_bytes(content: bytes) -> bytes:
    if content.count(b"\r\n") == content.count(b"\n"):
        return content.replace(b"\r\n", b"\n")
    return content


def _guidance(text, filename):
    """Return the file text with current guidance, or None when unchanged."""
    if GUIDANCE in text:
        return None
    for old in RELEASED_GUIDANCE:
        if old in text:
            return text.replace(old, GUIDANCE, 1)
    if any(heading in text for heading in HEADINGS):
        print(f"Review the customized Spec Kit Git Flow guidance in {filename}.")
        return None
    return text + ("\n" if text.endswith("\n") else "\n\n" if text else "") + GUIDANCE


def _linked(root, filename):
    target = root / filename
    if target.resolve() != target or target.is_symlink():
        raise ValueError(f"Refusing linked setup path: {filename}")
    return target


def _legacy_project(root):
    """Return the project setup moves out of the legacy file, or None."""
    legacy = _linked(root, LEGACY)
    if not legacy.exists():
        return None
    number = project_number(legacy.read_text(encoding="utf-8"))
    _linked(root, PATH)
    current = load(root).github
    if current not in (None, number):
        raise ValueError(
            f"{LEGACY} names project {number} but {PATH} names project {current}; "
            "keep the right one and delete the other"
        )
    return number


def write_host(root, key, value):
    """Merge one host key into git-flow.json, keeping every other key."""
    path = _linked(root, PATH)
    old = path.read_text(encoding="utf-8") if path.exists() else "{}"
    parse(old)
    data = json.loads(old)
    data[key] = value
    text = json.dumps(data, indent=2) + "\n"
    parse(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print("Updated", PATH)


def write_github(root, number):
    """Merge the github key into git-flow.json, keeping every other key."""
    write_host(root, "github", {"project": number})


def _shown(name):
    """Quote a host's name for printing, invisible characters as code points."""
    text = "".join(
        f"<U+{ord(c):04X}>" if unicodedata.category(c)[0] in "CZ" and c != " " else c
        for c in name[:SHOWN]
    )
    if len(name) > SHOWN:
        return f'"{text}…" ({len(name)} characters)'
    return f'"{text}"'


def _invalid(mapping):
    """Return the first mapped name the config would refuse, or None."""
    for stage, name in (mapping or {}).items():
        try:
            parse(json.dumps({"statuses": {stage: name}}))
        except ValueError:
            return name
    return None


def _settings(root):
    """Return the raw git-flow.json object, refusing a linked or invalid file."""
    path = _linked(root, PATH)
    old = path.read_text(encoding="utf-8") if path.exists() else "{}"
    parse(old)
    return json.loads(old)


def _imported(data, columns):
    """Return the mapping and config text for columns, or None to keep the defaults."""
    mapping = map_statuses(columns or [])
    try:
        text = json.dumps({**data, "statuses": mapping}, indent=2) + "\n"
        parse(text)
    except (TypeError, ValueError):
        return None
    if mapping is None or mapping == DEFAULTS:
        return None
    return mapping, text


def import_statuses(root, columns, source):
    """Record a host's column names as statuses once; return True when written."""
    data = _settings(root)
    if "statuses" in data:
        print(f"Statuses are already set in {PATH}; not importing {source}.")
        return False
    imported = _imported(data, columns)
    if imported is None:
        name = _invalid(map_statuses(columns or []))
        reason = (
            f"{source} has no other workflow"
            if name is None
            else f"{source} column {_shown(name)} is not a single-line name "
            "of at most 50 characters"
        )
        print(f"Keeping the default statuses; {reason}.")
        return False
    mapping, text = imported
    path = root / PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"Imported statuses from {source} into {PATH}:")
    for row in describe(mapping):
        print(f"  {row}")
    print("Review and commit them; later runs use these names without the host.")
    return True


def setup(root):
    moved = _legacy_project(root)
    remove = None
    changes = {}
    for filename in (WORKFLOW, "AGENTS.md", ".specify/memory/constitution.md"):
        target = root / filename
        if target.resolve() != target or target.is_symlink():
            raise ValueError(f"Refusing linked setup path: {filename}")
        if not target.exists():
            if filename != WORKFLOW:
                changes[target] = GUIDANCE
            continue
        content = target.read_bytes()
        if filename == WORKFLOW:
            digest = hashlib.sha256(workflow_bytes(content)).hexdigest()
            if digest not in RELEASED_WORKFLOWS.values():
                raise ValueError(
                    f"Review {filename}; it differs from every released Spec Kit "
                    "GitHub Flow workflow. Remove its jobs by hand: sync now runs "
                    "from the CLI."
                )
            remove = target
        else:
            text = _guidance(content.decode("utf-8"), filename)
            if text is not None:
                changes[target] = text
    if remove is not None:
        remove.unlink()
        print("Removed", remove.relative_to(root), "(sync now runs from the CLI)")
    for target, text in changes.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w" if target.exists() else "x", encoding="utf-8") as f:
            f.write(text)
        print("Updated", target.relative_to(root))
    if moved is not None:
        if load(root).github is None:
            write_github(root, moved)
        (root / LEGACY).unlink()
        print(f"Moved project {moved} from {LEGACY} to {PATH}; review and commit both.")
    print("Review the setup changes before merging.")


def publish(root):
    feature = os.environ.get("SPECIFY_FEATURE_DIRECTORY")
    if not feature:
        pointer = root / ".specify/feature.json"
        if not pointer.is_file() or pointer.is_symlink():
            raise ValueError(
                "Set SPECIFY_FEATURE_DIRECTORY or select a feature in Spec Kit"
            )
        config = json.loads(pointer.read_text(encoding="utf-8"))
        feature = config.get("feature_directory") if isinstance(config, dict) else None
    if not isinstance(feature, str) or not feature:
        raise ValueError("Missing feature_directory")
    folder = root / feature
    if (
        folder.is_symlink()
        or not folder.is_dir()
        or folder.resolve().parent != (root / "specs").resolve()
    ):
        raise ValueError("Expected an active feature in specs/NNN-name")
    folder = folder.resolve()
    tasks = catalog(root / "specs")
    validate(tasks)
    selected = [t for t in tasks if t.folder == folder.name]
    if not selected:
        raise ValueError("Active feature has no task checkboxes")
    active = [t for t in selected if not t.done]
    print(f"{folder.name}: {len(active)} open, {len(selected) - len(active)} checked")
    for task in active:
        blockers = ", ".join(task.dependencies) or "none"
        print(f"{task.key} → {branch(task.key)}; dependencies: {blockers}")
    if load(root).github is None and not (root / LEGACY).is_file():
        print(f"No github key in {PATH}: sync will create task branches with Git only.")
    print("Preview only. Merge spec.md and tasks.md by PR to main, then run sync.")


def repository(url):
    match = GITHUB.fullmatch(url)
    if not match:
        raise ValueError(
            "Expected a GitHub.com SSH or HTTPS remote without credentials "
            "for the github host"
        )
    return Client(match[1]).repo


def project_number(text):
    """Parse the legacy board configuration."""
    try:
        config = json.loads(text)
    except ValueError:
        config = None
    number = config.get("project") if isinstance(config, dict) else None
    if type(number) is not int or number < 1:
        raise ValueError(f'Expected {{"project": N}} with a positive N in {LEGACY}')
    return number


def _variable(client):
    page = 1
    while True:
        variables = client.rest("GET", f"/actions/variables?per_page=100&page={page}")[
            "variables"
        ]
        number = next((v["value"] for v in variables if v["name"] == VARIABLE), None)
        if number is not None or len(variables) < 100:
            return number
        page += 1


def _project_option(text):
    """Parse --project as a positive project number."""
    if not (text.isascii() and text.isdecimal()) or int(text) < 1:
        raise argparse.ArgumentTypeError("expected a positive project number")
    return int(text)


def _board_option(text):
    """Parse --board as a positive GitLab board ID."""
    if not (text.isascii() and text.isdecimal()) or int(text) < 1:
        raise argparse.ArgumentTypeError("expected a positive board ID")
    return int(text)


def configure(client, root, project=None):
    path = _linked(root, PATH)
    config = load(root)
    if config.gitlab is not None:
        raise ValueError(
            f"Configure one host: {PATH} names GitLab board {config.gitlab}; "
            "remove the gitlab key by hand to switch hosts"
        )
    number = config.github
    configured = number is not None
    migrated = False
    if project is not None:
        if configured and number != project:
            raise ValueError(
                f"{PATH} names project {number}; refusing to switch to project "
                f"{project}. Edit {PATH} by hand to change boards"
            )
        number = project
    elif number is None:
        value = _variable(client)
        if value is not None:
            if not value.isdecimal() or int(value) < 1:
                raise ValueError(
                    "Review the existing project number; refusing to overwrite it"
                )
            number, migrated = int(value), True
    if number is None:
        number = setup_board(client, config.statuses)
    statuses, columns = config.statuses, None
    if "statuses" not in json.loads(
        path.read_text(encoding="utf-8") if path.exists() else "{}"
    ):
        columns = status_options(client, number)
        imported = _imported({}, columns)
        if imported is not None:
            statuses = imported[0]
    Board(client, number, lifecycle=True, statuses=statuses)
    if not configured:
        write_github(root, number)
    if columns is not None:
        import_statuses(root, columns, f"GitHub project #{number}")
    if not any(
        row["name"].lower() == "speckit" for row in client.pages("/labels?per_page=100")
    ):
        client.rest("POST", "/labels", {"name": "speckit", "color": "1864AB"})
    print(f"Private project: https://github.com/users/{client.owner}/projects/{number}")
    print(f"Review and commit {PATH}; sync reads it from main.")
    if migrated:
        print(
            f"Copied {VARIABLE} into {PATH}. After it merges you can delete the "
            f"{VARIABLE} variable and SPECKIT_PROJECT_TOKEN secret and disable Actions."
        )


def configure_gitlab(client, root, board=None):
    """Set up the GitLab board, record it and import its statuses once."""
    data = _settings(root)
    config = load(root)
    if config.github is not None:
        raise ValueError(
            f"Configure one host: {PATH} names GitHub project {config.github}; "
            "remove the github key by hand to switch hosts"
        )
    number = config.gitlab
    configured = number is not None
    if board is not None and configured and number != board:
        raise ValueError(
            f"{PATH} names GitLab board {number}; refusing to switch to board "
            f"{board}. Edit {PATH} by hand to change boards"
        )
    client.require_maintainer()
    if not configured:
        number = gitlab_board.setup_board(client, config.statuses, board)
    statuses, columns = config.statuses, None
    if "statuses" not in data:
        columns = gitlab_board.columns(client, number)
        imported = _imported({}, columns)
        if imported is not None:
            statuses = imported[0]
    gitlab_board.Board(client, number, statuses).load()
    if not configured:
        write_host(root, "gitlab", {"board": number})
    if columns is not None:
        import_statuses(root, columns, f"GitLab board #{number}")
    if not any(
        isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and row["name"].casefold() == "speckit"
        for row in client.pages("labels")
    ):
        client.post("labels", {"name": "speckit", "color": "#1864AB"})
    print(f"GitLab board #{number}")
    print(f"Review and commit {PATH}; sync reads it from main.")


def missing_branches(tasks, branches, exclude=()):
    """Return the open tasks whose branch is not on the remote."""
    return [
        t
        for t in tasks
        if not t.done and t.key not in exclude and branch(t.key) not in branches
    ]


def publish_branches(git, tasks, sha, exclude=()):
    missing = missing_branches(tasks, git.task_branches(), exclude)
    if missing:
        git.record_created(sha, [branch(task.key) for task in missing])
    for task in missing:
        git.push_branch(branch(task.key), sha)
        print(f"{task.key} → {branch(task.key)}", flush=True)
    print(f"{len(missing)} task branches created at {sha[:12]}")


def _delete(git, label, name, tip):
    """Delete one merged branch under a lease; warn and return False if refused."""
    if git.delete_branch(name, tip):
        print(f"{label} deleted (merged)", flush=True)
        return True
    print(
        f"warning: could not delete {name}; it changed on {git.remote} "
        "or was refused. The next sync tries again.",
        file=sys.stderr,
        flush=True,
    )
    return False


def delete_merged(git, merged):
    """Delete each merged task branch under a lease; warn about refused ones."""
    deleted = 0
    for key, name, tip in merged:
        deleted += _delete(git, f"{key} → {name}", name, tip)
    print(f"{deleted} merged task branches deleted")


def finish_batches(git, tasks, sha, keys=None):
    """Delete landed batch branches; warn when main got other content than tested.

    With keys, only batches holding one of them are checked, and a branch goes
    only when the keys cover its whole batch. Without keys, a batch is checked
    until its branch is gone and all its tasks are Done.
    """
    unfinished = {branch(task.key) for task in tasks if not task.done}
    wanted = unfinished if keys is None else {branch(key) for key in keys}
    branches = git.batch_branches()
    for commit, record in git.records(sha).items():
        name = batch_branch(commit)
        tip = branches.get(name)
        if wanted.isdisjoint(record.tips) and (keys is not None or tip is None):
            continue
        merge = git.landing(commit, sha)
        if git.tree(merge) != git.tree(commit):
            print(
                f"warning: merge {merge[:12]} does not contain exactly the content "
                f"tested as {name}; test {git.main} before checking its tasks",
                file=sys.stderr,
                flush=True,
            )
        covered = keys is None or wanted.issuperset(record.tips)
        if tip is not None and covered and not git.ahead(sha, tip):
            _delete(git, name, name, tip)


def github_client(url):
    """Return the owner's client for the GitHub.com remote."""
    client = Client(repository(url))
    login = client.login()
    if login.lower() != client.owner.lower():
        raise ValueError(
            f"Only the repository owner ({client.owner}) can sync or set up the "
            f"GitHub host; signed in as {login}"
        )
    return client


def github_project(git, sha, number):
    """Return main's github project, falling back to the legacy file."""
    if number is not None:
        return number
    legacy = git.show(sha, LEGACY)
    if legacy is None:
        return None
    number = project_number(legacy)
    print(f"Warning: {LEGACY} is deprecated; run setup to move it into {PATH}.")
    return number


def gitlab_host(url):
    """Return a Maintainer's client for the GitLab remote."""
    host, path = gitlab.project(url)
    client = gitlab.Client(host, path)
    client.require_maintainer()
    return client


def _catalog(specs, reviewed):
    tasks = catalog(specs)
    validate(tasks)
    if reviewed.legacy_actions_issues.keys() - {task.key for task in tasks}:
        raise ValueError("Unknown task in legacy_actions_issues on reviewed main")
    return tasks


def _github(git, reviewed):
    client = github_client(git.url())
    if reviewed.legacy_actions_issues:
        client.legacy_actions_issues = reviewed.legacy_actions_issues
    return client


def _merged_task(git, tasks, sha, statuses, key):
    task = next((t for t in tasks if t.key == key), None)
    if task is None:
        raise ValueError(f"{key} is not a task on {git.main}")
    (row,), branches = derive_merged(git, tasks, sha, statuses, key=key)
    if row.stage not in (READY, DONE):
        raise ValueError(f"{key} is not merged or checked on {git.main}")
    return task, row, branches


def _selected(git, tasks, sha, reviewed, keys):
    """Return the tasks, rows and deletable branches of keys; refuse any bad one."""
    statuses = reviewed.statuses
    selected, rows, merged = [], [], []
    for key in keys:
        task, row, branches = _merged_task(git, tasks, sha, statuses, key)
        if reviewed.gitlab and row.stage == READY and row.status == statuses[DONE]:
            raise ValueError("GitLab needs distinct ready and done statuses")
        selected.append(task)
        rows.append(row)
        merged.extend(branches)
    return selected, rows, merged


def _reconcile_selected(host, client, board, main, known, statuses, selected, rows):
    """Update only the selected tasks' issues and cards, once every one exists."""
    for task in selected:
        if task.key not in known:
            raise ValueError(f"{task.key} needs an existing task issue; run full sync")
    if host is None:
        host = GitHubHost(client, main)
        for task in selected:
            board.load_item(known[task.key]["node"])
        board = GitHubBoard(board)
    stages = {row.key: row.stage for row in rows}
    tracker.reconcile(host, board, selected, known, statuses, stages)


def _check_keys(keys):
    """Refuse malformed or repeated task keys."""
    for number, key in enumerate(keys):
        if not KEY.fullmatch(key):
            raise ValueError("Expected a task key like 001:T001")
        if key in keys[:number]:
            raise ValueError(f"Repeated task key {key}")


def sync(root, key=None, *more):
    keys = [key, *more] if more or key is not None else []
    _check_keys(keys)
    settings = load(root)
    git = Git(root, settings.remote, settings.main)
    with git.snapshot() as (specs, text, sha):
        reviewed = parse(text) if text is not None else Config()
        number, statuses = reviewed.github, reviewed.statuses
        tasks = _catalog(specs, reviewed)
        if keys:
            selected, rows, branches = _selected(git, tasks, sha, reviewed, keys)
        client = board = known = host = None
        if reviewed.gitlab is not None:
            client = gitlab_host(git.url())
            board = GitLabBoard(client, reviewed.gitlab, statuses)
            board.load()
            host = GitLabHost(client, settings.main)
            known = host.issues()
        else:
            number = github_project(git, sha, number)
            if number is not None:
                client = _github(git, reviewed)
                board = Board(client, number, lifecycle=True, statuses=statuses)
                known = issues(client)
        if keys:
            if known is not None:
                _reconcile_selected(
                    host, client, board, git.main, known, statuses, selected, rows
                )
            delete_merged(git, branches)
            finish_batches(git, tasks, sha, keys)
            for row in rows:
                print(f"Synced {row.key} at {sha} · Git: {row.status}")
            return
        closed = {k for k, issue in (known or {}).items() if issue["state"] == "closed"}
        print(f"Syncing {settings.remote}/{settings.main} at {sha[:12]}")
        rows, branches = derive_merged(git, tasks, sha, statuses)
        merged = {row.key for row in rows if row.stage == READY}
        publish_branches(git, tasks, sha, closed | merged)
        print_status(rows, statuses)
        delete_merged(git, branches)
        finish_batches(git, tasks, sha)
        stages = {row.key: row.stage for row in rows}
        if host is not None:
            tracker.sync(host, board, tasks, statuses, stages, known=known)
        elif client is not None:
            flow_sync(
                client,
                board,
                tasks,
                known,
                statuses=statuses,
                stages=stages,
                main=settings.main,
            )


def print_status(rows, statuses=None):
    for row in rows:
        if row.stage != DONE:
            print(line(row, statuses))
    print(summary(rows, statuses))
    for row in rows:
        if text := warning(row):
            print(text)


@contextmanager
def fetched(root):
    """Yield the Git access, validated tasks, commit and statuses of fetched main."""
    settings = load(root)
    git = Git(root, settings.remote, settings.main)
    with git.snapshot() as (specs, text, sha):
        reviewed = parse(text) if text is not None else Config()
        tasks = _catalog(specs, reviewed)
        yield git, tasks, sha, reviewed


def status(root, as_json=False):
    with fetched(root) as (git, tasks, sha, reviewed):
        statuses = reviewed.statuses
        rows = derive(git, tasks, sha, statuses)
    if as_json:
        print(json.dumps([asdict(row) for row in rows], indent=2))
        return
    print(f"Status of {git.remote}/{git.main} at {sha[:12]}")
    print_status(rows, statuses)


def _reviewable(git, tasks, sha, key):
    task = next((t for t in tasks if t.key == key), None)
    if task is None:
        raise ValueError(f"{key} is not a task on {git.main}")
    if task.done:
        raise ValueError(
            f"{key} is checked on {git.main} and Done is final; to reopen it, "
            f"uncheck its box on {git.main} through review"
        )
    name = branch(key)
    tip = git.task_branches().get(name)
    if tip is None:
        raise ValueError(f"{name} does not exist on {git.remote}; run sync")
    if not git.ahead(sha, tip):
        raise ValueError(
            f"{name} has no commits that are not on {git.main}; "
            "push your task branch first"
        )
    return task, tip


def _review_host(git, reviewed):
    """Return the configured host after checking the operator's access, or None."""
    if reviewed.github is not None:
        return GitHubHost(_github(git, reviewed), git.main)
    if reviewed.gitlab is not None:
        return GitLabHost(gitlab_host(git.url()), git.main)
    return None


def _host_review(git, tasks, task, tip, reviewed, implemented):
    ref = branch(task.key)
    if implemented:
        git.require_implemented(ref, tip)
    done = {t.key for t in tasks if t.done}
    pending = [k for k in task.dependencies if k not in done]
    if pending:
        raise ValueError(f"{task.key} is blocked by {', '.join(pending)}")
    data = git.show(tip, f"specs/{task.folder}/tasks.md")
    if not data:
        raise ValueError(f"Missing task checklist on {ref}")
    entries = parse_tasks(task.folder, data.decode("utf-8"))
    if not any(t.key == task.key and not t.done for t in entries):
        raise ValueError(f"{task.key} missing or checked on {ref}")
    host = _review_host(git, reviewed)
    git.require_current_tip(ref, tip)
    number = tracker.ensure_review(host, task, tip)
    git.require_current_tip(ref, tip)
    print(f"{task.key} → review #{number}")


def review(root, key, implemented=False):
    if not KEY.fullmatch(key):
        raise ValueError("Expected a task key like 001:T001")
    with fetched(root) as (git, tasks, sha, reviewed):
        hosted = reviewed.auto_review and (
            reviewed.github is not None or reviewed.gitlab is not None
        )
        if implemented and not hosted:
            print("Automatic hosted review is not enabled on reviewed main")
            return
        task, tip = _reviewable(git, tasks, sha, key)
        if hosted:
            _host_review(git, tasks, task, tip, reviewed, implemented)
        statuses = reviewed.statuses
        if git.add_review(tip):
            print(f"{key} → {statuses[REVIEW]} at {tip[:12]}")
        else:
            print(f"{key} is already in review at {tip[:12]}")


def _batch_tips(git, tasks, sha, keys):
    """Return each task's branch and pushed tip in merge order, or refuse them all."""
    done = {task.key for task in tasks if task.done}
    selected, pushed = [], {}
    for key in keys:
        task, pushed[key] = _reviewable(git, tasks, sha, key)
        pending = [k for k in task.dependencies if k not in done and k not in keys]
        if pending:
            raise ValueError(
                f"{key} is blocked by {', '.join(pending)}; a blocker must be Done "
                "or in the same batch"
            )
        selected.append(task)
    branches = git.task_branches()
    others = {branch(t.key) for t in tasks if not t.done and t.key not in keys}
    tips = {branch(task.key): pushed[task.key] for task in ordered(selected)}
    for name, tip in tips.items():
        work = git.commits(tip, sha)
        held = sorted(other for other in others if branches.get(other) in work)
        if held:
            raise ValueError(
                f"{name} contains {', '.join(held)}, which is open and not in the batch"
            )
    return tips


def _without(git, tasks, sha, keys, tips, culprit):
    """Return keys without the culprit and every task that needs or contains it."""
    needs = {task.key: set(task.dependencies) for task in tasks if task.key in keys}
    for key in keys:
        work = git.commits(tips[branch(key)], sha)
        needs[key].update(k for k in keys if k != key and tips[branch(k)] in work)
    dropped = {culprit}
    while more := {k for k in keys if k not in dropped and needs[k] & dropped}:
        dropped |= more
    return [key for key in keys if key not in dropped]


def _failed(git, settings, tasks, sha, keys, tips, commit, reason, isolate):
    """Return the error for a failed batch, naming the breaking task if asked."""
    if not isolate:
        hint = ". Add --isolate to find the task that breaks it"
        return f"{reason}; nothing was published{hint if len(keys) > 1 else ''}"
    print(f"The batch failed: {reason}. Looking for the task", flush=True)
    name = first_breaking(git, settings, commit, sha, tips)
    culprit = next(key for key in keys if branch(key) == name)
    text = (
        f"{reason}; nothing was published. {culprit} is the first task that breaks it"
    )
    rest = _without(git, tasks, sha, keys, tips, culprit)
    if not rest:
        return text
    return f"{text}. To test the rest without it: batch {' '.join(rest)}"


def _require_same_boxes(git, tasks, commit):
    """Refuse a batch whose tasks.md files check or uncheck a task."""
    with git.specs(commit, "the batch") as specs:
        merged = catalog(specs)
        validate(merged)
    before = {task.key for task in tasks if task.done}
    changed = sorted(before ^ {task.key for task in merged if task.done})
    if changed:
        raise ValueError(
            f"The batch changes the checkbox of {', '.join(changed)}; "
            "restore it on the task branch"
        )


def _require_unmoved(git, sha, tips):
    """Fetch again and refuse to publish if main or a task tip moved."""
    current = {git.main: git.fetch(), **git.task_branches()}
    for name, tip in {git.main: sha, **tips}.items():
        if current.get(name) != tip:
            raise ValueError(f"{name} moved; nothing was published. Rerun batch")


def _stale(git, sha, name, commit, record):
    """Return what moved since a batch was published, or None."""
    if git.batch_branches().get(name) != commit:
        return name
    if git.resolve(f"{commit}~{len(record.tips)}") != sha:
        return git.main
    current = git.task_branches()
    return next((n for n, tip in record.tips.items() if current.get(n) != tip), None)


def _refuse_overlap(git, sha, tips, commit):
    """Refuse tasks that another unmerged batch already holds."""
    for name, (other, record) in git.live_batches(sha).items():
        shared = [task for task in tips if task in record.tips]
        if other == commit or not shared:
            continue
        moved = _stale(git, sha, name, other, record)
        state = f"stale because {moved} moved" if moved else "up to date"
        advice = "" if moved else "merge it, or "
        raise ValueError(
            f"{', '.join(shared)} is already in the unmerged {name}, which is {state}; "
            f"{advice}discard it with batch --discard {name}. Nothing was published"
        )


def _publish_batch(git, commit, tips, tested):
    """Publish the record and the batch branch, if missing, and return its name."""
    name = batch_branch(commit)
    existing = git.batch_branches().get(name)
    if existing not in (None, commit):
        raise ValueError(
            f"{name} already exists at another commit; nothing was published"
        )
    git.record_batch(commit, tips, tested)
    if existing is None:
        git.push_branch(name, commit)
    return name


def batch(root, *keys, isolate=False):
    """Test several finished tasks once as one commit and publish it for review."""
    if not keys:
        raise ValueError("Expected a task key like 001:T001")
    _check_keys(keys)
    with fetched(root) as (git, tasks, sha, reviewed):
        settings = reviewed.batch
        if settings is None:
            raise ValueError(f"No batch.test on reviewed {git.main}; add it to {PATH}")
        if len(keys) > settings.limit:
            raise ValueError(f"A batch may hold at most {settings.limit} tasks")
        tips = _batch_tips(git, tasks, sha, keys)
        host = _review_host(git, reviewed)
        if host is not None:
            tracker.open_issues(host, keys)
        with built(git, sha, tips) as commit:
            _require_same_boxes(git, tasks, commit)
            _refuse_overlap(git, sha, tips, commit)
            if host is not None:
                tracker.reusable_review(host, batch_branch(commit), commit)
            tested = digest(settings)
            print(
                f"Batch {commit[:12]} on {git.main} {sha[:12]}: {', '.join(tips)}",
                flush=True,
            )
            if git.records().get(commit) == Record(tips, tested):
                print("Already tested with these settings; not testing again")
            elif reason := check_commit(git, settings, commit, sha):
                raise ValueError(
                    _failed(
                        git, settings, tasks, sha, keys, tips, commit, reason, isolate
                    )
                )
            _require_unmoved(git, sha, tips)
            _refuse_overlap(git, sha, tips, commit)
            issues = None if host is None else tracker.open_issues(host, keys)
            name = _publish_batch(git, commit, tips, tested)
            if host is not None:
                number = tracker.ensure_batch_review(host, name, commit, sha, issues)
                print(f"{name} → review #{number}")
            for tip in tips.values():
                git.add_review(tip)
    print(f"{name} → {reviewed.statuses[REVIEW]}, tested on {git.main} {sha[:12]}")
    if host is None:
        print(
            f"After review, on an up-to-date {git.main}: git fetch {git.remote} && "
            f"git merge --no-ff {git.remote}/{name}"
        )
    else:
        print("After review, a person merges it on the host with a merge commit.")
    print(
        f"If {git.main} has moved since the test, discard the batch with "
        f"batch --discard {name}, then run batch again."
    )


def discard(root, name):
    """Delete one batch branch, unless work would be lost with it."""
    if not BATCH.fullmatch(name):
        raise ValueError("Expected a batch branch like batch/0123456789ab")
    settings = load(root)
    git = Git(root, settings.remote, settings.main)
    sha = git.fetch()
    tip = git.batch_branches().get(name)
    if tip is None:
        raise ValueError(f"{name} does not exist on {git.remote}")
    records = git.records().items()
    found = next(((c, r) for c, r in records if batch_branch(c) == name), None)
    if found is None:
        raise ValueError(f"{name} has no batch record; nothing was deleted")
    commit, record = found
    lost = git.commits(tip, sha, *git.task_branches().values())
    lost -= git.batch_merges(commit, record.tips)
    if lost:
        what = "commit that exists" if len(lost) == 1 else "commits that exist"
        raise ValueError(
            f"{name} holds {len(lost)} {what} nowhere else; push that work to its "
            "task branch first. Nothing was deleted"
        )
    if not git.delete_branch(name, tip):
        raise ValueError(
            f"Could not delete {name}; it changed on {git.remote} or was refused. "
            "Nothing was deleted"
        )
    print(f"{name} deleted; its tasks can be batched again")
    print("An open PR or MR for it is left for a person to close.")


def parser():
    """Return the command-line parser."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup_command = commands.add_parser(
        "setup",
        help="add the guidance; optionally configure the GitHub or GitLab host",
    )
    hosts = setup_command.add_mutually_exclusive_group()
    hosts.add_argument(
        "--github",
        action="store_true",
        help="create or adopt the owner's private GitHub project board",
    )
    hosts.add_argument(
        "--gitlab",
        action="store_true",
        help="create or adopt the project's GitLab issue board and import its "
        "statuses once, via glab",
    )
    setup_command.add_argument(
        "--project",
        type=_project_option,
        metavar="N",
        help="adopt the existing private GitHub project N (needs --github)",
    )
    setup_command.add_argument(
        "--board",
        type=_board_option,
        metavar="ID",
        help="adopt the existing GitLab board ID (needs --gitlab)",
    )
    commands.add_parser(
        "publish", help="preview the active feature's tasks and branches offline"
    )
    commands.add_parser(
        "sync", help="sync finished tasks by key, or publish and reconcile everything"
    ).add_argument(
        "key", nargs="*", help="merged or checked tasks, e.g. 001:T001 001:T002"
    )
    combine = commands.add_parser(
        "batch", help="test several finished tasks once and publish them together"
    )
    combine.add_argument(
        "key", nargs="*", help="pushed tasks, e.g. 001:T001 001:T002"
    )
    combine.add_argument(
        "--isolate",
        action="store_true",
        help="after a failed test, retest smaller groups to name the breaking task",
    )
    combine.add_argument(
        "--discard",
        metavar="BRANCH",
        help="delete this unmerged batch branch, e.g. batch/0123456789ab",
    )
    commands.add_parser(
        "status", help="report each open task's status from the remote"
    ).add_argument("--json", action="store_true", help="print every task as JSON")
    request = commands.add_parser(
        "review", help="request Code Review for a pushed task tip"
    )
    request.add_argument("key", help="task key such as 001:T001")
    request.add_argument(
        "--implemented", action="store_true",
        help="after implementation, require hosted opt-in and a clean matching checkout",
    )
    return parser


def main():
    command_line = parser()
    args = command_line.parse_args()
    if getattr(args, "project", None) is not None and not args.github:
        command_line.error("--project needs --github")
    if getattr(args, "board", None) is not None and not args.gitlab:
        command_line.error("--board needs --gitlab")
    if args.command == "batch":
        if args.discard is None and not args.key:
            command_line.error("batch requires task keys or --discard BRANCH")
        if args.discard is not None and (args.key or args.isolate):
            command_line.error("--discard takes no task keys or --isolate")
    root = Path.cwd()
    try:
        if not (root / ".specify").is_dir() or (root / ".specify").is_symlink():
            raise ValueError("Run from the Spec Kit project root")
        if args.command == "publish":
            publish(root)
            return
        if args.command == "sync":
            if not args.key and len(sys.argv) != 2:
                command_line.error("sync requires task keys or no arguments")
            sync(root, *(args.key or [None]))
            return
        if args.command == "batch":
            if args.discard is None:
                batch(root, *args.key, isolate=args.isolate)
            else:
                discard(root, args.discard)
            return
        if args.command == "status":
            status(root, as_json=args.json)
            return
        if args.command == "review":
            review(root, args.key, implemented=args.implemented)
            return
        client = None
        if args.github:
            client = github_client(Git(root, load(root).remote).url())
        if args.gitlab:
            client = gitlab.Client(*gitlab.project(Git(root, load(root).remote).url()))
            client.require_maintainer()
        setup(root)
        if args.github:
            configure(client, root, project=args.project)
        if args.gitlab:
            configure_gitlab(client, root, board=args.board)
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        command_line.exit(1, f"error: {e}\n")


if __name__ == "__main__":
    main()
