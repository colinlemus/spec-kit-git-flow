"""The committed .specify/git-flow.json settings."""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .stages import DEFAULTS, STAGES, names

PATH = ".specify/git-flow.json"
_REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_HIDDEN = {"Cc", "Cf", "Cs", "Zl", "Zp"}
_LENGTH = 50
_KEYS = {"remote", "main", "github", "gitlab", "statuses"}


@dataclass(frozen=True)
class Config:
    remote: str = "origin"
    main: str = "main"
    github: int | None = None
    statuses: dict = field(default_factory=lambda: dict(DEFAULTS))
    gitlab: int | None = None


class _DuplicateKey(ValueError):
    """A JSON object repeats a key."""


def _describe(text):
    """Return text with unprintable characters spelled as code points."""
    return "".join(c if c.isprintable() else f"U+{ord(c):04X}" for c in text)


def _unique(pairs):
    """Build a JSON object, refusing repeated keys."""
    data = {}
    for key, value in pairs:
        if key in data:
            raise _DuplicateKey(f'Refusing duplicate key "{_describe(key)}" in {PATH}')
        data[key] = value
    return data


def _hidden(text):
    """Return the first control, format or separator character in text."""
    return next((c for c in text if unicodedata.category(c) in _HIDDEN), None)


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


def _number(value, host, key):
    """Return the positive id under value's only key, or raise naming the shape."""
    if not isinstance(value, dict) or set(value) != {key}:
        value = {}
    number = value.get(key)
    if type(number) is not int or number < 1:
        raise ValueError(
            f'Expected "{host}": {{"{key}": N}} with a positive N in {PATH}'
        )
    return number


def _statuses(value):
    if not isinstance(value, dict) or set(value) - set(STAGES):
        raise ValueError(f'Expected "statuses" with only {", ".join(STAGES)} in {PATH}')
    for stage, name in value.items():
        hidden = _hidden(name) if isinstance(name, str) else None
        if hidden is not None:
            raise ValueError(
                f"Expected visible characters only for statuses.{stage} in {PATH}, "
                f"found U+{ord(hidden):04X}"
            )
        if (
            not isinstance(name, str)
            or not 0 < len(name) <= _LENGTH
            or name != name.strip()
        ):
            raise ValueError(
                f"Expected a single-line name of at most {_LENGTH} characters "
                f"without surrounding spaces for statuses.{stage} in {PATH}"
            )
    return names(value)


def parse(text):
    try:
        data = json.loads(text, object_pairs_hook=_unique)
    except _DuplicateKey:
        raise
    except ValueError:
        data = None
    if not isinstance(data, dict) or set(data) - _KEYS:
        raise ValueError(
            f"Expected a JSON object with only remote, main, github, gitlab and "
            f"statuses in {PATH}"
        )
    if "github" in data and "gitlab" in data:
        raise ValueError(f"Configure one host: github or gitlab in {PATH}")
    remote = data.get("remote", Config.remote)
    if not _ref_name(remote, _REMOTE):
        raise ValueError(f"Expected a Git remote name for remote in {PATH}")
    main = data.get("main", Config.main)
    if not _ref_name(main, _BRANCH):
        raise ValueError(f"Expected a Git branch name for main in {PATH}")
    github = _number(data["github"], "github", "project") if "github" in data else None
    gitlab = _number(data["gitlab"], "gitlab", "board") if "gitlab" in data else None
    statuses = _statuses(data.get("statuses", {}))
    return Config(remote, main, github, statuses, gitlab)


def load(root: Path):
    path = root / PATH
    if path.is_symlink():
        raise ValueError(f"Refusing linked {PATH}")
    if not path.exists():
        return Config()
    return parse(path.read_text(encoding="utf-8"))
