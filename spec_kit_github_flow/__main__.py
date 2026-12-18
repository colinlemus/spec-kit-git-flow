import json
import os
from pathlib import Path

from .board import Board
from .client import Client
from .flow import catalog, react, sync


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    event = os.environ["GITHUB_EVENT_NAME"]
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if payload["repository"]["full_name"] != repo:
        raise ValueError("Event is for another repository")
    bulk = event == "workflow_dispatch" or (
        event == "push" and payload["ref"] == "refs/heads/main"
    )
    if bulk and os.environ["GITHUB_REF"] != "refs/heads/main":
        raise ValueError("Sync must run on main")
    client = Client(repo, os.environ["GH_TOKEN"])
    token = os.environ.get("PROJECT_TOKEN")
    board = None
    if token:
        number = os.environ.get("PROJECT_NUMBER", "")
        if not number.isdecimal() or int(number) < 1:
            raise ValueError("Expected a positive SPECKIT_PROJECT_NUMBER")
        board = Board(Client(repo, token), int(number), lifecycle=True)
    else:
        print(
            "::warning::Skipping board updates. Configure SPECKIT_PROJECT_TOKEN "
            "and SPECKIT_PROJECT_NUMBER for GitHub Projects."
        )
    if bulk:
        sync(client, board, catalog(Path(os.environ["GITHUB_WORKSPACE"]) / "specs"))
    else:
        react(client, board, event, payload)


if __name__ == "__main__":
    main()
