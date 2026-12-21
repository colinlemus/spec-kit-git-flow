"""Map a host's ordered board columns onto the five Git stages."""

import re
from itertools import pairwise

from .stages import STAGES

_SYNONYMS = {
    "backlog": (
        "backlog",
        "todo",
        "to do",
        "open",
        "new",
        "planned",
        "triage",
        "inbox",
        "up next",
        "next up",
        "ready for development",
        "ready for dev",
    ),
    "progress": (
        "in progress",
        "doing",
        "wip",
        "started",
        "active",
        "working",
        "development",
        "in development",
        "in dev",
        "dev",
        "building",
        "implementation",
        "implementing",
        "coding",
    ),
    "review": (
        "review",
        "in review",
        "code review",
        "reviewing",
        "pr",
        "pull request",
        "peer review",
    ),
    "ready": (
        "ready for testing",
        "testing",
        "qa",
        "ready for qa",
        "uat",
        "verify",
        "verification",
        "staging",
        "test",
    ),
    "done": (
        "done",
        "closed",
        "complete",
        "completed",
        "shipped",
        "released",
        "deployed",
        "live",
        "production",
        "prod",
        "finished",
        "resolved",
    ),
}
_IGNORED = (
    "blocked",
    "on hold",
    "hold",
    "paused",
    "parked",
    "cancelled",
    "canceled",
    "won t fix",
    "wont fix",
    "wontfix",
    "won t do",
    "wont do",
    "rejected",
    "declined",
    "duplicate",
    "archive",
    "archived",
    "icebox",
    "priority",
    "urgent",
)
_WAITING = ("waiting", "awaiting")
_ALONE = ("now", "next", "later")
_PRIORITY = re.compile(r"p\d")
_WORKING = ("progress", "review", "ready")
_MEANING_ORDER = ("done", "backlog", "progress", "review", "ready")
_SEPARATORS = re.compile(r"[\W_]+")


def _words(name):
    tail = name.rsplit("::", 1)[-1]
    return tuple(_SEPARATORS.sub(" ", tail.casefold()).split())


def _exact(words, synonyms):
    return "".join(words) in {synonym.replace(" ", "") for synonym in synonyms}


def _contains(words, synonyms):
    for synonym in synonyms:
        parts = tuple(synonym.split())
        if any(words[i : i + len(parts)] == parts for i in range(len(words))):
            return True
        if synonym.replace(" ", "") in words:
            return True
    return False


def _named(words):
    return any(
        _exact(words, synonyms) or _contains(words, synonyms)
        for synonyms in _SYNONYMS.values()
    )


def _ignored(words):
    return (
        "".join(words) in _ALONE
        or any(_PRIORITY.fullmatch(word) for word in words)
        or _contains(words, _IGNORED)
        or (_contains(words, _WAITING) and not _named(words))
    )


def _exact_stage(words):
    if "not" in words:
        return "backlog"
    for stage in _MEANING_ORDER:
        if _exact(words, _SYNONYMS[stage]):
            return stage
    return None


def _known(words):
    return words == ("ready",) or "not" in words or _named(words)


def _usable(columns):
    names = []
    for column in columns:
        if isinstance(column, str) and column.strip() and column.strip() not in names:
            names.append(column.strip())
    return names


def map_statuses(columns):
    """Return {stage: column name} for an ordered list of host columns, or None.

    Non-strings, blank names and repeats are ignored. Matching casefolds,
    drops a leading ``scope::`` prefix, punctuation and emoji, and treats
    spaces, hyphens and underscores alike; values are the original names,
    stripped. Non-workflow columns (blocked, on hold, waiting, cancelled,
    won't fix, rejected, duplicate, archive, icebox, priorities, P0-P9, and
    a bare Now, Next or Later) never become a stage; "waiting for review"
    names its stage. A name with "not" means backlog.

    Each stage takes the first column whose whole name is one of its
    synonyms, done first. Done otherwise takes the last workflow column if it
    contains a done synonym, else the last column if its name is unknown.
    The other stages then take the first unused column containing one of
    their synonyms. Backlog otherwise takes a bare "Ready" or an unknown
    column before the first working column, else shares that column. A
    middle stage still unmatched takes the first unknown column between its
    mapped neighbours, else the name of the stage before it.

    None means import nothing: fewer than two names, no progress, review or
    testing column, or no distinct done column.
    """
    if not working(columns):
        return None
    names = [name for name in _usable(columns) if not _ignored(_words(name))]
    words = {name: _words(name) for name in names}
    exact = {name: _exact_stage(words[name]) for name in names}
    mapping = {}
    for stage in _MEANING_ORDER:
        found = [name for name in names if exact[name] == stage]
        if found:
            mapping[stage] = found[0]
    known = [name for name in names if _known(words[name])]
    if (
        "done" not in mapping
        and known
        and exact[known[-1]] is None
        and _contains(words[known[-1]], _SYNONYMS["done"])
    ):
        mapping["done"] = known[-1]
    for stage in _MEANING_ORDER[1:]:
        for name in names:
            if stage in mapping:
                break
            if (
                exact[name] is None
                and name not in mapping.values()
                and _contains(words[name], _SYNONYMS[stage])
            ):
                mapping[stage] = name
    if "done" not in mapping:
        last = names[-1]
        if last in mapping.values() or _known(words[last]):
            return None
        mapping["done"] = last
    starts = [names.index(mapping[stage]) for stage in _WORKING if stage in mapping]
    if not starts:
        return None
    if "backlog" not in mapping:
        before = [n for n in names[: min(starts)] if n not in mapping.values()]
        ready = [n for n in before if words[n] == ("ready",)]
        unknown = [n for n in before if not _known(words[n])]
        mapping["backlog"] = (ready or unknown or [names[min(starts)]])[0]
    _between(mapping, [n for n in names if not _known(words[n])], names)
    for earlier, stage in pairwise(STAGES):
        mapping.setdefault(stage, mapping[earlier])
    return {stage: mapping[stage] for stage in STAGES}


def working(columns):
    """Return True when a column names in-progress, review or testing work."""
    for name in _usable(columns):
        words = _words(name)
        if _ignored(words):
            continue
        stage = _exact_stage(words)
        if stage in _WORKING or (
            stage is None and any(_contains(words, _SYNONYMS[s]) for s in _WORKING)
        ):
            return True
    return False


def _between(mapping, unknown, names):
    for index, stage in enumerate(STAGES[1:-1], 1):
        if stage in mapping:
            continue
        low = max(names.index(mapping[s]) for s in STAGES[:index] if s in mapping)
        high = min(names.index(mapping[s]) for s in STAGES[index + 1 :] if s in mapping)
        used = set(mapping.values())
        middle = [n for n in names[low + 1 : high] if n in unknown and n not in used]
        if middle:
            mapping[stage] = middle[0]


def describe(mapping):
    """Return printable ``stage → name`` lines in stage order."""
    return [
        f"{stage} → {mapping[stage]}"
        for stage in STAGES
        if mapping and stage in mapping
    ]
