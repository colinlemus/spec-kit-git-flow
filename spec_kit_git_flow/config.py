"""The committed .specify/git-flow.json settings."""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from .stages import DEFAULTS, STAGES, names

PATH = ".specify/git-flow.json"
_REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_HIDDEN = {"Cc", "Cf", "Cs", "Zl", "Zp"}
_LENGTH = 50
_TASK_KEY = re.compile(r"[0-9]{3,}:(?:T[0-9]{3,}|[DERA][0-9]{2,}|L[0-9]{9})")
_KEYS = {
    "remote",
    "main",
    "github",
    "gitlab",
    "statuses",
    "auto_review",
    "legacy_actions_issues",
    "batch",
}
_BATCH_KEYS = {"test", "limit", "timeout", "env", "reuse_checkout"}
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_WORDS = re.compile(r"[A-Z]+")
_CREDENTIAL_NAMES = {
    "SSH_AUTH_SOCK",
    "SSH_AGENT_PID",
    "SSH_ASKPASS",
    "SSHPASS",
    "PGPASSWORD",
    "MYSQL_PWD",
}
_CREDENTIAL_WORDS = {
    "AUTH",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "PASSPHRASE",
    "CREDENTIAL",
    "CREDENTIALS",
    "PAT",
    "APIKEY",
}
_CREDENTIAL_PAIRS = {("API", "KEY"), ("ACCESS", "KEY"), ("PRIVATE", "KEY")}


@dataclass(frozen=True)
class Batch:
    """The reviewed command that tests a batch, and its limits."""

    test: tuple[str, ...]
    limit: int = 5
    timeout: int = 1800
    env: tuple[str, ...] = ()
    reuse_checkout: bool = False


@dataclass(frozen=True)
class Config:
    remote: str = "origin"
    main: str = "main"
    github: int | None = None
    statuses: dict = field(default_factory=lambda: dict(DEFAULTS))
    gitlab: int | None = None
    auto_review: bool = False
    legacy_actions_issues: dict[str, int] = field(default_factory=dict)
    batch: Batch | None = None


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


def _legacy_actions_issues(data, github):
    if "legacy_actions_issues" not in data:
        return {}
    if github is None:
        raise ValueError(f"legacy_actions_issues requires github in {PATH}")
    issues = data["legacy_actions_issues"]
    if not isinstance(issues, dict):
        raise ValueError(f"Expected an object for legacy_actions_issues in {PATH}")
    seen = set()
    for key, number in issues.items():
        if not _TASK_KEY.fullmatch(key):
            raise ValueError(f"Invalid task key in legacy_actions_issues in {PATH}")
        if type(number) is not int or number < 1:
            raise ValueError(
                f"Expected a positive issue number for legacy_actions_issues.{key} "
                f"in {PATH}"
            )
        if number in seen:
            raise ValueError(
                f"Refusing duplicate issue #{number} in legacy_actions_issues in {PATH}"
            )
        seen.add(number)
    return issues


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


def _credential(name):
    """Return whether a variable name is known to carry a credential."""
    upper = name.upper()
    words = _WORDS.findall(upper)
    return (
        upper in _CREDENTIAL_NAMES
        or upper.startswith("GIT_")
        or not _CREDENTIAL_WORDS.isdisjoint(words)
        or not _CREDENTIAL_PAIRS.isdisjoint(pairwise(words))
    )


def _argument(value):
    """Return whether value can be passed to a program as one argument."""
    return (
        isinstance(value, str)
        and value != ""
        and not any(c == "\0" or unicodedata.category(c) == "Cs" for c in value)
    )


def _batch_env(value):
    if not isinstance(value, list) or not all(
        isinstance(name, str) and _VARIABLE.fullmatch(name) for name in value
    ):
        raise ValueError(f"Expected a list of variable names for batch.env in {PATH}")
    for name in value:
        if value.count(name) > 1:
            raise ValueError(f"Refusing repeated {name} in batch.env in {PATH}")
        if _credential(name):
            raise ValueError(
                f"Refusing {name} in batch.env, a credential name, in {PATH}"
            )
    return tuple(value)


def _batch(value):
    """Return the validated batch settings."""
    if not isinstance(value, dict) or set(value) - _BATCH_KEYS:
        raise ValueError(
            'Expected "batch" with only test, limit, timeout, env and reuse_checkout '
            f"in {PATH}"
        )
    test = value.get("test")
    if not isinstance(test, list) or not test or not all(map(_argument, test)):
        raise ValueError(
            f"Expected a non-empty list of non-empty arguments for batch.test in {PATH}"
        )
    numbers = {}
    for key, highest in (("limit", 20), ("timeout", 86400)):
        number = numbers[key] = value.get(key, getattr(Batch, key))
        if type(number) is not int or not 1 <= number <= highest:
            raise ValueError(
                f"Expected a number from 1 to {highest} for batch.{key} in {PATH}"
            )
    reuse = value.get("reuse_checkout", Batch.reuse_checkout)
    if type(reuse) is not bool:
        raise ValueError(f"Expected batch.reuse_checkout to be a boolean in {PATH}")
    names = _batch_env(value.get("env", []))
    return Batch(tuple(test), env=names, reuse_checkout=reuse, **numbers)


def parse(text):
    try:
        data = json.loads(text, object_pairs_hook=_unique)
    except _DuplicateKey:
        raise
    except ValueError:
        data = None
    if not isinstance(data, dict) or set(data) - _KEYS:
        raise ValueError(
            "Expected a JSON object with only remote, main, github, gitlab, "
            f"statuses, auto_review, legacy_actions_issues and batch in {PATH}"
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
    auto_review = data.get("auto_review", Config.auto_review)
    if type(auto_review) is not bool:
        raise ValueError(f"Expected auto_review to be a boolean in {PATH}")
    return Config(
        remote=remote,
        main=main,
        github=github,
        statuses=statuses,
        gitlab=gitlab,
        auto_review=auto_review,
        legacy_actions_issues=_legacy_actions_issues(data, github),
        batch=_batch(data["batch"]) if "batch" in data else None,
    )


def load(root: Path):
    path = root / PATH
    if path.is_symlink():
        raise ValueError(f"Refusing linked {PATH}")
    if not path.exists():
        return Config()
    return parse(path.read_text(encoding="utf-8"))
