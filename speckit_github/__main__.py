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
    client = Client(repo, os.environ["GH_TOKEN"])
    token = os.environ.get("PROJECT_TOKEN")
    number = os.environ.get("PROJECT_NUMBER")
    board = Board(Client(repo, token), int(number)) if token and number else None
    if event == "workflow_dispatch" or (
        event == "push" and payload["ref"] == "refs/heads/main"
    ):
        if os.environ["GITHUB_REF"] != "refs/heads/main":
            raise ValueError("Sync must run on main")
        sync(client, board, catalog(Path(os.environ["GITHUB_WORKSPACE"]) / "specs"))
        if not board:
            print(
                "::warning::Repository synced without Projects. Configure SPECKIT_PROJECT_TOKEN and SPECKIT_PROJECT_NUMBER."
            )
    elif board:
        react(client, board, event, payload)
    else:
        raise RuntimeError(
            "Board updates require SPECKIT_PROJECT_TOKEN and SPECKIT_PROJECT_NUMBER"
        )


if __name__ == "__main__":
    main()
