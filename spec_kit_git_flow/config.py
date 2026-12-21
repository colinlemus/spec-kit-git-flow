"""The committed .specify/git-flow.json settings."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

PATH = ".specify/git-flow.json"
_REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


@dataclass(frozen=True)
class Config:
    remote: str = "origin"
    main: str = "main"
    github: int | None = None


def _ref_name(value, pattern):
    return (
        isinstance(value, str)
        and pattern.fullmatch(value) is not None
        and ".." not in value
        and "//" not in value
        and "/." not in value
        and not value.endswith(("/", ".", ".lock"))
        and ".lock/" not in value
    )


def _project(value):
    if not isinstance(value, dict) or set(value) != {"project"}:
        value = {}
    number = value.get("project")
    if type(number) is not int or number < 1:
        raise ValueError(
            f'Expected "github": {{"project": N}} with a positive N in {PATH}'
        )
    return number


def parse(text):
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or set(data) - {"remote", "main", "github"}:
        raise ValueError(
            f"Expected a JSON object with only remote, main and github in {PATH}"
        )
    remote = data.get("remote", Config.remote)
    if not _ref_name(remote, _REMOTE):
        raise ValueError(f"Expected a Git remote name for remote in {PATH}")
    main = data.get("main", Config.main)
    if not _ref_name(main, _BRANCH):
        raise ValueError(f"Expected a Git branch name for main in {PATH}")
    github = _project(data["github"]) if "github" in data else None
    return Config(remote, main, github)


def load(root: Path):
    path = root / PATH
    if path.is_symlink():
        raise ValueError(f"Refusing linked {PATH}")
    if not path.exists():
        return Config()
    return parse(path.read_text(encoding="utf-8"))
