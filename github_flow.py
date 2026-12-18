"""Spec Kit GitHub Flow commands, run from a consuming project root."""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from spec_kit_github_flow.board import Board
from spec_kit_github_flow.client import Client
from spec_kit_github_flow.flow import branch, catalog, validate
from spec_kit_github_flow.setup_board import setup_board

ACTION = "4c02ac41b9fce8a6df91e7613d301346cbe06bd2"
RELEASED_WORKFLOWS = {
    "0.1.0": "55e3a75ce0c0d26ab431b3e24caaa3f2e179884f78a6f0e71620174df516b8fe",
    "0.2.0": "e7188ad9900d3ec99b7e77ce660d3350c590774332c1a07eef6adec3ff27c989",
    "0.3.0": "ee6a7b8a4011ce6e88d99c24a830fcc7bc942ed141da0ffc6fe06be0840425f8",
    "002-efficient-sync": "da121e4cd69fc5f41ff8971710c10b436cdb7bf5a2a8777e63d454c14593af2b",
    "003-lean-github-reads": "5e0e4ee980d6412b19274a97561926f3daf3e2c9c690200f24ac15407cb6d0ce",
    "004-bounded-markdown": "d3585fa2ba9d12950c49b30ddcbf010afea54bae24672492110ec707478d6359",
}
WORKFLOW = ".github/workflows/speckit.yml"
VARIABLE = "SPECKIT_PROJECT_NUMBER"
GUIDANCE = """## Spec Kit GitHub Flow

Publish the reviewed spec.md and tasks.md together by PR to main. Keep task IDs
stable within a spec. Name explicit blockers as "depends on T001" or "depends on
002:T001". The main workflow owns issue and branch creation; do not run a
second task importer. Use one task branch per open issue (task/001-T001).
Push work for In Progress. Reference the issue with Refs #number in a non-draft
PR for Code Review. Merge means Ready for Testing. Close the issue for Done
only after verification; reopen it if verification fails.
"""


def workflow():
    template = Path(__file__).with_name("example.yml").read_text(encoding="utf-8")
    if template.count("REPLACE_WITH_REVIEWED_COMMIT_SHA") != 1:
        raise ValueError("Expected one action pin in the workflow template")
    return template.replace("REPLACE_WITH_REVIEWED_COMMIT_SHA", ACTION)


def workflow_bytes(content: bytes) -> bytes:
    if content.count(b"\r\n") == content.count(b"\n"):
        return content.replace(b"\r\n", b"\n")
    return content


def setup(root):
    changes = {}
    for filename in (WORKFLOW, "AGENTS.md", ".specify/memory/constitution.md"):
        target = root / filename
        if target.resolve() != target or target.is_symlink():
            raise ValueError(f"Refusing linked setup path: {filename}")
        content = target.read_bytes() if target.exists() else b""
        if filename == WORKFLOW:
            old = workflow_bytes(content)
            digest = hashlib.sha256(old).hexdigest()
            if not target.exists() or digest in RELEASED_WORKFLOWS.values():
                changes[target] = workflow()
            elif old != workflow().encode():
                raise ValueError(
                    f"Review existing {filename}; it differs from the pinned workflow"
                )
        elif "## Spec Kit GitHub Flow" not in content.decode("utf-8"):
            changes[target] = (
                "\n" if content.endswith(b"\n") else "\n\n" if content else ""
            ) + GUIDANCE
    for target, text in changes.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = "x"
        if target.exists():
            mode = "w" if target == root / WORKFLOW else "a"
        newline = "\n" if target == root / WORKFLOW else None
        with target.open(mode, encoding="utf-8", newline=newline) as f:
            f.write(text)
        print("Updated", target.relative_to(root))
    print("Review the workflow and guidance before merging.")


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
    if not (root / WORKFLOW).is_file():
        print("Run Spec Kit GitHub Flow setup before publishing.")
    print(
        "Preview only. Publish spec.md and tasks.md by PR to main to trigger GitHub sync."
    )


def repository(url):
    match = re.fullmatch(
        r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?",
        url,
    )
    if not match:
        raise ValueError(
            "Expected a GitHub.com SSH or HTTPS origin without credentials"
        )
    return Client(match[1]).repo


def configure(client):
    page = 1
    while True:
        variables = client.rest("GET", f"/actions/variables?per_page=100&page={page}")[
            "variables"
        ]
        number = next((v["value"] for v in variables if v["name"] == VARIABLE), None)
        if number is not None or len(variables) < 100:
            break
        page += 1
    if number is not None:
        if not number.isdecimal() or int(number) < 1:
            raise ValueError(
                "Review the existing project number; refusing to overwrite it"
            )
        Board(client, int(number), lifecycle=True)
    else:
        number = str(setup_board(client))
        client.rest("POST", "/actions/variables", {"name": VARIABLE, "value": number})
    if not any(
        row["name"].lower() == "speckit" for row in client.pages("/labels?per_page=100")
    ):
        client.rest("POST", "/labels", {"name": "speckit", "color": "1864AB"})
    print(f"Private project: https://github.com/users/{client.owner}/projects/{number}")
    print("Set SPECKIT_PROJECT_TOKEN in repository Actions secrets for board updates.")


def dispatch(root, client):
    installed = workflow().encode()
    if workflow_bytes((root / WORKFLOW).read_bytes()) != installed:
        raise ValueError("Review local workflow before requesting sync")
    remote = client.rest("GET", f"/contents/{WORKFLOW}?ref=main")
    if workflow_bytes(base64.b64decode(remote.get("content", ""))) != installed:
        raise ValueError("Publish the reviewed workflow to main before syncing")
    client.rest("POST", "/actions/workflows/speckit.yml/dispatches", {"ref": "main"})
    print(
        f"Requested main sync: https://github.com/{client.repo}/actions/workflows/speckit.yml"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup").add_argument("--github", action="store_true")
    commands.add_parser("publish")
    commands.add_parser("sync")
    args = parser.parse_args()
    root = Path.cwd()
    try:
        if not (root / ".specify").is_dir() or (root / ".specify").is_symlink():
            raise ValueError("Run from the Spec Kit project root")
        if args.command == "publish":
            publish(root)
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
        client = Client(repository(result.stdout.strip()))
        if args.command == "sync":
            dispatch(root, client)
        else:
            configure(client)
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
