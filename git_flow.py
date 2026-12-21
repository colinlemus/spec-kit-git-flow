"""Spec Kit Git Flow commands, run from a consuming project root."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from spec_kit_git_flow.catalog import branch, catalog, validate
from spec_kit_git_flow.config import load, parse
from spec_kit_git_flow.git import Git
from spec_kit_git_flow.github.board import Board
from spec_kit_git_flow.github.client import Client
from spec_kit_git_flow.github.issues import sync as flow_sync
from spec_kit_git_flow.github.setup_board import setup_board
from spec_kit_git_flow.state import DONE, READY, derive, line, summary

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
CONFIG = ".specify/github-flow.json"
VARIABLE = "SPECKIT_PROJECT_NUMBER"
GUIDANCE = """## Spec Kit GitHub Flow

Publish the reviewed spec.md and tasks.md together by PR to main. Keep task IDs
stable within a spec. Name explicit blockers as "depends on T001" or "depends on
002:T001". The owner's sync command on reviewed main owns issue and branch
creation; do not run a second task importer. Use one task branch per open issue
(task/001-T001). Push work for In Progress. Reference the issue with Refs
#number in a non-draft PR for Code Review. Merge means Ready for Testing. Close
the issue for Done only after verification; reopen it if verification fails.
Run sync after a spec PR merges and after pushing, opening, readying, merging or
closing task work; it sets every status from GitHub's current state.
"""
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
)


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
    if "## Spec Kit GitHub Flow" in text:
        print(f"Review the customized Spec Kit GitHub Flow guidance in {filename}.")
        return None
    return text + ("\n" if text.endswith("\n") else "\n\n" if text else "") + GUIDANCE


def setup(root):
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
    if folder.parent != root / "specs" or not folder.is_dir() or folder.is_symlink():
        raise ValueError("Expected an active feature in specs/NNN-name")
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
    if not (root / CONFIG).is_file():
        print(f"No {CONFIG}: sync will skip the board until setup --github runs.")
    print("Preview only. Merge spec.md and tasks.md by PR to main, then run sync.")


def repository(url):
    match = GITHUB.fullmatch(url)
    if not match:
        raise ValueError(
            "Expected a GitHub.com SSH or HTTPS origin without credentials"
        )
    return Client(match[1]).repo


def project_number(text):
    """Parse the committed board configuration."""
    try:
        config = json.loads(text)
    except ValueError:
        config = None
    number = config.get("project") if isinstance(config, dict) else None
    if type(number) is not int or number < 1:
        raise ValueError(f'Expected {{"project": N}} with a positive N in {CONFIG}')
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


def configure(client, root):
    config = root / CONFIG
    if config.is_symlink():
        raise ValueError(f"Refusing linked setup path: {CONFIG}")
    number = (
        project_number(config.read_text(encoding="utf-8")) if config.exists() else None
    )
    migrated = False
    if number is None:
        value = _variable(client)
        if value is not None:
            if not value.isdecimal() or int(value) < 1:
                raise ValueError(
                    "Review the existing project number; refusing to overwrite it"
                )
            number, migrated = int(value), True
    if number is not None:
        Board(client, number, lifecycle=True)
    else:
        number = setup_board(client)
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"project": number}) + "\n", encoding="utf-8")
        print("Updated", CONFIG)
    if not any(
        row["name"].lower() == "speckit" for row in client.pages("/labels?per_page=100")
    ):
        client.rest("POST", "/labels", {"name": "speckit", "color": "1864AB"})
    print(f"Private project: https://github.com/users/{client.owner}/projects/{number}")
    print(f"Review and commit {CONFIG}; sync reads it from main.")
    if migrated:
        print(
            f"Copied {VARIABLE} into {CONFIG}. After it merges you can delete the "
            f"{VARIABLE} variable and SPECKIT_PROJECT_TOKEN secret and disable Actions."
        )


def run_sync(client, specs, number):
    tasks = catalog(specs)
    validate(tasks)
    board = None
    if number is None:
        print(f"Warning: no {CONFIG} on main; skipping board updates.")
    else:
        board = Board(client, number, lifecycle=True)
    flow_sync(client, board, tasks)


def missing_branches(tasks, branches, merged=frozenset()):
    """Return the open, unmerged tasks whose branch is not on the remote."""
    return [
        t
        for t in tasks
        if not t.done and t.key not in merged and branch(t.key) not in branches
    ]


def publish_branches(git, tasks, sha, merged=frozenset()):
    missing = missing_branches(tasks, git.task_branches(), merged)
    for task in missing:
        git.push_branch(branch(task.key), sha)
        print(f"{task.key} → {branch(task.key)}", flush=True)
    print(f"{len(missing)} task branches created at {sha[:12]}")


def github_client(url):
    """Return a client for a GitHub.com remote, or None for any other host."""
    match = GITHUB.fullmatch(url)
    if not match:
        return None
    client = Client(match[1])
    login = client.login()
    if login.lower() != client.owner.lower():
        raise ValueError(
            f"Only the repository owner ({client.owner}) can sync; signed in as {login}"
        )
    return client


def sync(root):
    settings = load(root)
    git = Git(root, settings.remote, settings.main)
    client = github_client(git.url())
    with git.snapshot() as (specs, text, sha):
        if text is not None:
            parse(text)
        tasks = catalog(specs)
        validate(tasks)
        number = None
        if client is not None:
            config = git.show(sha, CONFIG)
            number = project_number(config) if config is not None else None
        print(f"Syncing {settings.remote}/{settings.main} at {sha[:12]}")
        rows = derive(git, tasks, sha)
        publish_branches(git, tasks, sha, {r.key for r in rows if r.status == READY})
        print_status(rows)
        if client is not None:
            run_sync(client, specs, number)


def print_status(rows):
    for row in rows:
        if row.status != DONE:
            print(line(row))
    print(summary(rows))


@contextmanager
def fetched(root):
    """Yield the Git access, validated tasks and commit of freshly fetched main."""
    settings = load(root)
    git = Git(root, settings.remote, settings.main)
    with git.snapshot() as (specs, text, sha):
        if text is not None:
            parse(text)
        tasks = catalog(specs)
        validate(tasks)
        yield git, tasks, sha


def status(root, as_json=False):
    with fetched(root) as (git, tasks, sha):
        rows = derive(git, tasks, sha)
    if as_json:
        print(json.dumps([asdict(row) for row in rows], indent=2))
        return
    print(f"Status of {git.remote}/{git.main} at {sha[:12]}")
    print_status(rows)


def _reviewable(git, tasks, sha, key):
    task = next((t for t in tasks if t.key == key), None)
    if task is None:
        raise ValueError(f"{key} is not a task on {git.main}")
    if task.done:
        raise ValueError(f"{key} is checked on {git.main}; push new commits to reopen")
    name = branch(key)
    tip = git.task_branches().get(name)
    if tip is None:
        raise ValueError(f"{name} does not exist on {git.remote}; run sync")
    if not git.ahead(sha, tip):
        raise ValueError(f"{name} has no commits that are not on {git.main}")
    return tip


def review(root, key):
    if not KEY.fullmatch(key):
        raise ValueError("Expected a task key like 001:T001")
    with fetched(root) as (git, tasks, sha):
        tip = _reviewable(git, tasks, sha, key)
        if git.add_review(tip):
            print(f"{key} → Code Review at {tip[:12]}")
        else:
            print(f"{key} is already in review at {tip[:12]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup").add_argument("--github", action="store_true")
    commands.add_parser("publish")
    commands.add_parser("sync")
    commands.add_parser("status").add_argument("--json", action="store_true")
    commands.add_parser("review").add_argument("key")
    args = parser.parse_args()
    root = Path.cwd()
    try:
        if not (root / ".specify").is_dir() or (root / ".specify").is_symlink():
            raise ValueError("Run from the Spec Kit project root")
        if args.command == "publish":
            publish(root)
            return
        if args.command == "sync":
            sync(root)
            return
        if args.command == "status":
            status(root, as_json=args.json)
            return
        if args.command == "review":
            review(root, args.key)
            return
        if args.command == "setup":
            setup(root)
            if not args.github:
                return
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode:
            raise ValueError("A GitHub origin is required")
        configure(Client(repository(result.stdout.strip())), root)
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
