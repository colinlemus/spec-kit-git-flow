"""The committed .specify/git-flow.json settings."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .stages import DEFAULTS, STAGES, names

PATH = ".specify/git-flow.json"
_REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_LENGTH = 50
_KEYS = {"remote", "main", "github", "statuses"}


@dataclass(frozen=True)
class Config:
    remote: str = "origin"
    main: str = "main"
    github: int | None = None
    statuses: dict = field(default_factory=lambda: dict(DEFAULTS))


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


def _statuses(value):
    if not isinstance(value, dict) or set(value) - set(STAGES):
        raise ValueError(f'Expected "statuses" with only {", ".join(STAGES)} in {PATH}')
    for stage, name in value.items():
        if (
            not isinstance(name, str)
            or not 0 < len(name) <= _LENGTH
            or name != name.strip()
            or _CONTROL.search(name)
        ):
            raise ValueError(
                f"Expected a single-line name of at most {_LENGTH} characters "
                f"without surrounding spaces for statuses.{stage} in {PATH}"
            )
    return names(value)


def parse(text):
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or set(data) - _KEYS:
        raise ValueError(
            f"Expected a JSON object with only remote, main, github and statuses "
            f"in {PATH}"
        )
    remote = data.get("remote", Config.remote)
    if not _ref_name(remote, _REMOTE):
        raise ValueError(f"Expected a Git remote name for remote in {PATH}")
    main = data.get("main", Config.main)
    if not _ref_name(main, _BRANCH):
        raise ValueError(f"Expected a Git branch name for main in {PATH}")
    github = _project(data["github"]) if "github" in data else None
    return Config(remote, main, github, _statuses(data.get("statuses", {})))


def load(root: Path):
    path = root / PATH
    if path.is_symlink():
        raise ValueError(f"Refusing linked {PATH}")
    if not path.exists():
        return Config()
    return parse(path.read_text(encoding="utf-8"))
